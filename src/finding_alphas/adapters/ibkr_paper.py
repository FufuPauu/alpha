"""Interactive Brokers TWS/Gateway adapter restricted to a named paper session."""
from datetime import date, timedelta
from math import isfinite
from time import monotonic
import re

from finding_alphas.portfolio.broker_paper import D, decimal, utc_now


class IBKRPaper:
    def __init__(self, *, account, port, client_id, read_only=False):
        if not re.fullmatch(r"DU[0-9]+", account or "") or port not in {4002,7497} or not 1 <= client_id <= 999:
            raise ValueError("Indica una cuenta DU de paper y un puerto local 4002 o 7497.")
        from ib_async import IB
        self.ib = IB()
        self.ib.RequestTimeout = 15
        self.ib.RaiseRequestErrors = True
        self.account, self.port, self.client_id = account, port, client_id
        self.read_only = read_only
        self.contracts, self.rules, self.open, self.volume = {}, {}, {}, {}
        self.fx_rates = {}
        self.books = {}
        self.contract_day = None

    def connect(self):
        if not self.ib.isConnected():
            self.books.clear()
            self.ib.connect("127.0.0.1", self.port, clientId=self.client_id, timeout=12, account=self.account,readonly=self.read_only)
        if self.ib.managedAccounts() != [self.account]:
            self.ib.disconnect()
            raise RuntimeError("La sesión IBKR debe exponer únicamente la cuenta paper configurada.")
        self.ib.reqMarketDataType(1)

    def contract(self, conid):
        from ib_async import Contract
        day = utc_now().date()
        if self.contract_day != day:
            self.contracts.clear()
            self.rules.clear()
            self.contract_day = day
        if conid not in self.contracts:
            matches = self.ib.reqContractDetails(Contract(conId=conid, secType="STK", exchange="SMART"))
            if len(matches) != 1 or matches[0].contract.conId != conid:
                raise ValueError("Contrato de acción IBKR sin resolver.")
            found = matches[0]
            route = found.validExchanges.split(",")
            ids = found.marketRuleIds.split(",")
            if "SMART" in route and len(route) == len(ids) and ids[route.index("SMART")].isdigit():
                rules = self.ib.reqMarketRule(int(ids[route.index("SMART")])) or []
                self.rules[conid] = sorted((decimal(r.lowEdge), decimal(r.increment)) for r in rules)
            self.contracts[conid] = found
        return self.contracts[conid]

    def session_open(self, conid, clock):
        return any(window.start+timedelta(minutes=1) <= clock < window.end-timedelta(minutes=2)
                   for window in self.contract(conid).liquidSessions())

    def positions(self):
        rows = self.ib.reqPositions()
        if any(r.account != self.account for r in rows):
            raise RuntimeError("Posiciones de otra cuenta recibidas.")
        return {r.contract.conId: decimal(r.position) for r in rows if r.position}

    def order_state(self):
        live = self.ib.reqAllOpenOrders()
        self.open = {trade.order.orderRef or f"external:{trade.order.permId or trade.order.orderId}": trade
                     for trade in live}
        completed = self.ib.reqCompletedOrders(apiOnly=False)
        candidates = [*completed, *self.ib.trades()]
        terminal = {trade.order.orderRef: trade.orderStatus.status.upper() for trade in candidates
                    if trade.order.account == self.account and trade.order.orderRef and trade.isDone()}
        return {ref: trade.orderStatus.status for ref, trade in self.open.items()}, terminal

    def executions(self):
        from ib_async import ExecutionFilter
        fills = self.ib.reqExecutions(ExecutionFilter(acctCode=self.account))
        result = []
        for fill in fills:
            trade, fees = fill.execution, fill.commissionReport
            if trade.acctNumber != self.account or not trade.orderRef or trade.side not in {"BOT","SLD"}:
                continue
            commission = fees.commission if fees.execId == trade.execId and fees.currency and isfinite(fees.commission) else None
            try:
                fill_fx = self.fx(fill.contract.currency, trade.time)
                fee_fx = self.fx(fees.currency, trade.time) if commission is not None else None
            except (ValueError, OSError, TimeoutError):
                fill_fx = fee_fx = None
            result.append(dict(id=trade.execId, ref=trade.orderRef, conid=fill.contract.conId,
                at=trade.time.isoformat(), side="BUY" if trade.side == "BOT" else "SELL",
                quantity=str(trade.shares), price=str(trade.price), currency=fill.contract.currency,
                commission=str(commission) if commission is not None else None, commission_currency=fees.currency or None,
                fill_fx=str(fill_fx) if fill_fx is not None else None,
                commission_fx=str(fee_fx) if fee_fx is not None else None,
                fx_basis="LAST_COMPLETED_IBKR_FX_MIDPOINT_MINUTE" if fill.contract.currency != "EUR" else "EUR"))
        return result

    def fx(self, currency, at):
        from ib_async import Forex
        if currency == "EUR":
            return D(1)
        if not re.fullmatch(r"[A-Z]{3}",currency or ""):
            return None
        minute = at.replace(second=0,microsecond=0)
        key = currency,minute
        if key not in self.fx_rates:
            contract = Forex("EUR"+currency)
            bars = self.ib.reqHistoricalData(contract,endDateTime=minute,durationStr="180 S",barSizeSetting="1 min",
                whatToShow="MIDPOINT",useRTH=False,formatDate=2,timeout=8)
            known = [r for r in bars if r.date <= minute-timedelta(minutes=1) and r.date >= minute-timedelta(minutes=5) and r.close > 0]
            if known:
                self.fx_rates[key] = D(1)/decimal(known[-1].close)
                if len(self.fx_rates)>2048:
                    self.fx_rates.pop(next(iter(self.fx_rates)))
        return self.fx_rates.get(key)

    def close_mark(self, conid, close, session):
        contract = self.contract(conid).contract
        bars = self.ib.reqHistoricalData(contract,endDateTime=close+timedelta(minutes=1),durationStr="5 D",barSizeSetting="1 day",
            whatToShow="TRADES",useRTH=True,formatDate=1,timeout=12)
        marks = [bar.close for bar in bars if str(bar.date)==session and bar.close>0]
        fx = self.fx(contract.currency, close)
        return decimal(marks[0])*fx if len(marks)==1 and fx is not None else None

    def nav(self):
        rows = [r for r in self.ib.accountSummary(self.account) if r.tag == "NetLiquidation" and r.currency == "EUR"]
        return decimal(rows[0].value) if len(rows) == 1 else None

    def adv20(self, conid, session):
        key = conid, session
        if key not in self.volume:
            contract = self.contract(conid).contract
            bars = self.ib.reqHistoricalData(contract, endDateTime="", durationStr="2 M", barSizeSetting="1 day",
                whatToShow="TRADES", useRTH=True, formatDate=1, timeout=12)
            volumes = {r.date: decimal(r.volume) for r in bars if isinstance(r.date,date) and str(r.date) < session}
            last = [volumes[d] for d in sorted(volumes)[-20:]]
            if len(last) != 20 or min(last) < 0:
                raise ValueError("Volumen de veinte sesiones completas indisponible.")
            self.volume = {k:v for k,v in self.volume.items() if k[1] == session}
            self.volume[key] = sum(last,D(0))/20
        return self.volume[key]

    def book(self, conid):
        cached = self.books.get(conid)
        if cached and 0 <= (utc_now()-cached[0]).total_seconds() <= 5:
            return cached[1]
        details = self.contract(conid)
        ticker = self.ib.reqTickByTickData(details.contract, "BidAsk", numberOfTicks=0, ignoreSize=True)
        end = monotonic()+6
        try:
            while monotonic() < end:
                self.ib.waitOnUpdate(timeout=max(.01,end-monotonic()))
                for sample in reversed(ticker.tickByTicks):
                    if not hasattr(sample,"bidPrice") or not 0 <= (utc_now()-sample.time).total_seconds() <= 10:
                        continue
                    bid, ask = decimal(sample.bidPrice), decimal(sample.askPrice)
                    if 0 < bid <= ask and min(sample.bidSize,sample.askSize) > 0:
                        rules = self.rules.get(conid, [])
                        if rules:
                            tick = max(next((step for low, step in reversed(rules) if px >= low), D(0)) for px in (bid,ask))
                        else:
                            tick = decimal(details.minTick)
                        book = bid,ask,tick
                        self.books[conid] = sample.time, book
                        return book
        finally:
            self.ib.cancelTickByTickData(details.contract,"BidAsk")
        raise TimeoutError("IBKR no entregó un bid/ask reciente y negociable.")

    def submit(self, intent, price):
        from ib_async import LimitOrder
        contract = self.contract(intent["conid"]).contract
        if self.read_only or contract.currency != intent.get("currency"):
            raise ValueError("Moneda del intento distinta de la cotización IBKR.")
        order = LimitOrder(intent["side"], intent["quantity"], float(price), account=self.account,
                           orderRef=intent["ref"], tif="DAY", outsideRth=False)
        self.ib.placeOrder(contract, order)

    def replace(self, ref, price):
        trade = self.open[ref]
        if self.read_only or trade.order.clientId != self.client_id or trade.order.account != self.account or trade.order.orderType != "LMT":
            raise RuntimeError("Orden modificable fuera de la cuenta o cliente paper.")
        trade.order.lmtPrice = float(price)
        self.ib.placeOrder(trade.contract, trade.order)

    def cancel(self, ref):
        trade = self.open[ref]
        if self.read_only or trade.order.clientId != self.client_id or trade.order.account != self.account:
            raise RuntimeError("Orden cancelable fuera de la cuenta o cliente paper.")
        self.ib.cancelOrder(trade.order)
