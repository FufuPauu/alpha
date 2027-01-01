from copy import deepcopy
from datetime import timedelta
from math import prod

import numpy as np
import pytest

from test_hub_forward import sample, STAMP
from test_rebuild_integration import hub_services as services
from finding_alphas.portfolio.hub_simulation import empty_book
from finding_alphas.portfolio.hub_adaptive import rebalance, check_balance, risk_matrix, settle, signal
from finding_alphas.portfolio.hub_monitor import daily_view
from finding_alphas.research.hub_online import fit, learn, evidence, committee_forecast
from finding_alphas.research.financial_hub_pipeline import causal_noise_filter


def test_unpriced_reservation_expires_without_spending_cash():
    book = empty_book(10000)
    book["pending"]["X"] = dict(signal="2026-01-01",budget=900,symbol="X",id="signal")
    settle(book,{},"2026-01-08")
    assert book["pending"]
    settle(book,{},"2026-01-09")
    settle(book,{},"2026-01-10")
    assert not book["pending"] and book["nav"]==book["cash"]==10000
    assert [e["action"] for e in book["events"]]==["CANCEL"]


def asset(i=0, n=800, gross=.15, fx=1., vol=.001):
    s = sample(n-1,fx=fx)
    s["fx"]["date"] = s["as_of"]
    s["sparkline"]=[dict(date=s["as_of"],close=100.)]
    s.update(isin=str(i),symbol="X"+str(i),id=f"{i}-{n}",reporting_currency="EUR",
             company=dict(listing_id=i+1),security_identity=dict(common_equity_model_allowed=True),
             macro=dict(status="COMPLETE"),quote=dict(price=100),thesis=dict(combined=145,stress_price=105,rate=.095))
    s["valuation"]["assumptions"] = dict(years=7)
    s["metrics"].update(market_cap_eur=15_000_000_000,net_income=500_000_000,free_cash_flow=400_000_000)
    s["pre_delivery_audit"]["agent_synthesis"].update(gross=gross,disagreement=.001,penalty=.02)
    points=s["filter_trace"]["raw_points"]
    for row,r in zip(points,np.random.default_rng(i).normal(1.2*vol,vol,n)):
        row["value"]=float(r)
    s["filter_trace"]=causal_noise_filter(points,window=31)
    return s


def review(book,items,offset=0):
    nets={s["id"]:dict(estimate=.1,weight=0.,through=s["as_of"]) for s in items}
    return rebalance(book,items,nets,STAMP+timedelta(days=799+offset))


def test_incremental_matches_batch_and_only_scores_mature_frozen_forecasts():
    first = asset()
    model = fit(first)
    assert model["examples"]==675 and model["remaining"]==63 and not model["losses"]
    assert fit(first,model) is model
    near=fit(asset(n=862),model)
    assert near["remaining"]==1 and not near["losses"]
    later=asset(n=863,gross=-.2)
    later["filter_trace"]["raw_points"][-1]["value"]=-.35
    updated=fit(later,near)
    assert updated["coef"]==pytest.approx(fit(later)["coef"])
    loss,=updated["losses"]
    assert loss["observed"]==pytest.approx(prod(1+p["value"] for p in later["filter_trace"]["raw_points"][-63:])-1)
    assert loss["baseline"]==committee_forecast(first["pre_delivery_audit"]["agent_synthesis"])
    assert loss["predicted"]==model["estimate"] and updated["weight"]==0
    assert fit(first,updated) is updated
    assert fit(later|dict(isin="CHANGED"),updated)["losses"]==[]


def test_influence_requires_improvement_against_both_and_can_be_lost():
    win=dict(network=.01,committee=.05,zero=.02)
    assert evidence([win])[0]==0
    assert evidence([win]*5)[0]==pytest.approx(.5)
    assert evidence([win]*5+[win|dict(network=.15)])[0]==0
    assert evidence([win|dict(zero=0)]*10)[0]==0
    s=asset()
    assert signal(s,dict(estimate=-.1,weight=1))["forecast"]==-.1


def test_learning_survives_reload_and_detects_corrupt_state(services):
    client,svc=services
    s=asset()
    with svc.db.transaction() as conn:
        m=learn(conn,s)
    with svc.db.transaction() as conn:
        assert learn(conn,s)==m
        later=learn(conn,asset(n=801))
        assert later["updates"]==2 and later["examples"]==m["examples"]+1
        conn.execute('''UPDATE app_config SET value=jsonb_set(value,'{model,examples}','-10')
                        WHERE key='hub_learner:1' ''')
        assert learn(conn,s)==m
    assert client.get("/api/portfolio/autonomy").json()["learning"]["models"]==1


def test_no_count_cap_or_cash_floor_and_no_duplicate_reservations():
    book=empty_book(2_500_000)
    items=[asset(i) for i in range(12)]
    assert np.linalg.eigvalsh(risk_matrix([s|dict(risk_points=s["filter_trace"]["raw_points"][-504:]) for s in items])).min()>=0
    review(book,items)
    orders=deepcopy(book["pending"])
    assert len(orders)==12
    assert 2_499_950<sum(p["budget"] for p in orders.values())<=book["cash"]
    review(book,items)
    assert book["pending"]==orders and not book["positions"]
    check_balance(book)


def test_self_financed_close_only_fee_fx_no_time_exit_and_eventual_sale():
    b=empty_book(2_500_000)
    review(b,[asset()])
    assert b["pending"]["0"]["budget"]==b["initial"]//10
    review(b,[asset()])
    assert not b["positions"]
    s=asset(n=801)
    stale=deepcopy(s)
    stale["fx"]["date"]=asset()["as_of"]
    review(b,[stale],1)
    assert not b["positions"]
    review(b,[s],1)
    assert b["cash"]==2_250_000 and b["nav"]==2_250_000+round(250_000*.9975)
    old=b["positions"]["0"]["value"]
    long=asset(n=871,fx=.67)
    long["thesis"]["stress_price"]=95
    review(b,[long],71)
    assert b["positions"]["0"]["sessions"]==70 and not b["pending"]
    assert b["nav"]==b["cash"]+round(old*.67*prod(1+p["value"] for p in long["filter_trace"]["raw_points"][-70:]))
    long["thesis"]["combined"]=60
    review(b,[long],71)
    assert b["pending"]["0"]["action"]=="EXIT" and b["cash"]==2_250_000
    end=asset(n=872,fx=.67,gross=-.5)
    end["thesis"]["combined"]=60
    review(b,[end],72)
    assert not b["positions"] and not b["pending"]
    assert [r["action"] for r in b["events"]]==["ENTRY","EXIT"]
    assert b["cash"]==b["initial"]+b["events"][-1]["realized"]==b["nav"]
    check_balance(b)


def test_repeated_partial_allocations_include_unsettled_risk():
    items=[asset(i,vol=.035,gross=.04) for i in range(4)]
    b=empty_book(2_500_000)
    review(b,items)
    original=deepcopy(b["pending"])
    assert original and sum(p["budget"] for p in original.values())<b["cash"]
    review(b,items[::-1])
    assert b["pending"]==original
    s=asset(n=801)
    settle(b,{"0":s|dict(company=dict(listing_id=100))},s["as_of"])
    assert not b["positions"]
    b["cash"]=-1
    with pytest.raises(ValueError):
        check_balance(b)


def test_monitor_excludes_live_bar_and_rejects_bad_inputs():
    dates=asset()["filter_trace"]["dates"]
    data=dict(listingId=123,adjustment="split_adjusted",resolution="1d",bars=dict(t=dates,c=[10]*len(dates)))
    day=(STAMP+timedelta(days=799)).date()
    assert daily_view(data,123,day)["dates"][-1]==dates[-2]
    for extra in [dict(truncated=True),dict(listingId=234),dict(adjustment="none")]:
        with pytest.raises(ValueError):
            daily_view(data|extra,123,day)
    data["bars"]["c"][-2]=0
    with pytest.raises(ValueError):
        daily_view(data,123,day)


def test_backfilled_returns_cannot_score_as_prospective():
    first = fit(asset(),recorded=asset(n=810)["as_of"])
    recent = fit(asset(n=863),first)
    assert recent["remaining"]==63 and not recent["losses"]


def test_partial_monitor_validates_then_trains_without_buying_and_honours_pause(services,monkeypatch):
    from finding_alphas.portfolio import hub_monitor
    from finding_alphas.db import Jsonb
    from finding_alphas.jobs.worker import Worker
    client,svc=services
    svc.db.execute("INSERT INTO paper_account VALUES(1,2500000,2500000,0,true,true,NULL,true)")
    job=svc.queue.enqueue("research",dict(symbol="TEST"))
    svc.db.execute("UPDATE job SET state='DONE',result=%s WHERE id=%s",
        (Jsonb(dict(status="PRICE_ONLY",symbol="TEST",captures=[],as_of=STAMP.isoformat())),job["id"]))
    surf=asset()
    isin="US0378331005"
    dates=surf["filter_trace"]["dates"]
    monkeypatch.setattr(hub_monitor,"now",lambda:STAMP+timedelta(days=800))
    monkeypatch.setattr(hub_monitor,"decode",lambda *a,**kw:(
        dict(listing_id=1,instrument_id=2),dict(isin=isin),type("Quote",(),dict(currency="EUR")),
        [],[],surf["filter_trace"]))
    def read(tool,args):
        if tool=="search":
            item=dict(value=isin,canonicalKey=isin,kind="isin",status="resolved",assetType="stock",
                      isPrimary=True,listingId=1,instrumentId=2,currency="EUR")
            return dict(structuredContent=dict(dataset="search.resolve",data=dict(data=[item])))
        assert tool=="get_prices"
        bars=dict(t=dates,c=np.linspace(90,110,len(dates)).tolist())
        return dict(structuredContent=dict(dataset="get_prices.bars",data=dict(
            listingId=1,resolution="1d",adjustment="split_adjusted",bars=bars)))
    monkeypatch.setattr(svc.financial_hub_mcp,"call_tool",read)
    svc.scheduler.tick()
    assert Worker(svc).run_once(kinds=["hub_monitor"])
    assert svc.db.one("SELECT state,result FROM job WHERE kind='hub_monitor'")["result"]["status"]=="TRAINED_ONLY"
    d=client.get("/api/portfolio/autonomy").json()
    assert d["monitoring"][0]["symbol"]=="TEST" and d["learning"]["models"]==1
    assert not svc.db.one("SELECT 1 FROM app_config WHERE key='hub_forward_book'")
    svc.db.execute("INSERT INTO app_config(key,value) VALUES('hub_autonomy',%s)",(Jsonb(dict(active=False)),))
    assert hub_monitor.monitor(svc,job["id"],partial=True)==dict(status="PAUSED")


def test_self_funding_survives_partial_sale_and_top_up_and_rejects_phantom_credit():
    book=empty_book(2_500_000)
    review(book,[asset()])
    settle(book,{"0":asset(n=801)},asset(n=801)["as_of"])
    for n,side,amount in [(802,"TRIM",0),(803,"OVERWEIGHT",100_000)]:
        order=dict(symbol="X0",listing=1,signal=asset(n=n-1)["as_of"],id=str(n),action=side,budget=amount,significance=dict(passed=True,adjusted=.01,compounded=.15))
        order.update(anchor_day=order["signal"],max_close_ratio=1.5)
        if side=="TRIM":
            order.update(sell_fraction=.5)
        book["pending"]["0"]=order
        s=asset(n=n)
        settle(book,{"0":s},s["as_of"])
        check_balance(book)
    assert [e["action"] for e in book["events"]]==["ENTRY","TRIM","ADD"]
    assert book["cash"]==2_250_000+book["events"][1]["cents"]-100_000
    book["cash"]+=1
    book["nav"]+=1
    with pytest.raises(ValueError,match="movimientos"):
        check_balance(book)


def test_daily_roundoff_does_not_change_position_value_after_restart():
    from finding_alphas.portfolio.hub_adaptive import mark
    lot=dict(day=asset()["as_of"],value=101,sessions=0,fx=1.)
    later=asset(n=811)
    for row in later["filter_trace"]["raw_points"][-11:]:
        row["value"]=.003
    batch=deepcopy(lot)
    mark(batch,later)
    for i in range(10,0,-1):
        trace=later["filter_trace"]
        mark(lot,later|dict(filter_trace=dict(dates=trace["dates"][:-i],raw_points=trace["raw_points"][:-i])))
    mark(lot,later)
    assert lot["value"]==batch["value"]==round(101*1.003**11)

def test_short_term_rally_cannot_override_long_term_target():
    s=asset(gross=.60)
    s["thesis"]["combined"]=105
    b=empty_book(2_500_000)
    plan=review(b,[s])[s["id"]]
    assert not b["pending"] and plan["entry_blocker"]
    assert plan["model_net"]==pytest.approx((1.05*.9975**2)**(1/3)-1)

def test_invalid_or_future_closes_never_spend_the_reserved_budget():
    book=empty_book(2_500_000)
    first=asset()
    review(book,[first])
    frozen=deepcopy(book)
    later=asset(n=801)
    settle(book,{"0":later},first["as_of"])
    assert book==frozen
    for value in (float("nan"),-1,float("inf")):
        broken=deepcopy(later)
        broken["filter_trace"]["raw_points"][-1]["value"]=value
        settle(book,{"0":broken},later["as_of"])
        assert book==frozen
    for broken in (later|dict(isin="OTHER"),later|dict(fx=dict(date=later["as_of"],eur_per_unit="bad"))):
        settle(book,{"0":broken},later["as_of"])
        assert book==frozen
    settle(book,{"0":later},later["as_of"])
    assert book["positions"]["0"]["cost"]==250_000


def test_profitable_signal_cannot_fill_above_its_frozen_ceiling():
    book=empty_book(2_500_000)
    first=asset()
    review(book,[first])
    later=asset(n=801)
    later["filter_trace"]["raw_points"][-1]["value"]=.50
    settle(book,{"0":later},later["as_of"])
    assert not book["positions"] and not book["pending"]
    assert book["nav"]==book["cash"]==book["initial"]
    assert book["events"][-1]["action"]=="CANCEL"


def test_error_correction_scores_before_observing_each_outcome_and_can_activate():
    from finding_alphas.research.hub_neural import error_patterns
    folds=[dict(origin=f"{i:03}",through=f"{i+1:03}",raw=.09,predicted=.02,
                mean=.01,realized=.12) for i in range(25)]
    sample=dict(folds=folds,raw_estimate=.09,estimate=.02)
    original=error_patterns(sample)
    assert original["applied"] and original["estimate"]>.02
    assert original["folds"][0]["published"]==.02
    changed=error_patterns(sample|dict(folds=folds[:-1]+[folds[-1]|dict(realized=-.8)]))
    assert changed["folds"][-1]["published"]==original["folds"][-1]["published"]
    assert not changed["applied"] and changed["estimate"]==.02

def test_fx_risk_uses_both_ends_of_each_equity_session_and_rejects_gaps():
    from finding_alphas.portfolio.hub_adaptive import euro_risk_points
    stock=asset()|dict(reporting_currency="USD")
    points=stock["filter_trace"]["raw_points"]
    quotes={p["date"]:1.1 for p in points}
    quotes[points[-1]["date"]]=1.21
    def converted():
        return euro_risk_points(stock,{"USD":{"quotes":quotes}})
    assert converted()[-1]["value"]==pytest.approx((1+points[-1]["value"])/1.1-1)
    del quotes[points[-4]["date"]]
    days={p["date"] for p in converted()}
    assert points[-4]["date"] not in days and points[-3]["date"] not in days
    del quotes[points[-1]["date"]]
    assert not converted()
