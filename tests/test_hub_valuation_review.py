from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from dataclasses import replace

import pytest

from finding_alphas.config import Settings
from finding_alphas.db import Database
from finding_alphas.research.hub_macro import context, collect_macro, decode_one, requests_for
from finding_alphas.research.hub_thesis import price_model, thesis
from finding_alphas.research.hub_neural import calibrated
from finding_alphas.research.service import RESEARCH_VERSION
from finding_alphas.research.valuation import ModelInputs
from finding_alphas.research.financial_hub_pipeline import causal_noise_filter
from finding_alphas.portfolio.hub_simulation import advance, empty_book, screen
from test_hub_forward import sample, STAMP
from test_rebuild_models import years


def test_fiscal_consensus_requires_comparable_dated_consecutive_points():
    from finding_alphas.research.hub_outlook import consensus
    latest = dict(fiscal_label="2025", values={"revenue":100, "ebit":20})
    row = dict(code="revenue", unit="money", fiscalLabel=["2025","2026","2027","2028"],
               actual=[100,None,None,None], estAvg=[None,110,120,125], estCount=[None,5,5,5],
               estimateDate=[None,"2026-03-01","2026-04-02","2026-03-05"], isReported=[True,False,False,False])
    ebit = row | dict(code="ebit",actual=[20,None,None,None],estAvg=[None,25,26,27])
    block = dict(period="FY",currency="USD",instrumentId=42,fields=[row,ebit])
    def read(b):
        return consensus(b,42,"USD",latest,date(2026,4,1),financial=False)
    assert [r["fiscal_year"] for r in read(block)] == [2026]
    for changed in ({"currency":"EUR"},{"instrumentId":43},{"period":"FQ"},
                    {"fields":[row,ebit | {"actual":[20000,None,None,None]}]},
                    {"fields":[row,ebit | {"estCount":[None,2,5,5]}]},
                    {"fields":[row,ebit | {"estimateDate":[None,"2024-01-01",None,None]}]},
                    {"fields":[row,ebit | {"estAvg":[]}]}):
        assert read(block | changed) == []


@pytest.mark.parametrize("factor",[.8,1.4])
def test_fcff_tracks_upward_and_downward_consensus_and_finances_terminal(monkeypatch,factor):
    from finding_alphas.research import valuation
    monkeypatch.setattr(valuation,"DCF_SHOCK_SD",(0,0,0,0))
    annual = years()
    annual[0]["consensus"] = [dict(fiscal_year=2027,revenue=dict(value=1000*factor),
                                    ebit=dict(value=220*factor),capital_expenditures=dict(value=180*factor))]
    result = valuation.value_equity(annual,40,40,ModelInputs())
    first,last = result["projections"][0],result["projections"][-1]
    assert first["revenue"] == pytest.approx(1000*factor)
    assert first["operating_margin"] == pytest.approx(.22)
    assert last["reinvestment_ratio"] == pytest.approx(.025*.22*.8/result["assumptions"]["terminal_roic"])
    assert result["uncertainty"]["p50"] == pytest.approx(result["price"])
    assert result["sensitivity"][4]["price"] == pytest.approx(result["price"])


def test_forward_bank_income_uses_projected_opening_book_and_expires():
    from finding_alphas.research.valuation import value_equity
    annual = years()
    annual[0]["values"]["dividends"] = 50
    annual[0]["consensus"] = [dict(net_income=dict(value=x)) for x in (180,210)]
    v = value_equity(annual,40,40,ModelInputs(),financial=True)
    for row,income in zip(v["projections"],(180,210)):
        assert row["roe"]*row["book"] == pytest.approx(income)
    assert v["projections"][-1]["residual_income"] == pytest.approx(0,abs=1e-10)
    assert v["scenarios"]["BASE"]["price"] == pytest.approx(v["price"])


def curve(day):
    def row(d,rate):
        return dict(date=d,requestedDate=d,points=[dict(tenorMonths=24,yieldPct=4),dict(tenorMonths=120,yieldPct=rate)])
    return dict(code="US_TREASURY_PAR",type="par",currency="USD",compounding="semiannual",
                snapshots=[row(str(day),5),row(str(day-timedelta(days=30)),4.80)])


def test_date_currency_compounding_gaps_and_integrity(tmp_path):
    day = datetime.now(timezone.utc).date()
    def call(name,args):
        if args["kind"]!="curve":
            return {}
        return dict(structuredContent=dict(dataset="get_rates_macro.curve",data=dict(data=curve(day))))
    refs = collect_macro(SimpleNamespace(call_tool=call),tmp_path,"USD",day)
    lineage = dict(cut=str(day),captured_at=datetime.now(timezone.utc).isoformat(),captures=refs)
    macro = context(lineage,"USD")
    assert macro["status"]=="PARTIAL" and len(macro["missing"])==3
    assert macro["curve"]["annual_rate"]==pytest.approx(1.025**2-1)
    assert macro["curve"]["move_bp"]==pytest.approx(20)
    assert macro["curve"]["slope_bp"]==pytest.approx(100)
    with pytest.raises(ValueError):
        context(lineage,"EUR")
    with pytest.raises(ValueError):
        context(lineage | {"captures":refs+refs},"USD")
    refs[0]["sha256"]="tampered"
    with pytest.raises(ValueError):
        context(lineage,"USD")


def test_no_future_vintage_in_inflation_or_revision():
    day = date(2026,12,23)
    args = next(a for a in requests_for("USD",day) if a.get("seriesId")==8)
    def row(d,x,vintage):
        return dict(date=d,value=x,vintageDate=vintage,inForce=True,vintageBasis="published_vintage")
    data = dict(mode="asOf",cut={"asOf":str(day)},series=dict(seriesId="8",region="US",units="index",unitMultiplier=0),
                observations=[row("2025-11-01",100,"2025-12-10"),row("2026-11-01",103,"2026-12-02"),
                              row("2026-11-01",115,"2026-12-24")])
    p = dict(arguments=args,tool="get_rates_macro",raw_result=dict(structuredContent=dict(
        dataset="get_rates_macro.macro_observations",data=dict(data=data))))
    assert decode_one(p,"USD",day)[1]["value"]==pytest.approx(.03)
    data["observations"].pop(1)
    with pytest.raises(ValueError):
        decode_one(p,"USD",day)


@pytest.mark.parametrize("bank",[True,False])
@pytest.mark.parametrize("mode",["AUTO","SCENARIO"])
def test_joint_value_is_reproducible_with_separate_rates_and_stress(bank,mode):
    annual = years()
    for y in annual:
        y["values"].update(shares_outstanding=40,dividends=45,ebitda=300)
    macro = dict(currency="USD",cut="2026-12-24",indicators=[],curve=dict(annual_rate=.04,date="2026-12-23",
                 code="US_TREASURY_PAR",slope_bp=0,move_bp=None))
    args = ModelInputs(discount_mode=mode),macro,annual,40,bank,"BANKS" if bank else "GENERAL"
    value = price_model(*args)
    result = thesis(value,*args)
    assert value["status"]=="COMPLETE" and result["relief_price"]>result["objective"]>result["stress_price"]
    assert sum(result["weights"].values())==pytest.approx(1)
    assert result["subjective"]==pytest.approx(sum(w*value["scenarios"][k]["price"] for k,w in result["weights"].items()))
    assert result["combined"]==pytest.approx(.7*value["price"]+.3*result["subjective"])
    if mode=="AUTO":
        assert result["anchor_price"]==pytest.approx(result["objective"])
        assert result["rate"]!=.095
    else:
        assert result["rate"]==.095
    macro.update(curve=None)
    fallback = price_model(*args)
    assert fallback["assumptions"]["discount_mode"]=="SCENARIO"
    assert thesis(fallback,*args)["anchor_price"] is None


def test_high_observed_returns_are_capped_not_removed():
    annual = years()
    for y in annual:
        y["values"].update(shares_outstanding=40,equity=60)
    v = price_model(ModelInputs(),dict(curve=None),annual,40,False,"GENERAL")
    assert v["assumptions"]["terminal_roic"]==pytest.approx(.60)
    assert v["assumptions"]["terminal_roic_basis"]=="CAPPED_MEDIAN_60"


def test_prequential_shrinkage_cannot_fit_current_outcome():
    points=[dict(date=str(date(2020,1,1)+timedelta(days=i)),value=(-1)**i*.01+.0003) for i in range(900)]
    a=calibrated(causal_noise_filter(points,window=31))
    points[378]["value"]=-.6
    b=calibrated(causal_noise_filter(points,window=31))
    assert a["folds"][1]["realized"]!=b["folds"][1]["realized"]
    for key in ("predicted","raw","scale"):
        assert a["folds"][1][key]==b["folds"][1][key]
    assert a["weight"]==0 and a["folds"][0]["scale"]==0 and 0<=a["scale"]<=1


def test_pending_simulation_rechecks_joint_value_on_next_close():
    def report(i,upside):
        return sample(i) | dict(version=RESEARCH_VERSION,quote={"price":"100"},macro=dict(curve={"rate":.04}),
            hub_parameters=vars(ModelInputs(discount_mode="AUTO")),
            thesis=dict(combined_upside=upside,anchor_price=120,stress_price=110))
    s = report(0,.1)
    assert not screen(s)
    assert screen(s|dict(macro={"curve":None}))
    assert screen(s|dict(thesis=s["thesis"]|dict(stress_price=99)))
    assert screen(s|dict(company=s["company"]|dict(book_equity_proxy=True)))
    book = advance(empty_book(100000),[s],STAMP)
    assert book["pending"]
    advance(book,[report(1,-.01)],STAMP+timedelta(days=1))
    assert not book["positions"] and not book["pending"] and book["cash"]==100000
    assert book["events"][-1]["action"]=="CANCEL"


def test_isolated_replay_rejects_normal_database_or_shared_storage(tmp_path):
    with pytest.raises(ValueError):
        Database(replace(Settings(),dsn="postgresql://localhost/app",storage=tmp_path,offline_replay=True))
    with pytest.raises(ValueError):
        Database(replace(Settings(),dsn="postgresql://localhost/app_test",offline_replay=True))


def test_discovery_uses_verified_isin_for_special_tickers_and_preserves_venue():
    from finding_alphas.research.hub_inputs import research_identifier, resolve_equity
    from finding_alphas.research.security import security_identity
    isin = "HK0941009539"
    code = research_identifier(dict(symbol="941/N",mic="XMEX",isin=isin))
    assert code==isin+".XMEX"
    assert research_identifier(dict(symbol="941/N",mic="XMEX")) is None
    assert research_identifier(dict(symbol="ABC",mic="XNAS"))=="ABC.XNAS"
    row = dict(kind="isin",value=isin,status="resolved",canonicalKey=isin,isPrimary=True,assetType="stock",mic="XMEX")
    assert resolve_equity([row],code)["canonicalKey"]==isin
    for field in ("mic","canonicalKey","kind"):
        with pytest.raises(ValueError):
            resolve_equity([row|{field:"different"}],code)
    assert not security_identity("ABC-PH.XNAS",dict(quoteType="EQUITY"))["common_equity_model_allowed"]
    assert not security_identity(code,dict(quoteType="EQUITY"),dict(symbol="ABC-WT"))["common_equity_model_allowed"]


def test_missing_history_is_explicit_and_never_queues_an_entry():
    from finding_alphas.jobs.worker import Worker
    from finding_alphas.research.hub_inputs import InsufficientHistory
    def analyze(*args):
        raise InsufficientHistory("85 barras")
    svc = SimpleNamespace(db=SimpleNamespace(settings=Settings()),research=SimpleNamespace(analyze=analyze))
    result = Worker(svc).handle(dict(id="test",kind="research",payload={"symbol":"ABC"}))
    assert result==dict(status="INSUFFICIENT_HISTORY",reason="85 barras",symbol="ABC",execution=False)
