from bisect import bisect_left
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from time import monotonic

import numpy as np

from finding_alphas.adapters.http import SourceError
from finding_alphas.adapters.financial_models import ENGINES
from finding_alphas.db import now
from finding_alphas.research.service import RESEARCH_VERSION
from .allocation import (ACCOUNT_STOP, ENTRY_LIMIT, INDIVIDUAL_LIMIT, MIN_DAILY_OBSERVATIONS,
                         POLICY, REBALANCE_GAP, Candidate, optimize, score)
from .capital import affordable_buy_units, recovery_order, trade_amount
from .ledger import MAX_ORDER_UNITS, MIN_PURCHASE_CENTS, issuer_key, whole_shares
from .marks import portfolio_nav
from .policy import entry_price_ceiling, entry_price_proof, evaluate_live as evaluate
from .settlement import commit_cycle, order_quote_reason
from .quotes import planning_quote_reason
from .mandate import deployment_state
from .liquidity import remaining_purchase_capacity
from .learning import MODEL_KEY, apply_calibration,cohort_key
from .policy import POLICY_VERSION, TRADE_DISCIPLINE_VERSION
from .opportunities import purchase_opportunity
from .shadow import common_return_scenarios, observed_intervals, portfolio_diagnostics
from finding_alphas.research.selection import issuer_groups,listing_identities,listing_priority
from finding_alphas.research.alphas import alpha_manifest
from finding_alphas.research.forecasts import FORECAST_VERSION, predict_horizons
from finding_alphas.research.cross_section import MODEL_KEY as CROSS_SECTION_KEY, predict_cross_section
from finding_alphas.research.macro_regime import KEY as MACRO_KEY, regime_limits
from .event_risk import earnings_block
from .valuation_checks import anomalous_valuation


MAX_CANDIDATES = 48
MAX_REVIEWS = 320
REVIEW_BUDGET_SECONDS = 90
PRICE_SCALES = {"GBp":("GBP",100),"GBX":("GBP",100),"ZAc":("ZAR",100),"ILA":("ILS",100)}
EXIT_UPSIDE, EXIT_MOMENTUM, EXIT_P10 = -.18, -.12, -.45
EXIT_DRAWDOWN = .35
REFRESH_PRICE_CHANGE = .03
MAX_RISK_HISTORY_GAP = timedelta(days=30)
PROFIT_REVIEW_UPSIDE = .03


def economic_forecast(snapshot,filters,bundle,clock):
    if not bundle or not bundle.get("approved_models"):
        return dict(version=FORECAST_VERSION,status="NO_APPROVED_FORECAST",horizons={})
    available=(snapshot.get("selection_evidence") or {}).get("available_at") or snapshot["as_of"]
    manifest=alpha_manifest(snapshot,available)
    return predict_horizons(manifest,bundle,clock=clock,
        cohort=cohort_key(snapshot["version"],POLICY_VERSION,POLICY,filters))


def verified_exit(snapshot,signal,*,allow_valuation=True):
    if allow_valuation and signal["upside"]<=EXIT_UPSIDE and (
            signal["momentum"]<=EXIT_MOMENTUM or (signal["p10_upside"] or 0)<=EXIT_P10):
        return "THESIS_REVERSED"
    free_cash = snapshot["metrics"].get("free_cash_flow")
    fall = (snapshot.get("signals") or {}).get("peak_to_last")
    if free_cash is not None and free_cash<0 and fall is not None and fall>=EXIT_DRAWDOWN:
        return "NEGATIVE_CASH_AND_DRAWDOWN"
    return None


def research_price_changes(snapshot, mark):
    price_change = abs(float(mark["quote"]["price"])/float(snapshot["quote"]["price"])-1)
    prior_fx = (snapshot.get("fx") or {}).get("eur_per_unit")
    fx_change = abs(float(mark["fx"]["eur_per_unit"])/float(prior_fx)-1) if prior_fx else 0
    return price_change > REFRESH_PRICE_CHANGE, fx_change > REFRESH_PRICE_CHANGE


def make_plan(symbol,snapshot,current,**fields):
    return {
        "symbol":symbol,"name":snapshot.get("name") if snapshot else None,
        "analysis_id":snapshot["id"] if snapshot else None,"current_units":current,
        "target_units":current,"action":"HOLD","reasons":[],
        "thesis":{"status":"PENDING_DATA","analysis_id":snapshot["id"] if snapshot else None},**fields,
    }


def build_thesis(snapshot,decision,signal,*,exit_reason=None,needs_refresh=False,mark=None):
    from finding_alphas.research.memorandum import thesis_evidence

    ceiling = entry_price_ceiling(snapshot, decision)
    if ceiling:
        valuation = snapshot["valuation"]
        uncertainty = valuation.get("uncertainty") or {}
        comparison = (valuation.get("assumptions") or {}).get("comparison_price")
        quote = snapshot["quote"]
        if comparison is None and snapshot.get("reporting_currency")==quote["currency"]:
            comparison = float(quote["price"])
        if comparison and comparison>0:
            for name in ("p10","p90"):
                if uncertainty.get(name) is not None:
                    ceiling[name] = float(quote["price"])*uncertainty[name]/comparison
        ceiling["profit_review_price"] = float(ceiling["fair_value"])/(1+PROFIT_REVIEW_UPSIDE)
    return dict(
        status="INVALIDATED" if exit_reason else "PENDING_DATA" if needs_refresh else
               "VALIDATED_QUANTITATIVE" if decision["eligible"] and signal["upside"]>0 else "WEAKENED",
        analysis_id=snapshot["id"],analysis_as_of=snapshot["as_of"],strategy=decision["strategy"],
        eligible_at_analysis=(snapshot.get("selection_evidence") or {}).get("eligible"),
        eligible_under_current_policy=decision["eligible"],policy_version=decision["version"],reasons=([exit_reason] if exit_reason else
            ["PRICE_REQUIRES_RESEARCH_REFRESH"] if needs_refresh else [item["code"] for item in decision["reasons"]]),
        checks=decision["checks"],qualitative_pending=decision["qualitative_pending"],adaptation=decision.get("adaptation"),
        price_discipline=ceiling,
        evidence=thesis_evidence(snapshot, (mark or snapshot)["quote"]["price"]),
        observations={"upside":signal["upside"],"momentum_63":signal["momentum"],
                      "p10_upside":signal["p10_upside"],"free_cash_flow":snapshot["metrics"].get("free_cash_flow"),
                      "drawdown_recent":(snapshot.get("signals") or {}).get("peak_to_last")},
        invalidation={"upside":EXIT_UPSIDE,"momentum_63":EXIT_MOMENTUM,"p10_upside":EXIT_P10,
                      "negative_cash_drawdown":EXIT_DRAWDOWN},
    )


def size_target(plan,weight,capital,*,exit_reason=None):
    units = plan["current_units"]
    plan["target_weight"] = weight
    if exit_reason:
        plan.update(action="EXIT",target_units=0)
        plan["reasons"].append(exit_reason)
        return plan
    mark = Decimal(plan["mark"]["unit_eur"])
    target_cents = (Decimal(str(weight))*capital).quantize(Decimal("1"),rounding=ROUND_HALF_UP)
    goal = whole_shares(target_cents,mark)
    actual_weight = plan["current_weight"]
    if units and actual_weight<=INDIVIDUAL_LIMIT and abs(weight-actual_weight)<REBALANCE_GAP:
        goal = units
    if units and goal<units:
        goal = int(target_cents/100/mark)
    if goal>units:
        minimum = whole_shares(MIN_PURCHASE_CENTS,mark)
        requested = goal-units
        desired = max(minimum,requested)
        # Minimum-ticket rounding may use the rebalance band, never bypass the target cap.
        discrete_band = REBALANCE_GAP+float(mark*100/capital)
        cap = int(capital*min(INDIVIDUAL_LIMIT if units else ENTRY_LIMIT, weight+discrete_band))
        headroom = cap-int(mark*units*100)
        headroom = min(headroom,plan.get("max_purchase_cents",headroom))
        addition = affordable_buy_units(mark, min(desired, MAX_ORDER_UNITS), headroom)
        if addition<minimum:
            plan["target_weight"] = actual_weight
            plan["action"] = "HOLD" if units else "WAIT"
            plan["reasons"].append("MINIMUM_PURCHASE_EXCEEDS_LIMIT")
            return plan
        goal = units+addition
        if minimum>requested:
            plan["reasons"].append("MINIMUM_PURCHASE_ROUNDED_UP")
    if units and goal==0 and plan["metrics"]["upside"]>-.15:
        # An optimizer trim leaves at least one unit until the thesis warrants a full exit.
        goal = max(1,(units+1)//2)
    if goal==units:
        plan["reasons"].append("SIZE_WITHIN_REBALANCE_BAND")
    elif goal>units:
        plan.update(action="OVERWEIGHT" if units else "BUY",target_units=goal)
        _,gross,fee = trade_amount(mark,goal-units,is_buy=True)
        plan["purchase_preview"] = {"units":goal-units,"gross_cents":gross,"fees_cents":fee,"total_cents":gross+fee}
        plan["reasons"].append("IMPROVES_NET_TAIL_OBJECTIVE")
    elif goal==0:
        plan.update(action="EXIT",target_units=0)
        plan["reasons"].append("NEGATIVE_VALUE_AFTER_PORTFOLIO_RISK")
    else:
        plan.update(action="TRIM",target_units=goal)
        plan["reasons"].append("RISK_OR_TARGET_WEIGHT_REDUCTION")
    plan["target_weight"] = float(mark*plan["target_units"]*100/capital)
    return plan


class PortfolioManager:
    def __init__(self,services):
        self.db = services.db
        self.fx_client = getattr(services,'financial_hub_mcp',None)
        self.history = services.history
        self.providers = services.providers
        self.ledger = services.ledger
        self.queue = services.queue

    def latest_reviews(self,held,clock=None,*,filters=None,evaluations=None):
        clock = clock or now()
        rows = self.db.all("""
            WITH latest AS (
                SELECT DISTINCT ON(symbol) symbol,snapshot,as_of
                FROM analysis
                WHERE as_of<=%s AND (as_of>=%s-interval '26 hours' OR symbol=ANY(%s))
                ORDER BY symbol,as_of DESC,created_at DESC
            )
            SELECT l.symbol,l.snapshot||jsonb_strip_nulls(jsonb_build_object('isin',coalesce(i.isin,l.snapshot->>'isin'))) AS snapshot
            FROM latest l LEFT JOIN instrument i USING(symbol) WHERE l.symbol=ANY(%s) OR
                (snapshot->>'status'='COMPLETE' AND snapshot->>'version'=%s
                 AND (snapshot->'valuation'->>'upside')::float>0)
        """,(clock,clock,held,held,RESEARCH_VERSION))
        # Apply eligibility before the review cap. Fresh incomplete discovery must
        # never displace an older, still valid investment candidate.
        if filters is None:
            filters = self.ledger.filters()
        ranked, positions = [], {}
        for row in rows:
            snapshot, symbol = row["snapshot"], row["symbol"]
            if symbol in held:
                positions[symbol] = snapshot
                continue
            decision = evaluate(snapshot,filters,clock=lambda:clock,offline_replay=self.db.settings.offline_replay)
            if evaluations is not None:
                evaluations[symbol] = decision
            opinion = score(snapshot,float(snapshot["quote"]["price"])) if snapshot.get("quote") else None
            ranked.append((not decision["eligible"],-(opinion["score"] if opinion else -1),symbol,snapshot))
        with self.db.transaction() as conn:
            held_identities = listing_identities(conn,held)
        groups = issuer_groups([*(r[3] for r in ranked),*held_identities])
        held_groups = {groups[symbol] for symbol in held}
        listings = {}
        for row in ranked:
            group = groups[row[2]]
            if group in held_groups:
                continue
            old = listings.get(group)
            if old is None or (not row[0],listing_priority(row[3]))>(not old[0],listing_priority(old[3])):
                listings[group] = row
        ranked = sorted(listings.values(),key=lambda row:row[:3])
        return positions | {symbol:snapshot for _,_,symbol,snapshot in ranked[:MAX_REVIEWS]}

    def mark(self,symbol):
        quote,fx,rates,fresh = self.ledger.quote_eur(symbol,reconcile_actions=False)
        if quote.price<=0 or fx<=0:
            raise ValueError("Precio o tipo de cambio fuera de dominio.")
        return {"status":"OBSERVED" if fresh else "STALE","quote":quote.document(),"fx":rates,
                "unit_eur":str(quote.price*fx)}

    def historical_eur(self,snapshot,fx_cache,*,as_of=None):
        rows = self.history.read(snapshot["history_ref"])
        unit = snapshot["market_series"]["currency"]
        currency,scale = PRICE_SCALES.get(unit,(unit,1))
        cutoff = (as_of or now()).date()
        prices = {row["at"].date():row["adjusted_close"]/scale for row in rows
                  if row["adjusted_close"] and row["adjusted_close"]>0 and row["at"].date()<cutoff}
        if not prices or not currency:
            return {}
        if currency=="EUR":
            return prices
        start, end = min(prices)-timedelta(days=15), max(prices)
        cached = fx_cache.get(currency)
        if cached is None or len(cached)<5 or start<cached[3] or end>cached[4]:
            if cached and len(cached)>=5:
                start, end = min(start,cached[3]), max(end,cached[4])
            rates,source = self.providers.fx_history(currency,start,end)
            fx_cache[currency] = rates,sorted(rates),source,start,end
        rates,dates = fx_cache[currency][:2]
        converted = {}
        for day,price in prices.items():
            index = bisect_left(dates,day)-1
            if index>=0 and (day-dates[index]).days<=7:
                converted[day] = price*rates[dates[index]]
        return converted

    def held_risk_series(self,symbol,snapshot,fx_cache,clock):
        try:
            prices = self.historical_eur(snapshot,fx_cache,as_of=clock) if snapshot and snapshot.get("history_ref") else {}
        except (ValueError,OSError,SourceError):
            prices = {}
        if len(prices)>=MIN_DAILY_OBSERVATIONS+1 and max(prices)>=clock.date()-MAX_RISK_HISTORY_GAP:
            return prices
        capture = self.db.one("""SELECT document->'prices' AS prices FROM evaluation_capture
            WHERE symbol=%s AND at BETWEEN %s-interval '7 days' AND %s AND document->>'base_currency'='EUR'
            ORDER BY at DESC,id DESC LIMIT 1""",(symbol,clock,clock))
        if not capture or not capture["prices"]:
            return {}
        dated = {date.fromisoformat(day):value for day,value in capture["prices"].items()
                 if day<clock.date().isoformat() and value and np.isfinite(value) and value>0}
        return dated if dated and max(dated)>=clock.date()-timedelta(days=7) else {}

    def _refresh(self,symbol,reason):
        stamp = now()
        self.queue.enqueue("research",{"symbol":symbol,"automatic":True,
                           "reason":reason},
                           f"managed-review:{RESEARCH_VERSION}:{symbol}:{int(stamp.timestamp())//900}",priority=12)

    def previous_theses(self, symbols: list[str]) -> dict:
        if not symbols:
            return {}
        return {row["symbol"]:row["thesis"] for row in self.db.all("""
            SELECT DISTINCT ON (d.symbol) d.symbol,d.document->'thesis' AS thesis
            FROM manager_decision d JOIN manager_run r ON d.run_id=r.id
            WHERE d.symbol=ANY(%s) AND d.document ? 'thesis'
            ORDER BY d.symbol,r.at DESC,r.id DESC
        """,(symbols,))}

    def hub_review(self, identifier):
        """Review the newest individual reports without opening an execution channel."""
        from psycopg.types.json import Jsonb
        from finding_alphas.research.math_approval import review_snapshot
        from finding_alphas.research.hub_committee import positive_ev, review_metrics
        prior = self.db.one("SELECT summary FROM manager_run WHERE id=%s", (identifier,))
        if prior:
            return prior["summary"]
        from hashlib import sha256
        from finding_alphas.research.service import canonical
        from .hub_simulation import update_book
        from .hub_styles import STRATEGY
        from ..research.valuation import ModelInputs
        rows = self.db.all("""SELECT DISTINCT ON(coalesce(snapshot #>> '{company,listing_id}',symbol)) snapshot,snapshot_hash FROM analysis
            WHERE as_of BETWEEN now()-interval '24 hours' AND now()
              AND snapshot->>'version'=%s AND snapshot->'hub_parameters' IN (%s,%s)
            ORDER BY coalesce(snapshot #>> '{company,listing_id}',symbol),as_of DESC,created_at DESC,id DESC""",(RESEARCH_VERSION,
            Jsonb(vars(ModelInputs(discount_mode="AUTO"))),Jsonb(vars(ModelInputs()))))
        plans, approved = [], []
        for row in rows:
            snapshot = row["snapshot"]
            if (not snapshot.get("hub_parameters") or sha256(canonical(snapshot).encode()).hexdigest()!=row["snapshot_hash"]
                    or not review_snapshot(snapshot)["delivery_allowed"]):
                continue
            approved.append(snapshot)
            metrics = review_metrics(snapshot)
            positive = positive_ev(snapshot)
            plans.append(make_plan(snapshot["symbol"],snapshot,0, action="WAIT",
                         reasons=["PAPER_ONLY"],
                         **metrics,
                         positive_ev=positive,strategy=STRATEGY,simulation_blocker="Gestión en pausa",
                         upside=snapshot["valuation"]["upside"],isin=snapshot.get("isin"),
                         neural_skill=snapshot["neural_validation"]["skill"],
                         subjective_upside=snapshot["thesis"]["subjective"]/float(snapshot["quote"]["price"])-1,
                         joint_upside=(snapshot.get("thesis") or {}).get("combined_upside"),
                         macro_status=(snapshot.get("macro") or {}).get("status"),
                         recommendation="WAIT",
                         synthesis=snapshot["pre_delivery_audit"]["agent_synthesis"],
                         thesis=snapshot["pre_delivery_audit"]["thesis_review"]))
        from ..research.hub_fx import risk_fx_histories
        currencies = [s["reporting_currency"] for s in approved if s.get("fx")]
        fx_histories = risk_fx_histories(self.fx_client,self.db.settings.storage/"financial-hub",currencies,now) if self.db.settings.launch_authority else {}
        summary = dict(status="MCP_REVIEW_ONLY",candidate_reviews=len(plans),
                       eligible_candidates=0,positive_ev=sum(p["positive_ev"] for p in plans),
                       rejected=len(rows)-len(plans),execution=False,screening=[])
        with self.db.transaction() as conn:
            inserted = conn.execute("""INSERT INTO manager_run(id,summary) VALUES(%s,%s)
                ON CONFLICT DO NOTHING RETURNING id""",(identifier,Jsonb(summary))).fetchone()
            if not inserted:
                return conn.execute("SELECT summary FROM manager_run WHERE id=%s",
                                    (identifier,)).fetchone()["summary"]
            if self.db.settings.launch_authority:
                simulation = update_book(conn, approved, now(),plans,fx_histories)
                if simulation:
                    summary["simulation"] = simulation
                    summary["screening"] = [dict(symbol=p["symbol"],name=p["name"],
                        conservative_ev=p["synthesis"]["conservative_ev"],model_net=p.get("model_net"),
                        target_cents=p["target_cents"]) for p in plans if p["action"] in ("BUY","OVERWEIGHT")]
                    summary["eligible_candidates"] = len(summary["screening"])
                    conn.execute("UPDATE manager_run SET summary=%s WHERE id=%s",(Jsonb(summary),identifier))
            for plan in plans:
                conn.execute("""INSERT INTO manager_decision(run_id,symbol,analysis_id,action,status,document)
                    VALUES(%s,%s,%s,%s,'OBSERVED',%s)""",
                    (identifier,plan["symbol"],plan["analysis_id"],plan["action"],Jsonb(plan)))
        return summary

    def cycle(self,identifier):
        prior = self.db.one("SELECT summary FROM manager_run WHERE id=%s",(identifier,))
        if prior:
            return prior["summary"]
        clock = now()
        deadline = monotonic()+REVIEW_BUDGET_SECONDS
        book = self.ledger.state()
        account = book["account"]
        if not account:
            return {"status":"ACCOUNT_UNAVAILABLE"}
        held = defaultdict(list)
        for lot in book["lots"]:
            held[lot["symbol"]].append(lot)
        # Synchronise corporate actions before sizing or reading units. Quotes and the book
        # must describe the same share basis. A failure freezes that holding below.
        def refresh_holding(symbol):
            try:
                self.ledger.mark(symbol)
            except (SourceError, ValueError, OSError):
                return symbol
            return None
        action_failures = set()
        if held:
            with ThreadPoolExecutor(max_workers=4) as quotes:
                action_failures = set(filter(None,quotes.map(refresh_holding,held)))
            book = self.ledger.state()
            held = defaultdict(list)
            for lot in book["lots"]:
                held[lot["symbol"]].append(lot)
            account = book["account"]
        nav = portfolio_nav(self.db)
        capital = nav["risk_nav_cents"] or nav["net_nav_cents"] or account["cash_cents"]+sum(lot["cost_cents"] for lot in book["lots"])
        if capital<=0:
            return commit_cycle(self.db,identifier,{"capital_cents":0,"status":"NO_CAPITAL"},[])
        deployment = deployment_state(self.db,nav,clock)
        risk_drawdown = nav["risk_drawdown"]
        stop = risk_drawdown is not None and risk_drawdown<=-ACCOUNT_STOP
        policy = self.ledger.filters()
        evaluations = {}
        reviews = self.latest_reviews(list(held),clock,filters=policy,evaluations=evaluations)
        probability_row = self.db.one("SELECT value FROM app_config WHERE key=%s", (CROSS_SECTION_KEY,))
        probability_bundle = probability_row["value"] if probability_row else None
        peer_reviews = []
        if probability_bundle and probability_bundle.get("model"):
            peer_reviews = self.db.all("""SELECT DISTINCT ON(symbol) symbol,snapshot FROM analysis WHERE as_of BETWEEN %s AND %s
                AND snapshot->>'version'=%s AND snapshot->>'status'='COMPLETE' ORDER BY symbol,as_of DESC,created_at DESC""",
                (clock.replace(hour=0,minute=0,second=0,microsecond=0), clock, RESEARCH_VERSION))
        cohort = [dict(symbol=symbol, entry=snapshot["as_of"][:10], alpha=alpha_manifest(snapshot,
                  (snapshot.get("selection_evidence") or {}).get("available_at") or snapshot["as_of"]))
                  for row in peer_reviews for symbol,snapshot in [(row["symbol"],row["snapshot"])]]
        probabilities = predict_cross_section(cohort, probability_bundle, clock=clock)
        macro_row = self.db.one("SELECT value FROM app_config WHERE key=%s", (MACRO_KEY,))
        macro = macro_row["value"] if macro_row else {}
        if macro and not timedelta(0) <= clock-datetime.fromisoformat(macro["available_at"]) <= timedelta(days=3):
            macro = {}
        learned = self.db.one("SELECT value FROM app_config WHERE key=%s",(MODEL_KEY,))
        calibration = learned["value"] if learned else None
        forecast_row=self.db.one("SELECT value FROM app_config WHERE key='quant_forecast:current'")
        forecast_bundle=forecast_row["value"] if forecast_row else None
        from .experience import KEY as EXPERIENCE_KEY,apply_experience
        experience_row=self.db.one("SELECT value FROM app_config WHERE key=%s",(EXPERIENCE_KEY,))
        experience=experience_row["value"] if experience_row else None
        eligible,screening = [],[]
        for symbol,snapshot in reviews.items():
            if symbol in held:
                continue
            result = evaluations[symbol]
            if not result["eligible"]:
                if snapshot.get("valuation",{}).get("upside",0) is not None and (snapshot.get("valuation",{}).get("upside") or 0)>0:
                    screening.append(dict(symbol=symbol,name=snapshot.get("name"),analysis_id=snapshot["id"],
                        analysis_as_of=snapshot["as_of"],upside=None if anomalous_valuation(snapshot) else snapshot["valuation"].get("upside"),
                        blockers=[r["code"] for r in result["reasons"]]))
                continue
            signal = score(snapshot,float(snapshot["quote"]["price"]))
            if signal:
                signal = apply_calibration(signal,snapshot,policy,calibration,clock=clock)
                signal = apply_experience(signal,snapshot,policy,experience,clock=clock)
            if signal and signal["score"]>0:
                probability = probabilities.get(symbol, {})
                rank = probability.get("expected_sector_excess_return", 0.) if probability.get("status") == "APPROVED" else 0.
                eligible.append((signal["score"]+float(np.clip(rank,-.03,.03)),symbol,result,signal))
        eligible.sort(reverse=True)
        groups = issuer_groups(list(reviews.values()))
        choices,issuers = {},{groups[symbol] for symbol in held if symbol in groups}
        for _,symbol,result,signal in eligible:
            issuer = groups[symbol]
            if issuer not in issuers and len(choices)<MAX_CANDIDATES:
                choices[symbol] = result,signal
                issuers.add(issuer)
        # Collect quotes concurrently within a single latency budget, in score
        # order. A slow symbol leaves the others available for consideration.
        quote_tasks = {}
        if choices and monotonic()<deadline:
            quotes = ThreadPoolExecutor(max_workers=6)
            try:
                quote_tasks = {symbol:quotes.submit(self.mark,symbol) for symbol in choices}
                wait(quote_tasks.values(),timeout=min(20,max(0,deadline-monotonic())))
            finally:
                quotes.shutdown(wait=False,cancel_futures=True)
        previous = self.previous_theses(list(held)+list(choices))
        recent = self.db.all("""
            SELECT DISTINCT ON(symbol) symbol,at,kind FROM paper_event
            WHERE at BETWEEN %s-interval '90 minutes' AND %s AND kind IN ('BUY','SELL') ORDER BY symbol,at DESC
        """,(clock,clock))
        traded = {row["symbol"] for row in recent}
        latest_trades = {r["symbol"]:r for r in self.db.all("""
            SELECT DISTINCT ON(symbol) symbol,at,kind FROM paper_event
            WHERE symbol=ANY(%s) AND at<=%s AND kind IN ('BUY','SELL') ORDER BY symbol,at DESC,id DESC
        """,(list(held)+list(choices),clock))}
        # Current lot units incorporate splits. Cost per current unit gives a
        # comparable reference even after a split or a partial FIFO sale.
        last_purchases = {r["symbol"]:r for r in self.db.all("""
            SELECT DISTINCT ON(l.symbol) l.symbol,e.at,l.cost_cents,l.units
            FROM paper_lot l JOIN paper_event e ON e.id=l.id
            WHERE l.symbol=ANY(%s) AND e.kind='BUY' AND e.at<=%s
            ORDER BY l.symbol,e.at DESC,e.id DESC
        """,(list(held),clock))}
        plans, candidates, price_series, fx_cache = {},[],{},{}
        from finding_alphas.research.financial_models import model_context_at
        contexts = {r["key"].split(":",1)[1]:model_context_at(r["value"],clock) for r in self.db.all("""SELECT key,value FROM app_config
            WHERE key=ANY(%s) AND (value->>'available_at')::timestamptz BETWEEN %s-interval '7 days' AND %s""",
            ([f"financial_model_context:{symbol}" for symbol in [*held,*choices]],clock,clock))}
        frozen_region,frozen_style,exits = defaultdict(float),defaultdict(float),{}
        has_unknown_position = False
        isolated_evidence=[]
        missing_risk = []
        observed_weights = {p["symbol"]:0 for p in nav["positions"]}
        for position in nav["positions"]:
            value = position["value_cents"]
            observed_weights[position["symbol"]] += (position["cost_cents"] if value is None else value)/capital
        for symbol,buffer in nav["reference_buffers"].items():
            observed_weights[symbol] += buffer/capital
        for symbol in list(held)+list(choices):
            lots = held.get(symbol,[])
            snapshot = reviews.get(symbol)
            units = sum(lot["units"] for lot in lots)
            record = make_plan(symbol,snapshot,units)
            record["calibrated_signal"] = probabilities.get(symbol)
            record["research_engines"] = contexts.get(symbol,{}).get("engines",{})
            if snapshot:
                from finding_alphas.research.qualitative import qualitative_context
                record["qualitative_context"]=qualitative_context(snapshot,as_of=clock)
            new_policy = None
            if symbol in choices:
                new_policy,signal = choices[symbol]
                record.update(strategy=new_policy["strategy"],metrics=signal,thesis=build_thesis(snapshot,new_policy,signal))
            if symbol in action_failures:
                plan,risk_input,series,exit_reason = record|{"action":"WAIT","reasons":["CORPORATE_ACTION_OR_MARK_UNAVAILABLE"]},None,None,None
            elif symbol in nav["reference_buffers"]:
                plan,risk_input,series,exit_reason = record|{"action":"WAIT","reasons":["HELD_REFERENCE_ONLY"]},None,None,None
            elif symbol in choices and (symbol not in quote_tasks or not quote_tasks[symbol].done()
                                        or quote_tasks[symbol].cancelled()):
                plan,risk_input,series,exit_reason = record|{"action":"WAIT","reasons":["QUOTE_FETCH_TIMEOUT"]},None,None,None
            elif monotonic()<deadline:
                plan,risk_input,series,exit_reason = self.consider(record,snapshot,lots,new_policy,capital,clock,fx_cache,traded,
                    calibration=calibration,last_trade=latest_trades.get(symbol),last_purchase=last_purchases.get(symbol),
                    forecast_bundle=forecast_bundle,experience=experience,filters=policy,quote_task=quote_tasks.get(symbol))
            else:
                plan,risk_input,series,exit_reason = record|{"action":"WAIT","reasons":["REVIEW_TIME_BUDGET"]},None,None,None
            prior_thesis = previous.get(symbol)
            if prior_thesis:
                plan["thesis"]["previous_status"] = prior_thesis["status"]
                plan["thesis"]["previous_analysis_id"] = prior_thesis.get("analysis_id")
            plan["thesis"]["reviewed_at"] = clock.isoformat()
            plan["thesis"]["entry_analysis_ids"] = sorted({lot["analysis_ref"] for lot in lots})
            plans[symbol] = plan
            if units and observed_weights.get(symbol,0)>INDIVIDUAL_LIMIT:
                # Concentration is a hard mandate even when fundamentals need refreshing.
                current_mark = next((lot.get("mark") for lot in lots if lot.get("mark")),None)
                if current_mark and planning_quote_reason(current_mark,clock) is None:
                    unit_eur = Decimal(current_mark["unit_eur"])
                    target = int(Decimal(capital)*Decimal(str(INDIVIDUAL_LIMIT-.0005))/100/unit_eur)
                    plan.update(action="TRIM" if target else "EXIT",target_units=target,mark=current_mark,
                                current_weight=observed_weights[symbol],target_weight=float(unit_eur*target*100/capital))
                    plan["reasons"].append("POSITION_CONCENTRATION_BREACH")
            if exit_reason:
                exits[symbol] = exit_reason
            if risk_input and series:
                sector = (snapshot.get("sector") or "").casefold()
                plan["sector"] = sector
                cap = max(risk_input.minimum, risk_input.limit*regime_limits(macro, sector))
                candidates.append(replace(risk_input, sector=sector, limit=cap))
                price_series[symbol]=series
            elif units:
                weight = observed_weights.get(symbol,0)
                # Operationally frozen is still economically exposed. Include its returns
                # with an equality bound; never substitute a scalar weight for scenarios.
                series = self.held_risk_series(symbol,snapshot,fx_cache,clock)
                if len(series)>=MIN_DAILY_OBSERVATIONS+1:
                    candidates.append(Candidate(symbol,lots[0]["region"],lots[0]["style"],weight,weight,0,fixed=True,
                        sector=((snapshot or {}).get("sector") or "").casefold()))
                    price_series[symbol] = series
                    if plan["action"]=="WAIT":
                        isolated_evidence.append(dict(symbol=symbol,reasons=list(plan["reasons"]),
                            treatment="FIXED_HOLDING_WITH_OBSERVED_RISK"))
                else:
                    missing_risk.append(symbol)
                # An incomplete thesis freezes that holding, but is not missing
                # portfolio risk when its mark and full EUR scenarios are known.
                # Unreconciled corporate actions, missing marks and histories
                # still block new purchases for the entire account.
                has_unknown_position |= symbol in action_failures or len(series)<MIN_DAILY_OBSERVATIONS+1

        # Closed-market entries may be planned when no executable opportunity is
        # present. During a live window they cannot consume the buying budget.
        execution_window = any(not asset.fixed and not plans[asset.symbol].get("execution_blockers")
                               and (asset.limit-asset.weight)*capital >= MIN_PURCHASE_CENTS
                               for asset in candidates)
        if execution_window:
            available = []
            for asset in candidates:
                plan = plans[asset.symbol]
                if not plan.get("execution_blockers"):
                    available.append(asset)
                elif asset.symbol in held:
                    available.append(replace(asset,fixed=True,limit=asset.weight))
                else:
                    plan.update(action="WAIT")
                    plan["reasons"].extend(plan["execution_blockers"])
            candidates = available
        candidates,common_intervals = self.aligned(candidates,price_series,plans,held,frozen_region,frozen_style)
        frozen_weight = sum(frozen_region.values())
        inputs = None
        result = None
        economic_plan=None
        regime=None
        factors=None
        buy_guard_reason = ("PORTFOLIO_MARKS_INCOMPLETE" if not nav["allocation_ready"]
                            else "PORTFOLIO_RISK_GUARD" if stop or has_unknown_position else None)
        allocation_blocker = "COMMON_RISK_HISTORY_INSUFFICIENT"
        missing_risk += [symbol for symbol in held if symbol not in {x.symbol for x in candidates}]
        intraday = self.db.one("""SELECT max((document->>'net_nav_cents')::bigint) AS peak FROM paper_nav
            WHERE at>=%s AND at<=%s AND (document->>'complete')::boolean""",
            (clock.replace(hour=0,minute=0,second=0,microsecond=0),clock))
        peak = intraday["peak"] if intraday else None
        intraday_drawdown = capital/max(capital,peak)-1 if nav["allocation_ready"] and peak else None
        stored_guard = self.db.one("SELECT value FROM app_config WHERE key='intraday_breaker:current'")
        previous_guard = stored_guard["value"] if stored_guard else {}
        cap = previous_guard.get("equity_cap") if previous_guard.get("date") == str(clock.date()) else None
        if cap is None and (stop or (intraday_drawdown is not None and intraday_drawdown <= -.03)):
            cap = .5*sum(observed_weights.values())
        risk_controls = dict(breaker_active=cap is not None,equity_cap=cap,intraday_drawdown=intraday_drawdown)
        if cap is not None and not buy_guard_reason:
            buy_guard_reason = "PORTFOLIO_RISK_GUARD"
        block_new = buy_guard_reason is not None
        risk_context = None
        if candidates and not missing_risk and len(common_intervals)>=MIN_DAILY_OBSERVATIONS:
            intervals,observations = common_return_scenarios(candidates,price_series)
            from .factors import common_market_betas, factor_risk
            from finding_alphas.research.outcomes import DEFAULT_BENCHMARK
            reference = self.db.one("""SELECT document FROM evaluation_capture WHERE symbol=%s AND at<=%s
                ORDER BY at DESC,id DESC LIMIT 1""",(DEFAULT_BENCHMARK,clock))
            benchmark = reference["document"] if reference else {}
            betas = common_market_betas(observations, intervals, benchmark.get("prices",{})) if benchmark.get("base_currency")=="EUR" else None
            if betas is not None:
                candidates = [replace(a,beta=float(b)) for a,b in zip(candidates,betas)]
            allocation_blocker = ("PORTFOLIO_MARKS_INCOMPLETE" if not nav["allocation_ready"]
                                  else "RISK_ALLOCATION_INFEASIBLE")
            result = optimize(candidates,observations,locked_weight=frozen_weight,
                              locked_region=frozen_region,locked_style=frozen_style,
                              block_new=block_new,
                              equity_cap=min(1., macro.get("equity_cap", 1.)),
                              equity_target=None,
                              turnover_budget=deployment.get("cycle_buy_budget_cents",0)/capital if deployment.get("status")!="COMPLETE" else None)
            if result:
                allocation_blocker = None
                relaxed = set(result["relaxed_holding_floors"])
                candidates = [replace(a,minimum=0.) if a.symbol in relaxed else a for a in candidates]
                from finding_alphas.research.tail_lab import robust_tail
                result["distributional_tail_diagnostic"]=robust_tail(observations,[a.weight for a in candidates])
                from finding_alphas.research.regimes import regime_filter
                from .planning import plan_sequence,execution_drag
                from .allocation import tail_risk
                from .adaptive_risk import conditional_scenarios
                regime=regime_filter(observations.mean(axis=1))
                factors=factor_risk(observations,[a.symbol for a in candidates],[a.weight for a in candidates],reviews)
                costs={}
                for asset in candidates:
                    plan=plans[asset.symbol]
                    liquidity=(reviews.get(asset.symbol, {}).get("metrics") or {}).get("daily_turnover_eur")
                    opinion=plan.get("metrics") or {}
                    if plan.get("mark") and liquidity and liquidity>0 and opinion.get("annual_vol") is not None:
                        costs[asset.symbol]=execution_drag(float(plan["mark"]["unit_eur"]),550.,
                            liquidity,opinion["annual_vol"])["fraction"]
                market_caps = [(reviews.get(a.symbol,{}).get("metrics") or {}).get("market_cap_eur") for a in candidates]
                economic_plan=plan_sequence(candidates,observations,{s:p.get("forecast",{}) for s,p in plans.items()},
                    equity_target=None,
                    turnover_budget=result["turnover_limit"],regime=regime,costs=costs,blocked=block_new,
                    market_caps=market_caps if all(x and x>0 for x in market_caps) else None,
                    equity_cap=macro.get("equity_cap", 1.))
                from .capital_decision import attach_capital_risk
                attach_capital_risk(plans,candidates,observations,regime=regime,diagnostic=result["adaptive_risk"])
                if economic_plan["status"]=="PLANNED":
                    weights=[economic_plan["weights"][a.symbol] for a in candidates]
                    conditioned,_=conditional_scenarios(observations)
                    result.update(weights=economic_plan["weights"],target_risk=tail_risk(observations,weights),
                        turnover=float(np.abs(np.asarray(weights)-[a.weight for a in candidates]).sum()),
                        method="Control predictivo económico a tres etapas; retornos a 21 intervalos y costes explícitos",
                        objective_basis=economic_plan["units"])
                    result["adaptive_risk"]["target_conditional_risk"]=tail_risk(conditioned,weights)
                    result["adaptive_risk"]["target_worst_es95"]=max(result["target_risk"]["es95_daily"],
                        result["adaptive_risk"]["target_conditional_risk"]["es95_daily"])
                from .adaptive_risk import exposure_control
                target, risk_controls = exposure_control(observations, [a.weight for a in candidates],
                    [result["weights"][a.symbol] for a in candidates], drawdown=intraday_drawdown,
                    peak_drawdown=risk_drawdown, latch=cap)
                excessive_current_volatility = risk_controls["recent_current_volatility"] > risk_controls["target_annual_volatility"]
                risk_controls["volatility_buy_guard"] = excessive_current_volatility
                if not buy_guard_reason:
                    if risk_controls["breaker_active"]:
                        buy_guard_reason = "PORTFOLIO_RISK_GUARD"
                    elif excessive_current_volatility:
                        buy_guard_reason = "VOLATILITY_BUY_GUARD"
                block_new = buy_guard_reason is not None
                for i,a in enumerate(candidates):
                    if a.fixed:
                        target[i] = a.weight
                    result["weights"][a.symbol] = float(target[i])
                result["target_risk"] = tail_risk(observations,target)
                conditioned,_=conditional_scenarios(observations)
                result["adaptive_risk"]["target_conditional_risk"]=tail_risk(conditioned,target)
                result["adaptive_risk"]["target_worst_es95"]=max(result["target_risk"]["es95_daily"],
                    result["adaptive_risk"]["target_conditional_risk"]["es95_daily"])
                result["turnover"] = float(np.abs(target-np.asarray([a.weight for a in candidates])).sum())
                invested = float(target.sum())
                result["factor_constraints"] = dict(sector_limit=.25, beta_benchmark=DEFAULT_BENCHMARK,
                    beta_status="ENFORCED_ON_INVESTED_SLEEVE" if betas is not None else "BENCHMARK_HISTORY_UNAVAILABLE",
                    beta_target_nav=float(target@betas) if betas is not None else None,
                    beta_target_invested=float(target@betas/invested) if betas is not None and invested else None)
            inputs = {"start":intervals[0][0].isoformat() if intervals else None,
                      "end":intervals[-1][1].isoformat() if intervals else None,"assets":[x.symbol for x in candidates],
                      "interval_basis":"Mismos intervalos observados entre cierres; sin acumular sesiones de otros mercados",
                      "observations":len(intervals),
                      "fx_sources":{k:v[2] for k,v in fx_cache.items()}}
            if nav["allocation_ready"] and not has_unknown_position:
                risk_context = candidates,observations
        for candidate in candidates:
            plan = plans[candidate.symbol]
            if candidate.fixed or "POSITION_CONCENTRATION_BREACH" in plan["reasons"]:
                continue
            if candidate.symbol in exits:
                size_target(plan,0,capital,exit_reason=exits[candidate.symbol])
            elif result:
                weight = result["weights"][candidate.symbol]
                if not plan["current_units"] and not weight:
                    plan.update(action="WAIT",target_weight=0)
                    if (plan.get("purchase_opportunity") or {}).get("allowed"):
                        plan["reasons"].append(buy_guard_reason or "NO_PORTFOLIO_ALLOCATION")
                else:
                    plan["allocation_limit"] = candidate.limit
                    if risk_controls.get("target_exposure_scale",1) < 1:
                        plan["allocation_limit"] = min(candidate.limit,weight)
                    plan["capital_cents"] = capital
                    if weight>plan["current_weight"]+1e-10:
                        if block_new:
                            plan["reasons"].append(buy_guard_reason)
                            plan["action"] = "HOLD" if plan["current_units"] else "WAIT"
                        else:
                            # A symmetric continuous solution can split the entire first
                            # stage into untradeable lots. Only round persistent buys,
                            # retaining the cycle budget and all post-fill constraints.
                            if (economic_plan and economic_plan.get("status")=="PLANNED" and risk_controls.get("target_exposure_scale",1)>=1
                                    and (weight-candidate.weight)*capital<MIN_PURCHASE_CENTS):
                                future = [stage[candidate.symbol] for stage in economic_plan["sequence"]]
                                if all(a<=b+1e-8 for a,b in zip(future,future[1:])):
                                    minimum = candidate.weight+MIN_PURCHASE_CENTS/capital
                                    plan["continuous_weight"] = weight
                                    weight = min(minimum,candidate.limit)
                            plan.update(desired_weight=weight,purchase_allowed=True,
                                        action="HOLD" if plan["current_units"] else "WAIT")
                    else:
                        if weight < candidate.weight and (risk_controls.get("breaker_active") or risk_controls.get("volatility_buy_guard")
                                                          or risk_controls.get("target_exposure_scale", 1) < 1):
                            goal = int(Decimal(str(weight))*capital/100/Decimal(plan["mark"]["unit_eur"]))
                            if goal < plan["current_units"]:
                                plan.update(action="TRIM" if goal else "EXIT", target_units=goal, target_weight=weight)
                                plan["reasons"].append("CIRCUIT_BREAKER_REDUCTION" if risk_controls.get("breaker_active") else "VOLATILITY_TARGET_REDUCTION")
                        else:
                            size_target(plan,weight,capital)
            else:
                plan.update(action="WAIT")
                plan["reasons"].append(allocation_blocker)
        for symbol,reason in exits.items():
            plan = plans[symbol]
            if plan.get("mark") and plan["action"]!="EXIT":
                size_target(plan,0,capital,exit_reason=reason)
        if risk_controls.get("breaker_active") and sum(observed_weights.values()) > risk_controls["equity_cap"]:
            fraction = risk_controls["equity_cap"]/sum(observed_weights.values())
            for symbol,lots in held.items():
                if symbol in action_failures:
                    continue
                plan = plans[symbol]
                mark = plan.get("mark") or next((lot["mark"] for lot in lots if lot.get("mark")),None)
                if not mark or order_quote_reason(mark,clock):
                    continue
                target = min(plan["target_units"],int(plan["current_units"]*fraction))
                plan.update(action="TRIM" if target else "EXIT", target_units=target, mark=mark,
                            target_weight=float(Decimal(mark["unit_eur"])*target*100/capital))
                if "CIRCUIT_BREAKER_REDUCTION" not in plan["reasons"]:
                    plan["reasons"].append("CIRCUIT_BREAKER_REDUCTION")
        from .markov_selection import selection_report
        markov_selection = selection_report(choices, held, price_series, nav, clock)
        summary = dict(
            status="COMPLETE" if result else "REVIEWED",
            policy=POLICY,trade_discipline=TRADE_DISCIPLINE_VERSION,
            capital_cents=capital,at=clock.isoformat(),held_symbols=len(held),
            candidate_reviews=len(reviews),candidate_review_limit=MAX_REVIEWS+len(held),eligible_candidates=len(eligible),
            portfolio_guard={"drawdown":risk_drawdown,"risk_stop":stop or risk_controls.get("breaker_active",False),"missing":nav["missing"],
                             "stale":nav["stale"],"unknown_held_risk":has_unknown_position,
                             "isolated_evidence":isolated_evidence,"marks_complete":nav["allocation_ready"],
                             "reference_buffers":nav["reference_buffers"],
                             "allocation_blocker":allocation_blocker,"buy_blocker":buy_guard_reason},
            optimizer=result,inputs=inputs,markov_selection=markov_selection,
            economic_plan=economic_plan,regime=regime,macro_regime=macro,risk_controls=risk_controls,factor_risk=factors,
            learning={"status":calibration.get("status") if calibration else "AWAITING_FIRST_FIT",
                      "fitted_at":calibration.get("fitted_at") if calibration else None,
                      "compatible_models":len(calibration.get("models",{})) if calibration else 0,
                      "applied_symbols":[s for s,p in plans.items() if
                          (p.get("metrics",{}).get("learning") or {}).get("status")=="APPLIED"],
                      "rejected_cohorts":calibration.get("rejected_cohorts",{}) if calibration else {}},
            allocation_engine="joint-whole-shares-1",
            research_engines={engine:sum(p["research_engines"].get(engine,{}).get("status")=="RESEARCH_OUTPUT_AVAILABLE"
                                         for p in plans.values()) for engine in ENGINES},
            shadow_analysis=portfolio_diagnostics(candidates,[x.weight for x in candidates],reviews) |
                {"coverage_complete":not missing_risk and bool(result)},
            deployment=deployment,
            screening=sorted(screening,key=lambda s:(len(s["blockers"]),-(s["upside"] or 0)))[:20],
        )
        deployment["planned_purchases_cents"] = sum(p.get("purchase_preview",{}).get("total_cents",0) for p in plans.values())
        deployment["allocation_floor_enforced"]=False
        deployment["decision_mode"]="OPPORTUNITY_DRIVEN"
        deployment["unplanned_due_cents"] = max(0,deployment.get("cycle_buy_budget_cents",0)-deployment["planned_purchases_cents"])
        deployment["blockers"] = sorted({reason for p in plans.values() if p["action"] in {"WAIT","HOLD"} for reason in p["reasons"]})
        summary["portfolio_guard"]["missing_risk_symbols"] = sorted(set(missing_risk))
        summary["portfolio_guard"]["risk_complete"] = risk_context is not None
        if result:
            from .adaptive_risk import VOLATILITY_REDUCTION_COOLDOWN
            summary["risk_controls"]["recent_trim_cutoff"] = intervals[-VOLATILITY_REDUCTION_COOLDOWN][1].isoformat()
        return commit_cycle(self.db,identifier,summary,list(plans.values()),risk_context=risk_context)

    def consider(self,plan,snapshot,lots,new_policy,capital,clock,fx_cache,traded,*,
                 calibration=None,last_trade=None,last_purchase=None,forecast_bundle=None,experience=None,filters=None,
                 quote_task=None):
        symbol = plan["symbol"]
        held = plan["current_units"]
        if not snapshot or not timedelta(0)<=clock-datetime.fromisoformat(snapshot["as_of"])<=timedelta(hours=24):
            if held:
                self._refresh(symbol,"NEEDS_FRESH_FUNDAMENTALS")
            return plan|{"action":"WAIT","reasons":["NEEDS_FRESH_FUNDAMENTALS"]},None,None,None
        ctl = snapshot["controls"]
        if str(snapshot.get("version", "")).startswith("research-") and snapshot["version"]!=RESEARCH_VERSION:
            if held:
                self._refresh(symbol,"MODEL_VERSION_REQUIRES_REFRESH")
            return plan|{"action":"WAIT","reasons":["MODEL_VERSION_REQUIRES_REFRESH"]},None,None,None
        if (snapshot["status"]!="COMPLETE" or ctl.get("balance")!="PASS"
                or ctl.get("conflicting_fields") or not snapshot.get("history_ref")):
            plan["thesis"]["fundamental_detail"] = (snapshot.get("valuation") or {}).get("reason")
            return plan|{"action":"WAIT","reasons":["FUNDAMENTAL_EVIDENCE_INCOMPLETE"]},None,None,None
        if anomalous_valuation(snapshot):
            return plan|{"action":"WAIT","reasons":["VALUATION_REQUIRES_RECONCILIATION"]},None,None,None
        try:
            mark = quote_task.result() if quote_task else (lots[0].get("mark") if lots else None) or self.mark(symbol)
        except (SourceError, ValueError, OSError) as exc:
            return plan|{"action":"WAIT","reasons":["MARKET_DATA_UNAVAILABLE",str(exc)]},None,None,None
        value = float(mark["unit_eur"])
        price = float(mark["quote"]["price"])
        current_weight = held*value*100/capital
        if mark["quote"]["currency"]!=snapshot["quote"]["currency"]:
            return plan|{"action":"WAIT","reasons":["QUOTE_CURRENCY_CHANGED"]},None,None,None
        needs_refresh,fx_changed = research_price_changes(snapshot,mark)
        prior_fx = (snapshot.get("fx") or {}).get("eur_per_unit")
        if needs_refresh:
            self._refresh(symbol,"PRICE_REQUIRES_RESEARCH_REFRESH")
        elif fx_changed:
            self._refresh(symbol,"FX_REQUIRES_RESEARCH_REFRESH")
        opinion = score(snapshot,price)
        if opinion is None:
            return plan|{"action":"WAIT","reasons":["PRICE_REQUIRES_RESEARCH_REFRESH" if needs_refresh else "SCORE_INPUTS_MISSING"]},None,None,None
        if filters is None:
            filters = self.ledger.filters()
        opinion = apply_calibration(opinion,snapshot,filters,calibration,clock=clock)
        from .experience import apply_experience
        opinion = apply_experience(opinion,snapshot,filters,experience,clock=clock)
        plan["forecast"]=economic_forecast(snapshot,filters,forecast_bundle,clock)
        decision = new_policy or evaluate(snapshot,filters,clock=lambda:clock,offline_replay=self.db.settings.offline_replay)
        region = lots[0]["region"] if held else decision["region"]
        style = lots[0]["style"] if held else decision["style"]
        close = verified_exit(snapshot,opinion,allow_valuation=not (needs_refresh or fx_changed)) if held else None
        plan |= dict(mark=mark,metrics=opinion,current_weight=current_weight,region=region,style=style,
                     strategy=decision["strategy"],issuer=issuer_key(snapshot),
                     daily_turnover_eur=snapshot["metrics"].get("daily_turnover_eur"),
                     current_cost_cents=sum(lot["cost_cents"] for lot in lots))
        plan["thesis"] = build_thesis(snapshot,decision,opinion,exit_reason=close,
                                      needs_refresh=needs_refresh or fx_changed,mark=mark)
        if fx_changed and not needs_refresh and not close:
            plan["thesis"]["reasons"] = ["FX_REQUIRES_RESEARCH_REFRESH"]
        quote_clock = max(clock, now())
        problem = order_quote_reason(mark,quote_clock)
        if problem:
            if problem=="SESSION_NOT_OPEN" and planning_quote_reason(mark,quote_clock) is None:
                plan["execution_blockers"] = [problem]
            else:
                return plan|{"action":"WAIT","reasons":[problem]},None,None,None
        if symbol in traded and not close:
            return plan|{"action":"HOLD","reasons":["RECENT_ORDER"]},None,None,None
        if close:
            return plan,None,None,close
        if needs_refresh:
            return plan|{"action":"WAIT","reasons":["PRICE_REQUIRES_RESEARCH_REFRESH"]},None,None,None
        if fx_changed:
            return plan|{"action":"WAIT","reasons":["FX_REQUIRES_RESEARCH_REFRESH"]},None,None,None
        cap = snapshot["metrics"].get("market_cap_eur")
        if decision["eligible"] and prior_fx and cap is not None:
            bounds = decision["cap_bounds"]
            updated_cap = cap*price/float(snapshot["quote"]["price"])*float(mark["fx"]["eur_per_unit"])/float(prior_fx)
            different = (bounds["min"] is not None and updated_cap<bounds["min"] or
                         bounds["max"] is not None and updated_cap>bounds["max"])
            if different:
                self._refresh(symbol,"MARKET_CAP_CHANGED")
                return plan|{"action":"WAIT","reasons":["MARKET_CAP_CHANGED"]},None,None,None
        if not region or not style:
            return plan|{"action":"WAIT","reasons":["CLASSIFICATION_UNAVAILABLE"]},None,None,None
        funded = False
        if held:
            with self.db.transaction() as conn:
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                deployed,recovery = recovery_order(conn,symbol,Decimal(mark["unit_eur"]),clock)
            plan["capital_recovery"] = deployed
            funded = deployed["state"] == "RECOVERED"
            if recovery and deployed["units"] == held and plan["thesis"]["status"] == "VALIDATED_QUANTITATIVE":
                plan.update(action="FREE_CALL",target_units=recovery["units_remaining"],
                            target_weight=current_weight*recovery["units_remaining"]/held,
                            capital_recovery=deployed|{"preview":recovery})
                plan["reasons"].append("RECOVER_DEPLOYED_CAPITAL")
                return plan,None,None,None
        limit = INDIVIDUAL_LIMIT if held else ENTRY_LIMIT
        opportunity = purchase_opportunity(snapshot,opinion,held=bool(held),eligible=decision["eligible"],funded=funded,
            last_trade=last_trade,unit_eur=value,
            last_purchase_unit_eur=(last_purchase["cost_cents"]/100/last_purchase["units"]) if last_purchase else None)
        plan["purchase_opportunity"] = opportunity
        if opportunity["allowed"]:
            plan["entry_price_ceiling"] = plan["thesis"]["price_discipline"]
            entry = entry_price_proof(plan["entry_price_ceiling"], mark)
            plan["entry_price"] = entry
            if not entry["allowed"]:
                opportunity.update(allowed=False,reasons=[entry["reason"]])
        from finding_alphas.research.document_signals import document_veto
        with self.db.transaction() as conn:
            veto = document_veto(conn, snapshot, clock)
            plan["liquidity_budget_cents"] = remaining_purchase_capacity(conn,snapshot,clock)
        if veto or (not held and earnings_block(snapshot, clock)):
            opportunity.update(allowed=False,reasons=["DOCUMENT_RISK_VETO" if veto else "EARNINGS_BLACKOUT"])
        forecast21=plan["forecast"].get("horizons",{}).get("21")
        if 21 in plan["forecast"].get("rejected_horizons",[]):
            opportunity.update(allowed=False,reasons=["FORECAST_OUT_OF_RANGE"])
        elif forecast21 and forecast21["mean_total_return"]-1.64*forecast21["parameter_standard_error"]<=.003:
            opportunity.update(allowed=False,reasons=["FORECAST_NET_EDGE_INSUFFICIENT"])
        if not opportunity["allowed"]:
            limit = min(limit,current_weight)
            plan["reasons"].extend(opportunity["reasons"])
        elif opportunity["max_additional_weight"] is not None:
            limit = min(limit,current_weight+opportunity["max_additional_weight"])
        if opportunity["allowed"]:
            plan["reasons"].extend(opportunity["reasons"])
        if funded:
            plan["reasons"].append("KEEP_RECOVERED_POSITION")
        if held and opinion["upside"]<PROFIT_REVIEW_UPSIDE:
            limit = min(limit,current_weight*.55)
            plan["reasons"].append("LOW_REMAINING_UPSIDE")
        try:
            observations = self.historical_eur(snapshot,fx_cache,as_of=clock)
        except (ValueError,OSError,SourceError):
            if held:
                self._refresh(symbol,"EUR_RISK_SERIES_UNAVAILABLE")
            return plan|{"action":"WAIT","reasons":["EUR_RISK_SERIES_UNAVAILABLE"]},None,None,None
        if len(observations)<MIN_DAILY_OBSERVATIONS+1 or max(observations)<clock.date()-MAX_RISK_HISTORY_GAP:
            return plan|{"action":"WAIT","reasons":["EUR_RISK_SERIES_INSUFFICIENT"]},None,None,None
        # Frequent analysis does not imply frequent exits. Protect recently acquired
        # valid theses from optimiser churn; hard concentration and invalidation win.
        minimum = 0
        if held and decision["eligible"] and opinion["upside"]>=.10:
            acquired = self.db.one("""SELECT min(e.at) AS at FROM paper_lot l JOIN paper_event e ON e.id=l.id
                                      WHERE l.symbol=%s""",(symbol,))["at"]
            if acquired and clock-acquired<timedelta(days=10):
                minimum = min(current_weight,limit)
        return plan,Candidate(symbol,region,style,current_weight,limit,opinion["score"],minimum=minimum),observations,None

    @staticmethod
    def aligned(assets,series,plans,held,regions,styles):
        chosen = []
        intervals = set()
        # Held assets have priority. If held histories cannot align, do not publish
        # an optimiser result that silently drops any existing exposure.
        for asset in sorted(assets,key=lambda row:row.symbol not in held):
            available = set(observed_intervals(series[asset.symbol]))
            overlap = intervals&available if chosen else available
            if len(overlap)<MIN_DAILY_OBSERVATIONS:
                plans[asset.symbol]["action"]="WAIT"
                plans[asset.symbol]["reasons"].append("CROSS_MARKET_ALIGNMENT_INSUFFICIENT")
                if held.get(asset.symbol):
                    return [], []
            else:
                chosen.append(asset)
                intervals = overlap
        return chosen, sorted(intervals)
