from datetime import datetime, date, timedelta, timezone
from types import SimpleNamespace

import pytest

from test_rebuild_integration import hub_services as services
from finding_alphas.portfolio.hub_simulation import advance, empty_book, screen
from finding_alphas.research.hub_fx import collect_fx, reference_fx
from finding_alphas.research.hub_inputs import preview_prices
from finding_alphas.research.hub_neural import walk_forward
from finding_alphas.research.financial_hub_pipeline import causal_noise_filter
from finding_alphas.research.valuation import ModelInputs
from finding_alphas.adapters.financial_hub_mcp import FinancialHubMCP, ExpiredSession

STAMP=datetime(2026,1,1,tzinfo=timezone.utc)


def sample(i,change=0.,fx=1.):
    dates=[str(STAMP.date()+timedelta(days=n)) for n in range(i+1)]
    return dict(id=str(i),symbol="X",isin="XX",as_of=dates[-1],valuation=dict(upside=.2),
        hub_parameters=vars(ModelInputs()),company=dict(listing_id=24),fx=dict(eur_per_unit=str(fx)),
        metrics=dict(daily_turnover_eur=1e6),information_audit=dict(blocking=False),
        external_engines=dict(completed=["qlib","kronos","tsfm"]),
        filter_trace=dict(dates=dates,raw_points=[dict(date=d,value=change) for d in dates]),
        pre_delivery_audit=dict(agent_synthesis=dict(status="COMPLETED",horizon_sessions=63,cost=.005,
            net_ev=.06,conservative_ev=.01,raw_returns=[.01]*12),
            independent_models=dict(neural=dict(result=dict(estimate=.04)))))


def test_forward_book_does_not_trade_signal_close_and_reconciles_fx_cost_and_exit():
    book=advance(empty_book(1_000_000),[sample(0)],STAMP)
    assert book["pending"]["XX"]["budget"]==100_000 and book["cash"]==book["nav"]
    for _ in range(2):
        advance(book,[sample(0)],STAMP)
    assert not book["positions"] and not book["events"]
    advance(book,[sample(1)],STAMP+timedelta(days=2))
    assert book["nav"]==999750 and book["cash"]==900000
    advance(book,[sample(2,.1,.9)],STAMP+timedelta(days=3))
    assert book["positions"]["XX"]["value"]==round(99750*1.1*.9)
    for _ in range(2):
        advance(book,[sample(64)],STAMP+timedelta(days=65))
    assert book["cash"]==book["nav"]==900000+round(99750*.9975)
    assert not book["positions"] and not book["pending"]
    assert [r["action"] for r in book["events"]]==["ENTRY","EXIT"]


def test_capacity_tail_scaling_and_data_vetoes():
    s=sample(0)
    s["pre_delivery_audit"]["agent_synthesis"]["raw_returns"]=[-.195]*12
    b=advance(empty_book(1_000_000),[s],STAMP)
    assert b["pending"]["XX"]["budget"]==pytest.approx(50000,abs=1)
    assert screen(s|dict(fx=None)) and screen(s|dict(hub_parameters={"discount_rate":.03}))
    assert screen(s|dict(company=dict(trimmed_statements=["BS"])))
    assert screen(s|dict(external_engines=dict(completed=[])))
    many=[sample(0)|dict(isin=str(n),symbol=str(n)) for n in range(15)]
    book=advance(empty_book(100000),many,STAMP)
    assert len(book["pending"])==9 and sum(o["budget"] for o in book["pending"].values())==90000
    advance(book,[],STAMP+timedelta(days=9))
    assert not book["pending"] and book["cash"]==100000


def test_fx_is_dated_directional_and_requires_verified_captures(tmp_path):
    pair=dict(listingId=2,type="pair",symbol="EURUSD",base="EUR",quote="USD")
    def call(name,arguments):
        content=(dict(dataset="get_markets.fx",data=dict(data=dict(pairs=[pair]))) if name=="get_markets"
                 else dict(dataset="get_prices.bars",data=dict(listingId=2,resolution="1d",
                           bars=dict(t=["2026-01-02","2026-01-03"],c=[1.25,1.30]))))
        return dict(structuredContent=content)
    refs=collect_fx(SimpleNamespace(call_tool=call),tmp_path,"USD")
    stamp=datetime.now(timezone.utc)
    assert reference_fx(refs,"USD","2026-01-02",stamp)["eur_per_unit"]=="0.8"
    assert reference_fx(refs,"USD","2026-01-01",stamp) is None
    with pytest.raises(ValueError):
        reference_fx(refs,"JPY","2026-01-02",stamp)
    refs[0]["sha256"]="bad"
    with pytest.raises(ValueError):
        reference_fx(refs,"USD","2026-01-02",stamp)


def test_neural_walk_forward_never_sees_future_shocks():
    points=[dict(date=str(date(2020,1,1)+timedelta(days=i)),value=(-1)**i*.01+.0001) for i in range(900)]
    a=walk_forward(causal_noise_filter(points,window=31))
    points[315]["value"]=-.7
    b=walk_forward(causal_noise_filter(points,window=31))
    assert a["folds"][0]["predicted"]==b["folds"][0]["predicted"]
    assert a["folds"][0]["realized"]!=b["folds"][0]["realized"]
    assert b["weight"]==0 and b["observations"]==9


def test_preview_is_listing_specific_and_excludes_current_bar():
    content=dict(dataset="get_prices.bars",data=dict(listingId=4,adjustment="split_adjusted",resolution="1d",
        bars=dict(t=["2026-01-01","2026-01-02","2026-01-03","2026-01-04"],c=[10,20,15,100])))
    result=preview_prices(content,4,date(2026,1,4))
    assert result["change"]==.5 and result["drawdown"]==-.25
    with pytest.raises(ValueError):
        preview_prices(content,5,date(2026,1,4))


def test_pause_suspends_schedule_and_resumes_without_enabling_orders(services):
    client,svc=services
    svc.db.execute("INSERT INTO paper_account VALUES(1,10000,10000,0,true,false,NULL,true)")
    url="/api/portfolio/autonomy"
    assert client.post(url,json={"enabled":False}).status_code==200
    svc.scheduler.tick()
    assert not client.get(url).json()["active"] and not svc.db.one("SELECT 1 FROM job")
    assert client.post(url,json={"enabled":True}).status_code==200
    svc.scheduler.tick()
    assert client.get(url).json()["active"] and svc.db.one("SELECT 1 FROM job WHERE kind='universe'")
    assert not svc.db.one("SELECT enabled FROM paper_account")["enabled"]


def test_screener_resolves_primary_stock_and_filters_same_name(services,monkeypatch):
    client,svc=services
    def call(name,arguments):
        if name=="search":
            candidates=[dict(name="Apple Inc.",assetType="stock",listingId=42,isPrimary=True,mic="XNAS"),
                        dict(name="Other",assetType="stock",listingId=99,isPrimary=False)]
            rows=[dict(status="ambiguous",candidates=candidates)]
        else:
            assert arguments["q"]=="Apple Inc."
            rows=[dict(symbol="AAPL",listingId=42,marketCapEur=50,mic="XNAS"),dict(symbol="XX",listingId=33)]
        return dict(structuredContent=dict(dataset="search.resolve" if name=="search" else "screen.equities",data=dict(data=rows)))
    monkeypatch.setattr(svc.financial_hub_mcp,"call_tool",call)
    for query in ("AAPL","AAPL.XNAS","US0378331005"):
        data=client.get("/api/screener",params={"q":query}).json()
        assert data["count"]==1 and data["results"][0]["value"]==50
    assert client.get("/api/screener?minimum=4&maximum=1").status_code==422


def test_mcp_renegotiates_once_after_lost_session(monkeypatch):
    client=FinancialHubMCP()
    calls=[]
    def rpc(method,params=None):
        calls.append(method)
        if len(calls)==1:
            raise ExpiredSession("expired")
        return {"ok":True}
    monkeypatch.setattr(client,"_rpc",rpc)
    monkeypatch.setattr(client,"connect",lambda:None)
    assert client.call_tool("screen",{})=={"ok":True}
    assert len(calls)==2
    with pytest.raises(ValueError):
        client.call_tool("manage_portfolio",{})
