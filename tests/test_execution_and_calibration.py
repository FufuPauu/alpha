from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import numpy as np
import pytest

from finding_alphas.portfolio.adaptive_risk import black_litterman, exposure_control,volatility_sale_check
from finding_alphas.portfolio.broker_paper import PaperStore, adaptive_price, broker_cycle, shortfall
from finding_alphas.portfolio.frictions import FeeSchedule, bootstrap_tail, historical_fill
from finding_alphas.research.cross_section import fit_cross_section, predict_cross_section, sector_matrix
from finding_alphas.research.document_signals import Findings, validate_findings
from finding_alphas.research.macro_regime import SERIES, macro_regime
from finding_alphas.research.pit_panel import build_pit_panel, triple_barrier
from finding_alphas.research.validation import interval_folds, overfitting_probability


UTC = timezone.utc


def test_sector_peers_and_causal_split():
    clock = datetime(2025,1,1,tzinfo=UTC)
    rows = []
    for j in range(40):
        day = clock+timedelta(days=j)
        for symbol, sector, value in (("A","x",1),("B","x",2),("C","x",3),("D","y",999)):
            rows.append(dict(symbol=symbol, entry=str(day.date()), exit=str((day+timedelta(days=2)).date()),
                alpha=dict(sector=sector, available_at=day.isoformat(), values={"roic":value})))
    matrix, usable, _ = sector_matrix(rows,features=("roic",))
    assert matrix[:4,0] == pytest.approx([-1/3,0,1/3,0])
    assert usable[:4].tolist() == [True,True,True,False]
    for train, test in interval_folds(rows, embargo=2, forward=False):
        left = date.fromisoformat(rows[test[0]]["entry"])
        right = max(date.fromisoformat(rows[i]["exit"]) for i in test)
        for i in train:
            assert date.fromisoformat(rows[i]["exit"]) < left-timedelta(days=2) or date.fromisoformat(rows[i]["entry"]) > right+timedelta(days=2)
    for train,test in interval_folds(rows,embargo=2,forward=True):
        assert max(rows[i]["exit"] for i in train) < min(rows[i]["entry"] for i in test)


def test_platt_predictions_use_disjoint_outer_labels_and_shadow_gate():
    rng = np.random.default_rng(112)
    start = datetime(2020,1,1,tzinfo=UTC)
    rows = []
    for j in range(450):
        day = start+timedelta(days=j)
        for i in range(6):
            strength = rng.normal()
            gross = .04*strength+rng.normal(0,.04)
            rows.append(dict(symbol=f"A{i}", entry=str(day.date()), exit=str((day+timedelta(days=1)).date()),
                gross_return=gross,net_return=gross-.001,
                alpha=dict(sector="s",available_at=day.isoformat(),values={"roic":strength})))
    clock = start+timedelta(days=452)
    bundle = fit_cross_section(rows,as_of=clock,horizon=1,features=("roic",),inputs_verified=False)
    assert bundle["status"] == "SHADOW"
    assert bundle["calibration_last_exit"] < bundle["outer_test_first"]
    assert bundle["brier"] < bundle["brier_baseline"] and bundle["rank_ic"] > 0
    assert bundle["reliability"] and any(r["brier"] is not None for r in bundle["purged_kfold"])
    observed = predict_cross_section(rows[-6:],bundle,clock=clock)
    assert len(observed)==6 and all(0 < r["probability"] < 1 for r in observed.values())
    assert predict_cross_section(rows[-6:],bundle,clock=clock+timedelta(days=8)) == {}
    assert overfitting_probability(np.c_[np.arange(40)+100,np.arange(40)]) ["probability"] == 0.


def test_pit_release_and_terminal_price_keep_delisted_members():
    start = datetime(2025,1,1,21,tzinfo=UTC)
    days = [(start+timedelta(days=i)).date().isoformat() for i in range(32)]
    close = {d:(start+timedelta(days=i)).isoformat() for i,d in enumerate(days)}
    stock={d:dict(open=100.,low=99.,high=101.,close=100.) for d in days[:-1]}
    stock[days[-2]] = dict(open=0.,low=0.,high=0.,close=0.,terminal=True)
    feature=dict(symbol="A",feature="roic",kind="FUNDAMENTAL",value=.1,source="filing",
                 period_end="2024-12-31",published_on=days[1],available_at=close[days[2]])
    packet=dict(sessions=days,session_closes=close,bars={"A":stock},feature_releases=[feature],
        membership=[dict(symbol="A", sector="x",start=days[0],end=days[-2],available_at=close[days[0]],exit_kind="BANKRUPTCY")])
    rows,audit=build_pit_panel(packet,as_of=start+timedelta(days=32),horizon=5)
    assert "roic" not in rows[1]["alpha"]["values"] and rows[2]["alpha"]["values"]["roic"] == .1
    assert rows[-2]["gross_return"] == -1 and rows[-2]["triple_barrier"]["outcome"] == "DELISTING"
    assert audit["terminal_events"] == 1 and not audit["inputs_verified"]
    feature["available_at"] = close[days[1]]
    with pytest.raises(ValueError,match="PIT"):
        build_pit_panel(packet,as_of=start+timedelta(days=32),horizon=5)
    bars=[dict(d,date=day) for day,d in stock.items()]
    bars[21].update(high=110,low=90)
    assert triple_barrier(bars,20,horizon=5)["outcome"] == "AMBIGUOUS_STOP_FIRST"


def test_risk_controls_and_friction_tail():
    x=np.random.default_rng(4).normal(0,.025,(150,3))
    current=np.array([.3,.3,.3])
    cash, control = exposure_control(x,current,current,drawdown=-.04)
    assert cash.sum()<=.45+1e-10 and control["breaker_active"]
    again, _ = exposure_control(x,cash,cash,drawdown=-.04,latch=control["equity_cap"])
    assert again.sum() == pytest.approx(cash.sum())
    covariance = np.cov(x,rowvar=False)*21
    mu, sigma, prior = black_litterman(covariance,[1,2,3],[.1,.01,.01],[.005,.2,.2])
    assert np.linalg.eigvalsh(sigma).min()>0 and mu[0] > prior[0]
    tariff = FeeSchedule("account fee schedule",.001,.50,.01,fx_fraction=.00003)
    assert historical_fill(100,101,1,adv20=10_000,spread=.001,daily_volatility=.01,tariff=tariff,fx_conversion=True) is None
    fill = historical_fill(100,100,1,adv20=10_000,spread=.001,daily_volatility=.01,tariff=tariff,fx_conversion=True)
    assert fill["fill_eur"] > 100 and fill["commission_cents"] == 50
    tail = bootstrap_tail(x[:,0], draws=1000)
    assert tail["cvar99_loss"] >= tail["var99_loss"] > 0


def test_volatility_trim_needs_persistent_and_material_improvement():
    steady=np.tile([.02,-.02],50).reshape(-1,1)
    weights=[.5]
    assert volatility_sale_check(steady,weights,0,.10)["allowed"]
    assert volatility_sale_check(steady,weights,0,.10,cooling_down=True)["reason"]=="VOLATILITY_TRIM_COOLDOWN"
    assert volatility_sale_check(steady,weights,0,.001)["reason"]=="VOLATILITY_REDUCTION_IMMATERIAL"
    single_jump=np.tile([.01,-.01],50).reshape(-1,1)
    single_jump[-1]=.08
    assert volatility_sale_check(single_jump,weights,0,.10)["reason"]=="VOLATILITY_EXCESS_UNCONFIRMED"


def test_document_evidence_and_macro_filter():
    findings=Findings.model_validate({"findings":[
        {"signal":"DILUTION","assessment":"RISK","chunk_id":"1","quote":"We will issue fifty million new shares"},
        {"signal":"ACCOUNTING_ANOMALY","assessment":"RISK","chunk_id":"1","quote":"This wording was not found in the document"}]})
    records=validate_findings(findings,[dict(chunk_id="1",text="We will issue fifty million new shares in January.",
        url="https://www.sec.gov/example",available_at="2025-01-02T00:00:00+00:00",source_sha256="hash",scope="MD_AND_A")])
    assert [r["signal"] for r in records] == ["DILUTION"]
    assert macro_regime({},as_of=datetime(2026,1,2,tzinfo=UTC))["status"] == "INSUFFICIENT_MACRO_COVERAGE"
    start=date(2024,1,1)
    data={key:{start+timedelta(days=i):float(100+j+3*np.sin(i/(25+j))+i*(.03+j*.015)) for i in range(420)}
          for j,key in enumerate(SERIES)}
    result=macro_regime(data,as_of=datetime.combine(start+timedelta(days=420),datetime.min.time(),UTC))
    assert result["status"] == "FILTERED" and sum(result["probabilities"].values()) == pytest.approx(1)


class BrokerDouble:
    def __init__(self):
        self.orders = {}
        self.terminal = {}
        self.fills = []
        self.holdings = {}

    def positions(self): return self.holdings
    def executions(self): return self.fills
    def order_state(self): return self.orders, self.terminal
    def adv20(self, *args): return 2000
    def session_open(self, *args): return True
    def book(self, conid): return "99.97", "100.03", ".01"
    def submit(self, intent, price): self.orders[intent["ref"]]=price
    def replace(self, ref, price): self.orders[ref]=price
    def cancel(self, ref): self.orders.pop(ref); self.terminal[ref]="CANCELLED"


def test_paper_broker_limit_reprice_reconcile_and_persist(tmp_path):
    date_time = datetime(2026,1,2,15,tzinfo=UTC)
    session=str(date_time.date())
    proposal=dict(ref="p1",conid=7,target_units=10,decision_price="100",decision_fx="1",currency="EUR",
        decided_at=date_time.isoformat(),expires_at=(date_time+timedelta(minutes=5)).isoformat())
    broker, store = BrokerDouble(),PaperStore(tmp_path/"ib.sqlite")
    store.save_setting("baseline",{ "nav_eur":"10000"})
    assert broker_cycle(broker,store,[proposal],session=session,clock=date_time,allow_orders=True)["status"] == "PAPER_LIMIT_SUBMITTED"
    assert broker.orders == {"p1":Decimal("100.00")}
    broker_cycle(broker,store,[proposal],session=session,clock=date_time+timedelta(seconds=61),allow_orders=True)
    assert broker.orders["p1"] == Decimal("100.01")
    broker.orders={};broker.terminal={"p1":"FILLED"}
    assert broker_cycle(broker,store,[],session=session,clock=date_time,allow_orders=True)["reason"] == "FILL_REPORT_PENDING"
    broker.fills=[dict(id="e1",ref="p1",conid=7,side="BUY",at=date_time.isoformat(),quantity="10",price="100.01",
        commission=".50",fill_fx="1",commission_fx="1")]
    broker.holdings={7:Decimal(10)}
    assert broker_cycle(broker,store,[proposal],session=session,clock=date_time,allow_orders=True)["status"] == "RECONCILED"
    assert not broker.orders and store.positions() == broker.holdings
    assert store.theoretical_book(session) == (Decimal(9000),{7:10})
    report=store.write_audit(session,date_time,"9999.4",theoretical_nav="10000")
    assert Decimal(report["shortfall_eur"]) == Decimal(".60")
    broker.holdings[7]=Decimal(11)
    assert broker_cycle(broker,store,[],session=session,clock=date_time,allow_orders=True)["status"] == "RECONCILIATION_BLOCKED"
    assert adaptive_price("BUY", "99", "101", ".01", "100") is None
    assert shortfall("SELL","10","100","99.9",None,None,None,None)["price_shortfall_local"] == "1.0"


def test_broker_breaker_cancels_pending_buys(tmp_path):
    clock = datetime(2026,1,2,15,tzinfo=UTC)
    day = str(clock.date())
    proposal = dict(ref="buy",conid=7,target_units=10,decision_price="100",currency="EUR",
        decided_at=clock.isoformat(),expires_at=(clock+timedelta(minutes=3)).isoformat())
    broker, store = BrokerDouble(),PaperStore(tmp_path/"breaker.sqlite")
    broker_cycle(broker,store,[proposal],session=day,clock=clock,allow_orders=True)
    broker_cycle(broker,store,[proposal],session=day,clock=clock+timedelta(seconds=1),allow_orders=False,manage_orders=False)
    assert "buy" in broker.orders
    broker_cycle(broker,store,[proposal],session=day,clock=clock+timedelta(seconds=2),allow_orders=True,halt_buys=True)
    assert not broker.orders and broker.terminal == {"buy":"CANCELLED"}
