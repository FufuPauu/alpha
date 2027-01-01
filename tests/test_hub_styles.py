from copy import deepcopy

import pytest

from test_hub_adaptive import asset, review
from test_rebuild_integration import hub_services
from finding_alphas.adapters.financial_hub_mcp import FinancialHubMCPError
from finding_alphas.portfolio.hub_simulation import empty_book
from finding_alphas.portfolio.hub_styles import profile
from finding_alphas.portfolio.hub_adaptive import signal
from finding_alphas.research.hub_inputs import discover


def candidate():
    s = asset()
    s["thesis"].update(objective=160,historical_price=125,stress_price=145)
    s["metrics"]["roic"] = .16
    s["annual"] = [dict(period_end=f"{year}-12-31",values=dict(revenue=v))
                   for year,v in zip(range(2025,2021,-1),[150,130,120,100])]
    return s


def test_styles_overlap_without_duplicate_orders():
    s = candidate()
    styles = ["VALUE","GROWTH","LARGE_CAP"]
    assert profile(s)["styles"]==styles
    book = empty_book(100000)
    d = review(book,[s])[s["id"]]
    assert d["styles"]==styles and d["action"]=="BUY"
    assert d["slow_net"]==pytest.approx((1.45*.9975**2)**.2-1)
    assert len(book["pending"])==1 and book["pending"]["0"]["styles"]==styles


def test_consensus_does_not_create_fake_discount_or_double_count_growth():
    s = candidate()
    s["thesis"]["historical_price"]=75
    s["metrics"]["market_cap_eur"]=9e9
    assert profile(s)["styles"]==["GROWTH"]
    assert signal(s,dict(weight=0,estimate=0))["price_target"]==145
    s["annual"][0]["consensus"]=[dict(revenue=dict(value=130))]
    assert not profile(s)["styles"]
    book = empty_book(100000)
    d = review(book,[s])[s["id"]]
    assert not book["pending"] and d["entry_blocker"]
    s["annual"][0]["consensus"]=[]
    s["annual"][1]["period_end"]="2022-01-01"
    assert profile(s)["sales_cagr"] is None


def test_value_only_ceiling_and_large_cap_without_upside():
    s=candidate()
    s["metrics"].update(roic=.05,market_cap_eur=None)
    d=signal(s,dict(weight=0,estimate=0))
    assert d["styles"]==["VALUE"] and d["entry_ceiling"]==100
    s["metrics"]["market_cap_eur"]=10e9
    s["thesis"].update(combined=95,objective=100)
    assert profile(s)["styles"]==["LARGE_CAP"]
    assert signal(s,dict(weight=1,estimate=10))["entry_blocker"]
    s["metrics"]["free_cash_flow"]=-1
    assert not profile(s)["styles"]


services = hub_services


def test_separate_filters_resume_and_deduplicate(services,monkeypatch):
    client,svc=services
    calls=[]
    def screen(tool,args):
        field=args["filters"][0]["field"]
        calls.append(deepcopy(args))
        if field=="revenueGrowth" and len(calls)>3:
            raise FinancialHubMCPError("temporary")
        return {"structuredContent":{"data":{"data":[dict(listingId=123,symbol="XYZ",mic="XNAS")],
                                           "nextCursor":"page2-"+field}}}
    monkeypatch.setattr(svc.financial_hub_mcp,"call_tool",screen)
    result=discover(svc,1)
    assert result["symbols"]==["XYZ.XNAS"]
    assert result["leads"][0]["sources"]==["VALUE","GROWTH","LARGE_CAP"]
    assert discover(svc,1)["status"]=="ALREADY_SCANNED"
    assert discover(svc,2)["errors"]=={"GROWTH":"temporary"}
    assert len(calls)==6 and all(a["cursor"]=="page2-"+a["filters"][0]["field"] for a in calls[3:])
    assert svc.db.one("SELECT count(*) n FROM job WHERE kind='research'")["n"]==1
    assert client.get("/api/portfolio/autonomy").json()["scan"]["errors"]=={"GROWTH":"temporary"}
