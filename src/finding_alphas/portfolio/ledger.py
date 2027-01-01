from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from finding_alphas.db import Jsonb, now
from .accounting import TRADE_CASH_SQL
from .allocation import INDIVIDUAL_LIMIT, MAX_EQUITY_WEIGHT
from .policy import DEFAULT_FILTERS, REGION_LIMITS, STYLE_LIMITS, evaluate_live as evaluate

TAX_TIMEZONE = ZoneInfo("Europe/Madrid")
MIN_PURCHASE_CENTS = 55_000
MAX_ORDER_UNITS = 2_000_000_000


def whole_shares(notional_cents, unit_eur):
    return int((Decimal(notional_cents)/100/unit_eur).to_integral_value(rounding=ROUND_CEILING))

def cents(value):
    return int((value*100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def tax_scenario(profits_by_year):
    bands = [(600_000,".19"), (5_000_000,".21"), (20_000_000,".23"), (30_000_000,".27"), (None,".30")]
    total = 0
    for base in profits_by_year.values():
        last, year_tax = 0, Decimal(0)
        for upper, rate in bands:
            top = min(base, upper) if upper is not None else base
            year_tax += (top-last)*Decimal(rate)
            if top == base:
                break
            last = top
        total += int(year_tax.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return total


def taxable_profits(conn) -> dict[int, int]:
    """Return positive realized gains by tax year under the simulated tax policy."""
    result = defaultdict(int)
    for row in conn.execute("""SELECT a.at,a.kind,a.payload,p.amount_cents AS paid_cents FROM paper_event a
                               LEFT JOIN paper_event p ON p.id='PAY:'||a.id
                               WHERE a.kind IN ('SELL','DIVIDEND_ACCRUAL')"""):
        field = "gross_cents" if row["kind"]=="DIVIDEND_ACCRUAL" else "realized_pnl_cents"
        amount = row["paid_cents"] if row["kind"]=="DIVIDEND_ACCRUAL" and row["paid_cents"] is not None else row["payload"].get(field,0)
        result[row["at"].astimezone(TAX_TIMEZONE).year] += max(0,int(amount))
    return result


def sale_lots(conn, symbol: str) -> list[dict]:
    """Read the position in the same FIFO order used to settle a sale."""
    return conn.execute("""
        SELECT l.*,e.at AS opened_at
        FROM paper_lot l LEFT JOIN paper_event e ON e.id=l.id
        WHERE l.symbol=%s ORDER BY e.at ASC NULLS FIRST,CASE WHEN l.id LIKE 'legacy:%%'
            THEN substring(l.id from 8)::bigint END,l.id
    """,(symbol,)).fetchall()


def fifo_allocation(lots: list[dict], units: int) -> list[tuple[dict, int, int]]:
    """Allocate sold units and their rounded cost basis without mutating the ledger."""
    if not 0 < units <= sum(lot["units"] for lot in lots):
        raise ValueError("No hay unidades suficientes para la salida simulada.")
    allocations = []
    for lot in lots:
        used = min(units,lot["units"])
        portion = int((Decimal(lot["cost_cents"])*used/lot["units"]).quantize(Decimal(1),rounding=ROUND_HALF_UP))
        allocations.append((lot,used,portion))
        units -= used
        if not units:
            break
    return allocations


def issuer_key(snapshot):
    from finding_alphas.market_data.identity import listing_isin
    if snapshot.get("cik"):
        return f"CIK:{snapshot['cik']}"
    if isin := listing_isin(snapshot):
        return f"ISIN:{isin}"
    return f"SYMBOL:{snapshot['symbol']}"


def issuer_already_held(conn,snapshot,lots):
    from finding_alphas.research.selection import issuer_groups, listing_identities
    symbol = snapshot["symbol"]
    other = {lot["symbol"] for lot in lots if lot["symbol"]!=symbol}
    if not other:
        return False
    identities = listing_identities(conn,[symbol,*other])
    incoming = next(item for item in identities if item["symbol"]==symbol)
    identity = incoming | {key:value for key,value in snapshot.items() if value is not None and value!={}}
    group = issuer_groups([identity,*(item for item in identities if item["symbol"]!=symbol)])
    return any(group[peer]==group[symbol] for peer in other)


class PaperLedger:
    def __init__(self, db, providers):
        self.db = db
        self.providers = providers

    def state(self):
        from .actions import dividend_receivables
        with self.db.transaction() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            account = conn.execute("SELECT * FROM paper_account WHERE id=1").fetchone()
            if not account:
                return {"mode":"PAPER","account":None,"lots":[],"events":[]}
            lots = conn.execute("""
                SELECT l.*,m.document AS mark FROM paper_lot l LEFT JOIN paper_mark m USING(symbol) ORDER BY l.symbol,l.id
            """).fetchall()
            events = conn.execute(f"""SELECT *,{TRADE_CASH_SQL} AS cash_amount_cents
                FROM paper_event ORDER BY at DESC,id DESC LIMIT 50""").fetchall()
            account["available_cents"] = max(0,account["cash_cents"]-account["reserve_cents"])
            account["effective_authority"] = account["write_authority"] and self.db.settings.launch_authority
            account["dividend_receivables_cents"] = dividend_receivables(conn)
        return dict(mode="PAPER",account=account,lots=lots,events=events)

    def configure(self, enabled):
        if not self.db.settings.launch_authority:
            raise ValueError("Esta instancia está en modo de solo lectura del libro.")
        row = self.db.one("UPDATE paper_account SET enabled=%s WHERE id=1 AND write_authority RETURNING enabled", (enabled,))
        if not row:
            raise ValueError("La autoridad de ejecución aún no se ha transferido.")
        return row

    def filters(self):
        row = self.db.one("SELECT value FROM app_config WHERE key='paper_filters'")
        return row["value"] if row else DEFAULT_FILTERS

    def quote_eur(self,symbol,*,reconcile_actions=True,for_valuation=False):
        quote_source = getattr(self.providers,"valuation_quote",self.providers.quote) if for_valuation else self.providers.quote
        quote = quote_source(symbol)
        if reconcile_actions:
            self.sync_actions(symbol,quote.observed_at)
        fx, fx_at, source = self.providers.fx(quote.currency,quote.observed_at.date())
        from .quotes import planning_quote_reason
        fresh = planning_quote_reason({"quote":quote.document()},now()) is None
        fresh = fresh and 0<=(quote.observed_at.date()-fx_at).days<=5
        return quote,fx,{"eur_per_unit":str(fx),"date":str(fx_at),"source":source},fresh

    def sync_actions(self,symbol,through):
        from .actions import apply_actions
        from finding_alphas.adapters.http import SourceError
        if not self.db.settings.launch_authority:
            return {"status":"READ_ONLY"}
        provider = getattr(self.providers,"corporate_actions",None)
        if provider is None:
            return {"status":"PROVIDER_UNSUPPORTED"}
        checkpoint = self.db.one("SELECT value FROM app_config WHERE key=%s",("actions:"+symbol,))
        full = not checkpoint or (through-datetime.fromisoformat(checkpoint["value"]["through"])).days>20
        events = provider(symbol,full=full)
        inception = self.db.one("SELECT min(at) AS at FROM paper_event WHERE symbol=%s AND kind='BUY'",(symbol,))["at"]
        has_imported = self.db.one("""SELECT 1 FROM paper_lot l LEFT JOIN paper_event e ON e.id=l.id
                                      WHERE l.symbol=%s AND e.id IS NULL LIMIT 1""",(symbol,))
        if not has_imported:
            events = [event for event in events if inception and datetime.fromisoformat(event["effective_at"])>inception]
        # Retain unresolved events even after they fall outside the short provider window.
        if checkpoint:
            events = list({e["id"]:e for e in checkpoint["value"].get("pending",[])+events}.values())
        fx_records = {}
        for event in events:
            if event["kind"]=="DIVIDEND" and datetime.fromisoformat(event["effective_at"])<=through:
                day = datetime.fromisoformat(event["effective_at"]).date()
                fx,at,source = self.providers.fx(event["currency"],day)
                if not 0<=(day-at).days<=7:
                    raise SourceError("ecb","FX de dividendo caducado")
                fx_records[event["id"]] = fx,dict(eur_per_unit=str(fx),date=str(at),source=source)
        with self.db.transaction() as conn:
            result = apply_actions(conn,symbol,events,fx_records,through)
        if result["status"]=="PENDING_RECONCILIATION":
            raise SourceError("corporate_actions","Split pendiente de conciliación: valoración y operaciones bloqueadas")
        return result

    def mark(self,symbol):
        quote,fx,fx_record,fresh = self.quote_eur(symbol,for_valuation=True)
        doc = {"status":"OBSERVED" if fresh else "STALE","quote":quote.document(),
               "fx":fx_record,"unit_eur":str(quote.price*fx)}
        with self.db.transaction() as conn:
            self.store_mark(conn,symbol,quote.observed_at,doc)
        return {"symbol":symbol,"status":doc["status"]}

    @staticmethod
    def store_mark(conn,symbol,observed_at,document):
        conn.execute("""
            INSERT INTO paper_mark VALUES(%s,%s,%s) ON CONFLICT(symbol) DO UPDATE
            SET observed_at=excluded.observed_at,document=excluded.document
            WHERE CASE WHEN paper_mark.document#>>'{quote,session_end}'=excluded.document#>>'{quote,session_end}'
                AND 'completedDailyClose' IN (paper_mark.document#>>'{quote,price_basis}',excluded.document#>>'{quote,price_basis}')
                THEN excluded.document#>>'{quote,price_basis}'='completedDailyClose' AND
                     coalesce((paper_mark.document#>>'{quote,retrieved_at}')::timestamptz,'-infinity')<=
                     coalesce((excluded.document#>>'{quote,retrieved_at}')::timestamptz,'-infinity')
                ELSE paper_mark.observed_at<excluded.observed_at OR
                     (paper_mark.observed_at=excluded.observed_at AND
                      coalesce((paper_mark.document#>>'{quote,retrieved_at}')::timestamptz,'-infinity')<=
                      coalesce((excluded.document#>>'{quote,retrieved_at}')::timestamptz,'-infinity')) END
        """,(symbol,observed_at,Jsonb(document)))

    def sell(self,identifier,symbol,units):
        from .capital import trade_amount
        from .settlement import order_quote_reason
        key = "SELL:"+str(identifier)
        prior = self.db.one("SELECT symbol,payload FROM paper_event WHERE id=%s",(key,))
        if prior:
            return prior["payload"]
        account = self.db.one("SELECT write_authority FROM paper_account WHERE id=1")
        if not account or not account["write_authority"] or not self.db.settings.launch_authority:
            raise ValueError("El libro está en solo lectura.")
        quote,fx,fx_record,fresh = self.quote_eur(symbol)
        if not fresh:
            raise ValueError("La cotización o el tipo de cambio ha caducado.")
        mark = dict(quote=quote.document(),fx=fx_record)
        problem = order_quote_reason(mark,now())
        if problem:
            raise ValueError(problem)
        fill,gross,fees = trade_amount(quote.price*fx,units,is_buy=False)
        proceeds = gross-fees
        if proceeds<=0:
            raise ValueError("La liquidación es inferior a un céntimo.")
        with self.db.transaction() as conn:
            account = conn.execute("SELECT * FROM paper_account WHERE id=1 FOR UPDATE").fetchone()
            prior = conn.execute("SELECT payload FROM paper_event WHERE id=%s",(key,)).fetchone()
            if prior:
                return prior["payload"]
            if not account["write_authority"]:
                raise ValueError("El libro está en solo lectura.")
            return self.settle_sale(conn,key,symbol,units,proceeds,
                    dict(execution="MANUAL_PAPER_EXIT",quote=quote.document(),fx=fx_record,
                         fill_eur=str(fill),gross_cents=gross,fees_cents=fees,slippage_bps=10,
                         decision_market_cents=cents(quote.price*fx*units)))

    @staticmethod
    def settle_sale(conn,key,symbol,units,proceeds,details,*,stamp=None):
        allocations = fifo_allocation(sale_lots(conn,symbol),units)
        basis = sum(portion for _,_,portion in allocations)
        for lot,used,portion in allocations:
            if used==lot["units"]:
                conn.execute("DELETE FROM paper_lot WHERE id=%s",(lot["id"],))
            else:
                conn.execute("UPDATE paper_lot SET units=units-%s,cost_cents=cost_cents-%s WHERE id=%s",
                             (used,portion,lot["id"]))
        pnl = proceeds-basis
        stamp = stamp or now()
        profits = taxable_profits(conn)
        earlier_reserve = tax_scenario(profits)
        profits[stamp.astimezone(TAX_TIMEZONE).year] += max(0,pnl)
        reserve = tax_scenario(profits)
        payload = details | dict(quantity=units,realized_pnl_cents=pnl,cost_basis_cents=basis,proceeds_cents=proceeds,
                                 incremental_reserve_cents=reserve-earlier_reserve)
        conn.execute("INSERT INTO paper_event VALUES(%s,%s,'SELL',%s,%s,%s)",
                     (key,stamp,symbol,proceeds,Jsonb(payload)))
        from .journal import record_trade
        record_trade(conn,key)
        conn.execute("UPDATE paper_account SET cash_cents=cash_cents+%s,reserve_cents=%s WHERE id=1",
                     (proceeds,reserve))
        return payload

    def execute(self, snapshot):
        key = "PAPER:" + snapshot["id"]
        prior = self.db.one("SELECT status,reasons,evidence FROM paper_decision WHERE key=%s", (key,))
        if prior:
            return prior
        filters = self.filters()
        evidence = evaluate(snapshot,filters,offline_replay=self.db.settings.offline_replay)
        if not evidence["eligible"]:
            return self._record(snapshot,key,"BLOCKED",evidence["reasons"],evidence)
        account = self.db.one("SELECT enabled,write_authority,managed FROM paper_account WHERE id=1")
        if account and account["managed"]:
            return self._record(snapshot,key,"SKIPPED",[{"code":"PORTFOLIO_OPTIMIZER_QUEUE"}],evidence)
        if not account or not account["enabled"] or not account["write_authority"] or not self.db.settings.launch_authority:
            return self._record(snapshot,key,"SKIPPED",[{"code":"PAPER_PAUSED_OR_READ_ONLY","state":"SKIPPED"}],evidence)
        quote,fx,fx_record,fresh = self.quote_eur(snapshot["symbol"])
        fx_at,fx_source = date.fromisoformat(fx_record["date"]),fx_record["source"]
        evidence |= {"quote":quote.document(),"fx":{"eur_per_unit":str(fx),"date":str(fx_at),"source":fx_source}}
        with self.db.transaction() as conn:
            account = conn.execute("SELECT * FROM paper_account WHERE id=1 FOR UPDATE").fetchone()
            prior = conn.execute("SELECT status,reasons,evidence FROM paper_decision WHERE key=%s", (key,)).fetchone()
            if prior:
                return prior
            if not account or not account["enabled"] or not account["write_authority"] or account["managed"]:
                return self._write(conn,snapshot,key,"SKIPPED",[{"code":"PAPER_PAUSED_OR_READ_ONLY"}],evidence)
            from .event_risk import earnings_block
            from finding_alphas.research.document_signals import document_veto
            clock = now()
            if document_veto(conn,snapshot,clock) or earnings_block(snapshot,clock):
                reason = "EARNINGS_BLACKOUT" if earnings_block(snapshot,clock) else "DOCUMENT_RISK_VETO"
                return self._write(conn,snapshot,key,"BLOCKED",[{"code":reason}],evidence)
            if not timedelta(seconds=-90) <= now()-quote.observed_at <= timedelta(hours=72):
                return self._write(conn,snapshot,key,"BLOCKED",[{"code":"STALE_QUOTE"}],evidence)
            if not 0 <= (quote.observed_at.date()-fx_at).days <= 5:
                return self._write(conn,snapshot,key,"BLOCKED",[{"code":"STALE_FX"}],evidence)
            original_price = Decimal(snapshot["quote"]["price"])
            if quote.currency != snapshot["quote"]["currency"] or abs(quote.price/original_price-1)>Decimal(".03"):
                return self._write(conn,snapshot,key,"BLOCKED",[{"code":"PRICE_REQUIRES_RESEARCH_REFRESH"}],evidence)
            observed_cap = snapshot["metrics"].get("market_cap_eur")
            initial_fx = (snapshot.get("fx") or {}).get("eur_per_unit")
            if observed_cap is not None and initial_fx:
                current_cap = Decimal(str(observed_cap))*quote.price/original_price*fx/Decimal(initial_fx)
                bounds = evidence["cap_bounds"]
                if any(amount is not None and ((current_cap>amount) if is_upper else (current_cap<amount))
                       for amount,is_upper in ((bounds["min"],False),(bounds["max"],True))):
                    return self._write(conn,snapshot,key,"BLOCKED",[{"code":"MARKET_CAP_CHANGED"}],
                                       evidence | {"market_cap_eur":float(current_cap)})
            lots = conn.execute("SELECT * FROM paper_lot").fetchall()
            issuer = issuer_key(snapshot)
            if any(lot["issuer_key"]==issuer or lot["symbol"]==snapshot["symbol"] for lot in lots):
                return self._write(conn,snapshot,key,"SKIPPED",[{"code":"POSITION_EXISTS"}],evidence)
            if issuer_already_held(conn,snapshot,lots):
                return self._write(conn,snapshot,key,"SKIPPED",[{"code":"ISSUER_ALREADY_HELD"}],evidence)
            from .settlement import exposure_state, order_quote_reason
            from .allocation import sleeve_limit, ENTRY_LIMIT, SECTOR_LIMIT
            from .capital import trade_amount
            mark = dict(status="OBSERVED",unit_eur=str(quote.price*fx),quote=quote.document(),fx=fx_record)
            problem = order_quote_reason(mark,now())
            if problem:
                return self._write(conn,snapshot,key,"BLOCKED",[{"code":problem}],evidence)
            exposure = exposure_state(conn,account,now(),override_symbol=snapshot["symbol"],override_mark=mark)
            if exposure is None:
                return self._write(conn,snapshot,key,"BLOCKED",[{"code":"PORTFOLIO_MARKS_INCOMPLETE"}],evidence)
            capital = exposure["capital"]
            available = account["cash_cents"]-account["reserve_cents"]
            budget = min(int(capital*ENTRY_LIMIT), available-int(capital*(1-MAX_EQUITY_WEIGHT)),
                         int(capital*MAX_EQUITY_WEIGHT)-exposure["total"],
                         int(capital*sleeve_limit(REGION_LIMITS[evidence["region"]]))-exposure["regions"][evidence["region"]],
                         int(capital*sleeve_limit(STYLE_LIMITS[evidence["style"]]))-exposure["styles"][evidence["style"]])
            price_eur = quote.price*fx
            if price_eur<=0:
                return self._write(conn,snapshot,key,"BLOCKED",[{"code":"QUOTE_UNAVAILABLE"}],evidence)
            units = whole_shares(MIN_PURCHASE_CENTS,price_eur)
            fill,gross,fees = trade_amount(price_eur,units,is_buy=True)
            total = gross+fees
            from .policy import entry_price_ceiling, entry_price_proof
            proof = entry_price_proof(entry_price_ceiling(snapshot,evidence),mark,total_cents=total,units=units)
            evidence["entry_price"] = proof
            if not proof["allowed"]:
                return self._write(conn,snapshot,key,"BLOCKED",[{"code":proof["reason"]}],evidence)
            sector = (snapshot.get("sector") or "").casefold()
            if sector and exposure["sectors"].get(sector,0)+total>capital*SECTOR_LIMIT:
                return self._write(conn,snapshot,key,"BLOCKED",[{"code":"SECTOR_CONCENTRATION_LIMIT"}],evidence)
            from .liquidity import remaining_purchase_capacity
            if total>remaining_purchase_capacity(conn,snapshot,now()):
                return self._write(conn,snapshot,key,"BLOCKED",[{"code":"ORDER_VOLUME_PARTICIPATION_LIMIT"}],evidence)
            if units>MAX_ORDER_UNITS or total>budget:
                return self._write(conn,snapshot,key,"BLOCKED",[{"code":"PORTFOLIO_BUDGET"}],evidence)
            payload = dict(execution="PROVISIONAL_PAPER",strategy=evidence["strategy"],quantity=units,unit_eur=str(price_eur),
                           quote=evidence["quote"],fx=evidence["fx"],gross_cents=gross,fees_cents=fees,fill_eur=str(fill),slippage_bps=10,
                           decision_market_cents=cents(price_eur*units),
                           minimum_purchase_cents=MIN_PURCHASE_CENTS,
                           analysis_id=snapshot["id"],checks=evidence,region=evidence["region"],style=evidence["style"],
                           decision_context=dict(entry_price=proof,alternatives=dict(
                               available_options=["BUY","KEEP_CASH"], valuation=proof,cash_return_assumption=0)))
            conn.execute("INSERT INTO paper_event VALUES(%s,now(),'BUY',%s,%s,%s)",
                         (key,snapshot["symbol"],total,Jsonb(payload)))
            from .journal import record_trade
            record_trade(conn,key)
            conn.execute("INSERT INTO paper_lot VALUES(%s,%s,%s,%s,%s,%s,%s,%s,true)",
                         (key,snapshot["symbol"],issuer,units,total,evidence["region"],evidence["style"],snapshot["id"]))
            self.store_mark(conn,snapshot["symbol"],quote.observed_at,{
                "status":"OBSERVED","unit_eur":str(price_eur),"quote":evidence["quote"],"fx":evidence["fx"],
            })
            conn.execute("UPDATE paper_account SET cash_cents=cash_cents-%s WHERE id=1", (total,))
            return self._write(conn,snapshot,key,"BUY",[],evidence | {"order_id":key,"cash_used_cents":total,"units":units})

    def _record(self,snapshot,key,status,reasons,evidence):
        with self.db.transaction() as conn:
            return self._write(conn,snapshot,key,status,reasons,evidence)

    @staticmethod
    def _write(conn,snapshot,key,status,reasons,evidence):
        conn.execute("""
            INSERT INTO paper_decision(key,symbol,analysis_id,status,reasons,evidence)
            VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT (key) DO NOTHING
        """, (key,snapshot["symbol"],snapshot["id"],status,Jsonb(reasons),Jsonb(evidence)))
        return conn.execute("SELECT status,reasons,evidence FROM paper_decision WHERE key=%s",(key,)).fetchone()
