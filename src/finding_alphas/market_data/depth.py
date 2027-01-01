"""Venue-specific displayed depth. A public book is never the global order book."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
import json
import math
import re


def event_timestamp(value):
    # Python 3.10 accepts three/six fractional digits, while venue timestamps
    # vary from zero to nanoseconds. Normalize precision without moving time.
    value=re.sub(r"\.(\d+)(?=Z$|[+-])",lambda m:"."+m[1][:6].ljust(6,"0"),value)
    return datetime.fromisoformat(value.replace("Z","+00:00"))


DEPTH_SOURCES = [
    dict(id="NASDAQ_TOTALVIEW",region="US equities on Nasdaq",model="MBO",depth="FULL_DISPLAYED",status="ENTITLEMENT_AND_CONNECTOR_REQUIRED",url="https://www.nasdaq.com/products/data/equities/nasdaq-totalview"),
    dict(id="NYSE_OPENBOOK",region="NYSE / NYSE American",model="MBP",depth="FULL_DISPLAYED",status="ENTITLEMENT_AND_CONNECTOR_REQUIRED",url="https://www.nyse.com/data-products/catalog/openbook-ultra"),
    dict(id="CME_MBO",region="CME Globex derivatives",model="MBO",depth="FULL_DISPLAYED",status="ENTITLEMENT_AND_CONNECTOR_REQUIRED",url="https://www.cmegroup.com/articles/faqs/market-by-order-mbo.html"),
    dict(id="EUREX_EOBI",region="Eurex derivatives",model="MBO",depth="FULL_DISPLAYED",status="ENTITLEMENT_AND_CONNECTOR_REQUIRED",url="https://www.eurex.com/ex-en/technology/connection-fees"),
    dict(id="LSE_LEVEL2",region="London Stock Exchange",model="VENUE_SPECIFIC_DEPTH",depth="FULL_DISPLAYED",status="ENTITLEMENT_AND_CONNECTOR_REQUIRED",url="https://www.londonstockexchange.com/equities-trading/market-data"),
    dict(id="JPX_FLEX_MBO",region="Tokyo / Fukuoka / Sapporo equities",model="MBO",depth="FULL_DISPLAYED",status="ENTITLEMENT_AND_CONNECTOR_REQUIRED",url="https://www.jpx.co.jp/english/markets/paid-info-equities/realtime/index.html"),
    dict(id="HKEX_FULLTICK",region="Hong Kong equities",model="MBO",depth="FULL_DISPLAYED",status="ENTITLEMENT_AND_CONNECTOR_REQUIRED",url="https://www.hkex.com.hk/Services/Market-Data-Services/Infrastructure/Overview?sc_lang=en"),
    dict(id="COINBASE_ADVANCED",region="Coinbase crypto only",model="MBP",depth="VENUE_LEVEL2",status="BOUNDED_PUBLIC_CONNECTOR",url="https://docs.cdp.coinbase.com/coinbase-app/advanced-trade-apis/websocket/websocket-channels"),
]


def coverage():
    return dict(status="VENUE_SPECIFIC_COVERAGE",sources=DEPTH_SOURCES,universal_level4=False,
        limitations=["MBP agrega por precio; MBO conserva pedidos visibles individuales. No son cuatro niveles universales.",
            "No incluye liquidez oculta, dark pools ni todas las bolsas; cada mercado tiene permisos y protocolos propios.",
            "TradingView y GS-Quant no conceden acceso a libros globales por instalar sus paquetes."])


@dataclass
class PriceBook:
    symbol: str
    venue: str = "COINBASE_ADVANCED"
    max_levels: int = 100000
    bids: dict = field(default_factory=dict)
    asks: dict = field(default_factory=dict)
    sequence: int | None = None
    transport_sequence: int | None = None
    observed_at: datetime | None = None
    event_at: datetime | None = None
    valid: bool = False
    reason: str = "SNAPSHOT_REQUIRED"
    updates: int = 0

    def apply(self, message, *, observed_at=None):
        seq=message.get("sequence_num")
        if not isinstance(seq,int) or seq<0:
            self.valid=False;self.reason="INVALID_SEQUENCE";return
        events=message.get("events",[])
        relevant=[e for e in events if e.get("product_id")==self.symbol]
        snapshot=any(e.get("type")=="snapshot" for e in relevant)
        # The one-subscription transport also numbers its subscription response.
        # Count every frame, rather than inventing a gap when that frame arrives.
        if self.transport_sequence is not None and not snapshot and seq!=self.transport_sequence+1:
            self.valid=False;self.reason="SEQUENCE_GAP_RESNAPSHOT_REQUIRED";return
        self.transport_sequence=seq
        if message.get("channel")!="l2_data" or not relevant:return
        if not snapshot and (not self.valid or self.sequence is None):return
        if snapshot:self.bids={};self.asks={};self.event_at=None;self.valid=True
        try:
            for event in relevant:
                if event.get("type") not in {"snapshot","update"}:raise ValueError("event")
                for u in event.get("updates",[]):
                    side=u["side"]
                    if side not in {"bid","offer"}:raise ValueError("side")
                    p=Decimal(u["price_level"]);q=Decimal(u["new_quantity"])
                    if not p.is_finite() or not q.is_finite() or p<=0 or q<0:raise ValueError("price")
                    target=self.bids if side=="bid" else self.asks
                    if q:target[p]=q
                    else:target.pop(p,None)
                    self.updates+=1
                    if u.get("event_time"):
                        stamp=event_timestamp(u["event_time"])
                        if stamp.tzinfo is None:raise ValueError("event timezone")
                        if self.event_at is None or stamp>self.event_at:self.event_at=stamp
            if len(self.bids)+len(self.asks)>self.max_levels:raise ValueError("book capacity")
            if not self.bids or not self.asks or max(self.bids)>=min(self.asks):raise ValueError("crossed or empty")
            self.sequence=seq;self.observed_at=observed_at or datetime.now(timezone.utc)
            self.reason="SEQUENCED_VENUE_BOOK"
        except (KeyError,ValueError,ArithmeticError,TypeError):
            self.valid=False;self.reason="INVALID_OR_CROSSED_BOOK_RESNAPSHOT_REQUIRED"

    def report(self, *, clock=None, venue_clock=None, levels=50):
        clock=clock or datetime.now(timezone.utc)
        age=(clock-self.observed_at).total_seconds() if self.observed_at else None
        event_age=((venue_clock or clock)-self.event_at).total_seconds() if self.event_at else None
        fresh=self.valid and age is not None and 0<=age<=5 and event_age is not None and -2<=event_age<=30
        bids=sorted(self.bids.items(),reverse=True)[:min(500,max(1,levels))]
        asks=sorted(self.asks.items())[:min(500,max(1,levels))]
        features={}
        if fresh and bids and asks:
            bp,bq=map(float,bids[0]);ap,aq=map(float,asks[0]);mid=(bp+ap)/2
            buy=sum(float(q) for p,q in bids[:10]);sell=sum(float(q) for p,q in asks[:10])
            features=dict(mid=mid,spread_fraction=(ap-bp)/mid,imbalance10=(buy-sell)/max(1e-12,buy+sell),
                microprice=(ap*bq+bp*aq)/(bq+aq))
        state=self.reason if fresh else "CLOCK_OR_FEED_LATENCY_UNVERIFIED" if self.valid else "UNUSABLE_"+self.reason
        return dict(status=state,symbol=self.symbol,venue=self.venue,
            book_model="MBP",sequence=self.sequence,sequence_verified=self.valid,fresh=fresh,
            age_seconds=age,event_age_seconds=event_age,observed_at=self.observed_at.isoformat() if self.observed_at else None,
            event_clock="COINBASE_SERVER" if venue_clock else "LOCAL",
            local_clock_offset_seconds=(clock-venue_clock).total_seconds() if venue_clock else None,
            event_at=self.event_at.isoformat() if self.event_at else None,
            bids=[[str(p),str(q)] for p,q in bids],asks=[[str(p),str(q)] for p,q in asks],features=features,
            retained_levels=dict(bids=len(self.bids),asks=len(self.asks)),updates=self.updates,
            execution_eligible=False,scope="SINGLE_VENUE_DISPLAYED_CRYPTO_NOT_EQUITY_LIQUIDITY",
            hawkes_status="TRADE_OR_ORDER_EVENTS_REQUIRED_PRICE_LEVEL_DELTAS_ARE_NOT_INDIVIDUAL_ORDERS")


def coinbase_server_time():
    """External venue clocks are disabled under the Financial Hub only policy."""
    return None


def capture_coinbase(symbol="BTC-USD", *, seconds=3):
    """Order book capture waits for an equivalent Financial Hub MCP feed."""
    return dict(status="BLOCKED_FINANCIAL_HUB_SOURCE_POLICY", symbol=symbol,
                execution_eligible=False,
                reason="Coinbase is not an allowed source; use Financial Hub MCP when this feed is available.")
