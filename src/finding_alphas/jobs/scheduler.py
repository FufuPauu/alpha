from datetime import timedelta
import logging

from psycopg.errors import QueryCanceled

from finding_alphas.adapters.providers import YAHOO_REGIONS
from finding_alphas.adapters.financial_models import ENGINES
from finding_alphas.db import Jsonb, now
from finding_alphas.market_data.universe import REGIONAL_PAGE_BUDGET
from finding_alphas.portfolio.learning import LEARNING_VERSION
from finding_alphas.portfolio.policy import EMERGING, EUROPE
from finding_alphas.research.service import RESEARCH_VERSION
from finding_alphas.research.outcomes import DEFAULT_BENCHMARK
from finding_alphas.research.neural_refresh import CADENCE_SECONDS as NEURAL_CADENCE_SECONDS
from finding_alphas.research.selection import discovery_batch,discovery_snapshot
from finding_alphas.reporting.screen_metrics import EVALUATION_KEY, MARKET_DEPTH_KEY


RESEARCH_BACKLOG_LIMIT = 48
SCHEDULER_HEARTBEAT_MAX_AGE = timedelta(minutes=2)
log = logging.getLogger(__name__)


def recover_hub_research(conn, queue, slot, tracked):
    """Revisit missed symbols independently of the MCP discovery cursor."""
    from finding_alphas.market_data.models import symbol_key
    claimed = conn.execute("""INSERT INTO app_config(key,value) VALUES('hub_recovery_slot',%s)
        ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=now()
        WHERE app_config.value<excluded.value RETURNING key""",(Jsonb(slot),)).fetchone()
    if not claimed:
        return
    rows = conn.execute("""WITH latest AS (
        SELECT DISTINCT ON(payload->>'symbol') payload->>'symbol' AS symbol,
               payload,key,state,created_at,result->>'status' AS status
        FROM job WHERE kind='research' AND payload->>'symbol' IS NOT NULL
        ORDER BY payload->>'symbol',created_at DESC,id DESC)
        SELECT symbol,status FROM latest WHERE payload->>'automatic'='true'
        AND left(key,4)='hub-' AND (
          (state='FAILED' AND created_at<now()-interval '24 hours') OR
          (state='DONE' AND status='PRICE_ONLY' AND created_at<now()-interval '7 days') OR
          (state='DONE' AND status='PAUSED'))
        ORDER BY coalesce(status='PAUSED',false) DESC,
                 CASE WHEN left(key,12)='hub-recover:' THEN created_at END ASC NULLS FIRST,
                 created_at DESC,symbol""").fetchall()
    remaining = {False:4,True:2}
    for row in rows:
        symbol = row["symbol"]
        partial = row["status"]=="PRICE_ONLY"
        if not remaining[partial] or symbol in tracked:
            continue
        try:
            symbol_key(symbol)
        except ValueError:
            continue
        queue.enqueue("research",dict(symbol=symbol,automatic=True),
                      f"hub-recover:{slot}:{symbol}",connection=conn,priority=2)
        remaining[partial] -= 1


def recover_calendar(conn,queue,tracked):
    """Only re-read verified, still-current cases. No conversion of archived jobs to approvals."""
    from ..research.hub_transfer import KEY,verified_report
    from ..market_data.models import symbol_key
    if conn.execute("""SELECT count(*) n FROM job WHERE kind='research'
            AND state IN ('QUEUED','RUNNING','RETRY')""").fetchone()["n"]>=3:
        return
    candidates=conn.execute("""SELECT j.payload->>'symbol' symbol,j.id FROM app_config a
        CROSS JOIN LATERAL jsonb_array_elements(a.value #> '{report,outputs}') outp
        JOIN job j ON j.id::text=outp->>'source'
        WHERE a.key=%s AND outp->>'recovered'='true' AND j.kind='research'
          AND j.state='DONE' AND j.result->>'status'='PRICE_ONLY'
          AND j.payload->>'symbol'=outp->>'symbol' AND j.payload->>'automatic'='true'
          AND j.result->>'reason' LIKE '%%truncado dentro de la ventana%%'
          AND NOT EXISTS(SELECT 1 FROM job newer WHERE newer.kind='research'
            AND newer.payload->>'symbol'=j.payload->>'symbol' AND newer.created_at>j.created_at)
        ORDER BY j.created_at LIMIT 6""",(KEY,)).fetchall()
    if not candidates:
        return
    packet=conn.execute("SELECT value FROM app_config WHERE key=%s",(KEY,)).fetchone()
    if not packet or verified_report(packet["value"]).get("error"):
        return
    for row in candidates:
        try:
            symbol=symbol_key(row["symbol"])
        except ValueError:
            continue
        if symbol not in tracked:
            queue.enqueue("research",dict(symbol=symbol,automatic=True,gap="CALENDARIO"),
                          f"hub-calendar:v1:{row['id']}",connection=conn,priority=2)
            break


def refresh_gaps(conn,queue,slot,tracked):
    """Retry recoverable MCP gaps at most once per day per symbol, with backpressure."""
    from ..research.service import RESEARCH_VERSION
    if conn.execute("""SELECT count(*) n FROM job WHERE kind='research'
                     AND state IN ('QUEUED','RUNNING','RETRY')""").fetchone()["n"]>=12:
        return
    rows = conn.execute("""WITH latest AS (
        SELECT DISTINCT ON(symbol) symbol,as_of,snapshot
        FROM analysis WHERE snapshot->>'version'=%s AND as_of<=now()
        ORDER BY symbol,as_of DESC,created_at DESC)
        SELECT symbol,CASE WHEN snapshot #>> '{fx,eur_per_unit}' IS NULL THEN 'FX'
            WHEN snapshot #>> '{macro,status}' IS DISTINCT FROM 'COMPLETE' THEN 'MACRO'
            ELSE 'ESTADOS' END reason
        FROM latest WHERE as_of<now()-interval '6 hours' AND as_of>now()-interval '30 days'
        AND (snapshot #>> '{fx,eur_per_unit}' IS NULL OR snapshot #>> '{macro,status}' IS DISTINCT FROM 'COMPLETE'
            OR snapshot #>> '{annual,0,published_on}' IS NULL)
        AND NOT EXISTS(SELECT 1 FROM job j WHERE kind='research' AND j.payload->>'symbol'=latest.symbol
            AND (state IN ('QUEUED','RUNNING','RETRY') OR created_at>=now()-interval '24 hours'))
        ORDER BY as_of,symbol LIMIT 6""",(RESEARCH_VERSION,)).fetchall()
    count = 0
    for row in rows:
        symbol = row["symbol"]
        if symbol in tracked:
            continue
        queue.enqueue("research",dict(symbol=symbol,automatic=True,gap=row["reason"]),
                      f"hub-gap:{slot}:{symbol}",connection=conn,priority=3)
        count += 1
        if count>=2:
            break


class Scheduler:
    def __init__(self, db, queue, ledger):
        self.db = db
        self.queue = queue
        self.ledger = ledger

    def tick(self):
        stamp = now()
        six_hour = int(stamp.timestamp())//21600
        with self.db.transaction() as conn:
            account = conn.execute("SELECT enabled,managed,write_authority FROM paper_account WHERE id=1").fetchone()
            managed = bool(account and account["managed"])
            conn.execute("""
                INSERT INTO app_config(key,value) VALUES('worker_heartbeat',%s) ON CONFLICT(key)
                DO UPDATE SET value=excluded.value,updated_at=now()
            """,(Jsonb({"at":stamp.isoformat(),"managed":managed,
                       "launch_authority":self.db.settings.launch_authority}),))
            from finding_alphas.research.financial_hub_pipeline import MODEL_PIPELINE_READY
            if not MODEL_PIPELINE_READY and not self.db.settings.offline_replay:
                from finding_alphas.portfolio.hub_simulation import CONTROL, KEY
                control = conn.execute("SELECT value FROM app_config WHERE key=%s",(CONTROL,)).fetchone()
                active = managed and (not control or control["value"]["active"])
                if active:
                    if (self.db.settings.launch_authority and account["write_authority"]
                            and not conn.execute("SELECT 1 FROM job WHERE key=%s",(f"hub-transfer:v1:{stamp.date()}",)).fetchone()):
                        self.queue.enqueue("hub_transfer",dict(automatic=True),f"hub-transfer:v1:{stamp.date()}",
                                           connection=conn,priority=1)
                    book = conn.execute("SELECT value FROM app_config WHERE key=%s",(KEY,)).fetchone()
                    tracked, listings = set(),set()
                    if book:
                        for group in ("pending","positions"):
                            for position in book["value"][group].values():
                                tracked.add(position["symbol"])
                                if position.get("listing"):
                                    listings.add(str(position["listing"]))
                    # Check reserved and invested capital independently of slow full research.
                    hour = int(stamp.timestamp())//3600
                    if listings:
                        checkpoint = dict(hour=hour,listings=sorted(listings))
                        refresh = conn.execute("""INSERT INTO app_config(key,value) VALUES('hub_watch_hour',%s)
                            ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=now()
                            WHERE app_config.value<>excluded.value RETURNING key""",(Jsonb(checkpoint),)).fetchone()
                        if refresh:
                            references = conn.execute("""SELECT DISTINCT ON(snapshot #>> '{company,listing_id}')
                                id,symbol,snapshot #>> '{company,listing_id}' AS listing FROM analysis
                                WHERE snapshot->>'version'=%s AND snapshot->>'isin' IS NOT NULL
                                AND snapshot #>> '{company,listing_id}'=ANY(%s)
                                ORDER BY snapshot #>> '{company,listing_id}',as_of DESC,id DESC""",
                                (RESEARCH_VERSION,sorted(listings))).fetchall()
                            for item in references:
                                self.queue.enqueue("hub_monitor",dict(analysis_id=str(item["id"]),automatic=True,
                                    listing=item["listing"],symbol=item["symbol"]),
                                    f"hub-watch:{hour}:{item['listing']}",connection=conn,priority=12)
                            if hour%6:
                                self.queue.enqueue("manage",dict(automatic=True),f"hub-watch-review:{hour}",
                                                   connection=conn,priority=8)
                    # Persist the round and its work atomically. One light price refresh
                    # per listing each day, plus each tracked name on every round.
                    slot = conn.execute("""INSERT INTO app_config(key,value) VALUES('hub_monitor_slot_v2',%s)
                        ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=now()
                        WHERE app_config.value<>excluded.value RETURNING key""",(Jsonb(six_hour),)).fetchone()
                    if slot:
                        watched = conn.execute("""SELECT DISTINCT ON(snapshot #>> '{company,listing_id}') id,symbol,
                            snapshot #>> '{company,listing_id}' AS listing FROM analysis
                            WHERE snapshot->>'version'=%s AND snapshot->>'isin' IS NOT NULL
                              AND snapshot #>> '{company,listing_id}' IS NOT NULL
                            ORDER BY snapshot #>> '{company,listing_id}',as_of DESC,id DESC""",(RESEARCH_VERSION,)).fetchall()
                        for item in watched:
                            if item["listing"] in listings:
                                continue
                            self.queue.enqueue("hub_monitor",dict(analysis_id=str(item["id"]),automatic=True),
                                f"hub-monitor:{stamp.date()}:{item['listing']}",connection=conn,priority=3)
                        # A verified price series can train without company accounts.
                        # Partial studies never settle orders or provide investment signals.
                        partials = conn.execute("""SELECT DISTINCT ON (result->>'symbol') id,
                            result->>'symbol' AS symbol FROM job
                            WHERE kind='research' AND state='DONE' AND result->>'status'='PRICE_ONLY'
                              AND result->'captures' IS NOT NULL AND result->>'symbol' IS NOT NULL
                            ORDER BY result->>'symbol',created_at DESC""").fetchall()
                        complete = {item["symbol"] for item in watched}
                        for item in partials:
                            if item["symbol"] not in complete:
                                self.queue.enqueue("hub_monitor",dict(analysis_id=str(item["id"]),automatic=True,
                                    partial=True,symbol=item["symbol"]),f"hub-train:{stamp.date()}:{item['symbol']}",
                                    connection=conn,priority=2)
                    if self.db.settings.launch_authority and account["write_authority"]:
                        recover_calendar(conn,self.queue,tracked)
                    recover_hub_research(conn,self.queue,six_hour,tracked)
                    if slot and self.db.settings.launch_authority:
                        refresh_gaps(conn,self.queue,six_hour,tracked)
                    for symbol in sorted(tracked):
                        self.queue.enqueue("research",dict(symbol=symbol,automatic=True),
                            f"hub-track:{six_hour}:{symbol}",connection=conn,priority=10)
                    # Refresh even when a whole discovery batch lacks admissible data.
                    self.queue.enqueue("manage", {}, f"hub-periodic-review:styles-v1:{six_hour}",
                                       connection=conn, priority=8)
                    self.queue.enqueue("universe",{"source":"hub_discovery","slot":six_hour},
                                       f"hub-style-discovery:{six_hour}",connection=conn,priority=4)
                return {"status":"HUB_RESEARCH_ONLY","managed":managed}
            for other in (False,True):
                self.queue.enqueue("universe",{"source":"nasdaq","other":other},
                                   f"nasdaq:{int(other)}:{stamp.date()}",connection=conn,priority=4)
            self.queue.enqueue("universe",{"source":"sec"}, f"edgar:{stamp.date().isocalendar()[:2]}",
                               connection=conn,priority=3)
            self.queue.enqueue("universe",{"source":"gleif"},f"gleif:{stamp.date()}",connection=conn,priority=3)
            seen = {row["scope"].split(":")[1]:row["updated_at"] for row in conn.execute("""
                SELECT DISTINCT ON (split_part(scope,':',2)) scope,updated_at FROM source_cursor
                ORDER BY split_part(scope,':',2),updated_at DESC
            """)}
            preferred = ["es","fr","gb","de","us","jp","in","br"]
            regions = sorted(YAHOO_REGIONS,key=lambda code:(code in seen,seen.get(code) or stamp,
                             preferred.index(code) if code in preferred else len(preferred),code))[:12]
            for country in regions:
                if conn.execute("""
                    SELECT 1 FROM job WHERE kind='universe' AND key LIKE %s
                    AND state IN ('QUEUED','RUNNING','RETRY') LIMIT 1
                """,(f"world:%:{country}:%",)).fetchone():
                    continue
                self.queue.enqueue("universe",{"source":"yahoo","country":country,"ascending":six_hour%2==1,
                                   "series":six_hour,"remaining":REGIONAL_PAGE_BUDGET,"page":0},
                                   f"world:{six_hour}:{country}:0",connection=conn,priority=3)
            # Keep research supplied continuously; discovery cadence is not trade cadence.
            self.queue.enqueue("dispatch",{},f"dispatch:{int(stamp.timestamp())//60}",connection=conn,priority=7)
            # Outcome collection survives model upgrades and research reprioritisation.
            # A 06:00 UTC bucket captures the previous completed US/European session.
            outcome_slot = (int(stamp.timestamp())-6*3600)//86400
            # Fit on the background lane; frequent portfolio reviews only read the
            # saved model. New captures are incorporated in the next six-hour fit.
            self.queue.enqueue("learn",{},f"learn:{LEARNING_VERSION}:{six_hour}",connection=conn,priority=6)
            self.queue.enqueue("quant_research",{},f"quant-research:{six_hour}",connection=conn,priority=6)
            if not conn.execute("""SELECT 1 FROM job WHERE kind='neural_refresh'
                        AND state IN ('QUEUED','RUNNING','RETRY') LIMIT 1""").fetchone():
                slot = int(stamp.timestamp())//NEURAL_CADENCE_SECONDS
                self.queue.enqueue("neural_refresh",{},f"neural-refresh:{slot}",connection=conn,priority=7)
            self.queue.enqueue("quant_mode",{},f"quant-mode:{stamp.date()}",connection=conn,priority=5)
            self.queue.enqueue("alpha_pipeline",{},f"alpha-pipeline:{stamp.date()}",connection=conn,priority=5)
            # Offline diagnostics only. FinRL training and external feeds remain
            # explicit, bounded background requests, never market-wide streams.
            self.queue.enqueue("quant_integrations",{},f"quant-integrations:{stamp.date()}",connection=conn,priority=4)
            if not conn.execute("""SELECT 1 FROM job WHERE kind='financial_models'
                        AND state IN ('QUEUED','RUNNING','RETRY') LIMIT 1""").fetchone():
                self.queue.enqueue("financial_models",{"engines":list(ENGINES)},f"financial-models-all:{stamp.date()}",
                                   connection=conn,priority=6)
            self.queue.enqueue("deep_research",{},f"deep-research:{stamp.date()}",connection=conn,priority=5)
            self.queue.enqueue("macro_regime",{},f"macro-regime:{stamp.date()}",connection=conn,priority=5)
            self.queue.enqueue("trade_followup",{},f"trade-followup:{stamp.date()}",connection=conn,priority=6)
            for metric in (MARKET_DEPTH_KEY,EVALUATION_KEY):
                recent = conn.execute("SELECT 1 FROM app_config WHERE key=%s AND updated_at>%s-interval '15 minutes'",
                                      (metric,stamp)).fetchone()
                pending = conn.execute("""SELECT 1 FROM job WHERE kind='screen_metrics' AND payload->>'key'=%s
                    AND state IN ('QUEUED','RUNNING','RETRY') LIMIT 1""", (metric,)).fetchone()
                if not recent and not pending:
                    self.queue.enqueue("screen_metrics",{"key":metric},f"{metric}:{int(stamp.timestamp())//900}",
                        connection=conn,priority=6)
            holdings = conn.execute("SELECT DISTINCT symbol FROM paper_lot ORDER BY symbol").fetchall()
            if managed:
                slot = int(stamp.timestamp())
                self.queue.enqueue("nav",{},f"nav:{slot//(60 if holdings else 300)}",connection=conn,priority=7)
                cycle_seconds = 180 if holdings else 600
                if not conn.execute("SELECT 1 FROM job WHERE kind='manage' AND state IN ('QUEUED','RUNNING','RETRY') LIMIT 1").fetchone():
                    self.queue.enqueue("manage",{},f"manage:{slot//cycle_seconds}",connection=conn,priority=8)
                conn.execute("""UPDATE job j SET priority=9
                    WHERE j.kind='research' AND j.state IN ('QUEUED','RETRY') AND j.priority<9
                      AND j.payload->>'automatic'='true'
                      AND EXISTS (SELECT 1 FROM paper_lot l WHERE l.symbol=j.payload->>'symbol')""")
                for row in holdings:
                    name = row["symbol"]
                    if not conn.execute("""
                        SELECT 1 FROM job WHERE kind='research' AND payload->>'symbol'=%s
                          AND state IN ('QUEUED','RETRY','RUNNING') LIMIT 1
                    """,(name,)).fetchone():
                        self.queue.enqueue("research",{"symbol":name,"automatic":True},
                                           f"held-review:{RESEARCH_VERSION}:{name}:{slot//14400}",connection=conn,priority=9)
            if holdings and not conn.execute("""SELECT 1 FROM job WHERE kind='mark_batch'
                    AND state IN ('QUEUED','RUNNING','RETRY') LIMIT 1""").fetchone():
                cadence = 60 if managed else 180
                self.queue.enqueue("mark_batch",{},f"mark-batch:{int(stamp.timestamp())//cadence}",connection=conn,priority=11)
        # Background evidence cannot hold open the transaction publishing the operational queue.
        try:
            self.dispatch_outcomes(outcome_slot)
        except QueryCanceled:
            log.warning("Se reintentará la búsqueda de resultados históricos en la próxima ronda.")

    def dispatch_outcomes(self, slot):
        prefix = f"outcome:{slot}:"
        with self.db.transaction() as conn:
            conn.execute("SET LOCAL statement_timeout = '4s'")
            capacity = conn.execute("""SELECT least(8,greatest(0,16-count(*))) AS n FROM job
                WHERE kind='outcome' AND state IN ('QUEUED','RUNNING','RETRY')""").fetchone()["n"]
            if not capacity:
                return
            outcomes = conn.execute("""WITH symbols AS (
                SELECT DISTINCT symbol FROM analysis WHERE as_of>=now()-interval '400 days'
                  AND snapshot->'selection_evidence'->>'eligible'='true'
                UNION SELECT DISTINCT symbol FROM paper_lot
                UNION SELECT DISTINCT symbol FROM trade_journal WHERE at>=now()-interval '400 days'
                UNION SELECT %s
            ) SELECT symbol FROM symbols WHERE NOT EXISTS (
                SELECT 1 FROM job WHERE kind='outcome' AND key=%s||symbols.symbol
            ) ORDER BY (symbol=%s) DESC,EXISTS(SELECT 1 FROM paper_lot WHERE symbol=symbols.symbol) DESC,
                EXISTS(SELECT 1 FROM trade_journal WHERE symbol=symbols.symbol AND at>=now()-interval '400 days') DESC,symbol
            LIMIT %s""", (DEFAULT_BENCHMARK,prefix,DEFAULT_BENCHMARK,capacity)).fetchall()
            for item in outcomes:
                symbol = item["symbol"]
                self.queue.enqueue("outcome",{"symbol":symbol},prefix+symbol,
                                   connection=conn,priority=7 if symbol==DEFAULT_BENCHMARK else 6)

    def dispatch(self, key):
        filters = self.ledger.filters()
        countries = filters.get("countries") or sorted(EUROPE|EMERGING|{"US"})
        with self.db.transaction() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtext('research.dispatch'))")
            # Carry the FIFO policy over to already queued automatic discovery.
            # Keep explicit manual and held-position priorities, payloads and leases.
            conn.execute("""UPDATE job SET priority=6 WHERE kind='research' AND payload->>'automatic'='true'
                AND state IN ('QUEUED','RUNNING','RETRY') AND priority<6""")
            waiting = conn.execute("""
                SELECT count(*) AS n FROM job WHERE kind='research' AND state IN ('QUEUED','RUNNING','RETRY')
            """).fetchone()["n"]
            capacity = RESEARCH_BACKLOG_LIMIT-waiting
            if capacity<=0:
                return {"queued":0,"reason":"RESEARCH_BACKLOG"}
            items = conn.execute("""
                WITH latest AS (
                    SELECT DISTINCT ON(symbol) symbol,snapshot,as_of FROM analysis
                    ORDER BY symbol,as_of DESC,created_at DESC
                ), assessed AS (
                    SELECT i.*,a.snapshot,a.as_of,
                        CASE WHEN a.snapshot->>'status'='COMPLETE'
                          AND (a.snapshot->'valuation'->>'upside')::float>0
                          AND a.snapshot->>'reporting_currency' IN ('EUR','USD') THEN 0
                        WHEN i.currency IN ('EUR','USD') AND i.provider_cap>=100000000 THEN 1
                        WHEN i.currency IN ('EUR','USD') THEN 2 ELSE 3 END AS research_tier,
                        EXISTS(SELECT 1 FROM paper_lot l WHERE l.symbol=i.symbol) AS held
                    FROM instrument i LEFT JOIN latest a USING(symbol)
                    WHERE i.active AND i.country=ANY(%s) AND i.symbol NOT LIKE 'LEI.%%'
                      AND i.name !~* '(^| )(ETF|FUNDO DE [ÍI]NDICE|EXCHANGE TRADED FUND)( |$)'
                      AND (a.symbol IS NULL OR a.snapshot->>'version' IS DISTINCT FROM %s
                           OR a.as_of<now()-interval '18 hours')
                      AND NOT EXISTS (SELECT 1 FROM job j WHERE j.kind='research' AND j.payload->>'symbol'=i.symbol
                                      AND j.state IN ('QUEUED','RUNNING','RETRY'))
                      AND NOT EXISTS (SELECT 1 FROM job j WHERE j.kind='research' AND j.payload->>'symbol'=i.symbol
                                      AND j.state='FAILED' AND j.created_at>now()-interval '6 hours'
                                      AND j.payload->>'research_version'=%s)
                ), origins AS (
                    SELECT *,row_number() OVER(PARTITION BY coalesce(cik::text,isin,symbol)
                        ORDER BY held DESC,CASE WHEN provider_pe>0 AND provider_pe<=%s THEN 0 ELSE 1 END,
                                 research_tier,last_researched_at NULLS FIRST,observed_at DESC,symbol) AS issuer_rank
                    FROM assessed
                ), regional AS (
                    SELECT *,row_number() OVER(PARTITION BY country
                        ORDER BY held DESC,research_tier,
                                 (coalesce(exchange,'') IN ('PNK','OQB','OQX','OTC','OTCM')),
                                 last_researched_at IS NOT NULL,
                                 CASE WHEN provider_pe>0 AND provider_pe<=%s THEN 0 ELSE 1 END,
                                 last_researched_at NULLS FIRST, provider_cap DESC NULLS LAST,symbol) AS stage
                    FROM origins WHERE issuer_rank=1
                )
                SELECT * FROM (
                    (SELECT symbol,research_tier,held,name,country,sector,cik,isin,snapshot,stage FROM regional
                     ORDER BY held DESC,research_tier,stage,observed_at DESC,symbol LIMIT %s)
                    UNION
                    (SELECT symbol,research_tier,held,name,country,sector,cik,isin,snapshot,stage FROM regional
                     WHERE snapshot IS NULL ORDER BY stage,observed_at DESC,symbol LIMIT %s)
                ) pool
            """,(countries,RESEARCH_VERSION,RESEARCH_VERSION,filters.get("max_price_earnings") or 1000,
                 filters.get("max_price_earnings") or 1000,capacity*12,capacity*6)).fetchall()
            active = conn.execute("""SELECT DISTINCT i.symbol,i.name,i.cik,i.isin,a.snapshot
                FROM job j JOIN instrument i ON i.symbol=j.payload->>'symbol'
                LEFT JOIN LATERAL(SELECT snapshot FROM analysis WHERE symbol=i.symbol ORDER BY as_of DESC LIMIT 1) a ON true
                WHERE j.kind='research' AND j.state IN ('QUEUED','RUNNING','RETRY')""").fetchall()
            pending=[discovery_snapshot(r) for r in active]
            discovery_waiting = conn.execute("""SELECT count(*) AS n FROM job WHERE kind='research'
                AND state IN ('QUEUED','RUNNING','RETRY') AND payload->>'selection_lane'='DISCOVERY'""").fetchone()["n"]
            slots=max(0,min(capacity,(RESEARCH_BACKLOG_LIMIT+2)//3-discovery_waiting))
            items = discovery_batch(items,capacity,pending=pending,discovery_slots=slots)
            for row in sorted(items,key=lambda row:row["symbol"]):
                reason = "HELD_THESIS_REVIEW" if row["held"] else "PROMISING_MODEL_REFRESH" if row["research_tier"]==0 else "LIQUID_MARKET_DISCOVERY" if row["research_tier"]<=2 else "COVERAGE_DISCOVERY"
                self.queue.enqueue("research",{"symbol":row["symbol"],"automatic":True,
                    "reason":reason,"research_tier":row["research_tier"],"issuer_group":row["issuer_group"],
                    "selection_sector":row["selection_sector"],"selection_lane":row["selection_lane"],
                    "research_priority":row["research_priority"]},
                    f"{key}:{row['symbol']}",connection=conn,priority=10 if row["held"] else 6)
        return {"queued":len(items)}
