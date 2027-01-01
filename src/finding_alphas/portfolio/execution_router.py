"""Order boundary for research proposals and an optional paper-only transport."""
from dataclasses import dataclass
from datetime import datetime,timedelta


@dataclass(frozen=True)
class ExecutionProposal:
    key:str
    symbol:str
    units:int
    side:str
    model_id:str
    approved:bool
    quote_at:datetime
    unit_eur:float


def prepare_paper_order(proposal, *, clock,adapter=None,market_data_verified=False):
    if (not isinstance(proposal.units,int) or proposal.units<=0 or proposal.side not in {"BUY","SELL"}
            or proposal.unit_eur<=0):
        return dict(status="INVALID_PROPOSAL",submitted=False)
    if not proposal.approved:
        return dict(status="RESEARCH_MODEL_NOT_AUTHORIZED",submitted=False)
    if not market_data_verified or not isinstance(proposal.quote_at,datetime) or proposal.quote_at.tzinfo is None or not timedelta(seconds=-90)<=clock-proposal.quote_at<=timedelta(minutes=25):
        return dict(status="VERIFIED_CURRENT_MARKET_DATA_REQUIRED",submitted=False)
    if proposal.side=="BUY" and proposal.units*proposal.unit_eur<550:
        return dict(status="MINIMUM_TICKET",submitted=False)
    if adapter is None:
        return dict(status="EXISTING_LOCAL_PAPER_LEDGER_ROUTE",submitted=False,
            instruction="Revalidar exposición, efectivo y tesis mediante el commit transaccional del gestor")
    # This boundary supports preparing a broker's what-if/dry-run request. It
    # deliberately has no live submission path and never invokes placeOrder.
    if getattr(adapter,"mode",None)!="PAPER":
        return dict(status="EXTERNAL_REAL_TRADING_NOT_ENABLED",submitted=False)
    return dict(status="PAPER_BROKER_PREVIEW",submitted=False,
        preview=adapter.preview(dict(order_ref=proposal.key,symbol=proposal.symbol,
            units=proposal.units,side=proposal.side,model_id=proposal.model_id)))
