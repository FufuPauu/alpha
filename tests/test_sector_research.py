from base64 import b64encode
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO
import json
from types import SimpleNamespace
from zipfile import ZipFile

from PIL import Image
from pypdf import PdfReader
import pytest

from finding_alphas.research.context import ASSETS, SECTORS, information_audit, research_scope
from finding_alphas.research.biomedical import biomedical
from finding_alphas.portfolio.manager import PortfolioManager, make_plan, size_target
from finding_alphas.portfolio.allocation import score
from finding_alphas.reporting.dossier import Book, dossier
from finding_alphas.reporting.exports import excel
from finding_alphas.research.financial_hub import capture_financial_hub


def snapshot():
    return dict(id="00000000-0000-0000-0000-000000000001", symbol="TEST",name="Test",as_of="2026-11-21T12:00:00+00:00",
        reporting_currency="USD",quote=dict(price="125.53",currency="USD",observed_at="2026-11-20T21:00:00+00:00"),
        valuation=dict(status="COMPLETE",price=57.71,upside=57.71/125.53-1,assumptions={"comparison_price":125.53}),
        annual=[],metrics={},risks={},controls={},warnings=[],sparkline=[])


@pytest.mark.parametrize("industry,key",[("Banks - Diversified","BANKS"),("Drug Manufacturers - General","PHARMA"),
    ("Biotechnology","PHARMA"),("REIT - Industrial","REIT"),("Semiconductors","SEMIS"),
    ("Software - Application","SOFTWARE"),("Medical Devices","HEALTH"),("Asset Management","FINANCIALS")])
def test_industry_takes_precedence_over_broad_sector(industry,key):
    assert research_scope({"industry":industry},"Financial Services")["sector_key"] == key


@pytest.mark.parametrize("kind",list(ASSETS))
def test_assets_have_distinct_methods(kind):
    scope = research_scope({"quoteType":kind})
    assert scope["asset_type"] == kind and scope["asset_method"]


def test_integrity_finds_wrong_denominator_and_currency():
    s = snapshot()
    assert not information_audit(s)["blocking"]
    s["valuation"]["upside"] = 1-125.53/57.71
    assert information_audit(s)["blocking"]
    s["reporting_currency"] = "EUR"
    assert any(r["code"]=="CURRENCY" for r in information_audit(s)["checks"])


def test_pdf_paginates_long_tables_and_paragraphs_with_actual_totals():
    book = Book(snapshot())
    book.page("Test","Prueba de continuidad",title="Documento largo")
    book.table(["Clave","Evidencia"],[[str(i),"Texto científico verificable. "*18] for i in range(30)])
    book.text("Una explicación extensa debe conservar todo el contenido. "*350)
    reader = PdfReader(BytesIO(book.finish()))
    assert len(reader.pages)>5
    assert reader.outline
    for page in reader.pages:
        assert str(len(reader.pages)) in page.extract_text()
    text = " ".join(p.extract_text() for p in reader.pages)
    assert "29" in text and "explicación extensa" in text


def test_etf_report_uses_asset_terms_and_never_corporate_dcf():
    s = snapshot()
    s["research_scope"] = research_scope({"quoteType":"ETF"})
    reader = PdfReader(BytesIO(dossier(s,{})))
    text = " ".join(p.extract_text() for p in reader.pages)
    assert len(reader.pages)==3
    assert "NAV" in text and "tracking difference" in text
    assert "Proyecciones" not in text


def test_financial_hub_material_is_frozen_and_exported(tmp_path):
    report = snapshot() | {"symbol": "SPY", "isin": "US78462F1030",
                           "research_scope": research_scope({"quoteType": "ETF"})}
    cutoff = datetime.fromisoformat(report["as_of"])
    url = "https://financial-hub.es/etf/US78462F1030"
    image = BytesIO()
    Image.new("RGB", (240, 120), "navy").save(image, format="PNG", dpi=(72, 72))
    material = dict(symbol="SPY", isin=report["isin"], observed_at=report["as_of"],
                    tables=[dict(title="Datos del fondo", source=url, columns=["Dato", "Valor"],
                                 rows=[["Patrimonio", 1000]])],
                    charts=[dict(title="Cierres", source=url, unit="USD",
                                 points=[["2026-11-18", 10], ["2026-11-20", 12]]),
                            dict(title="Gráfico original", source=url, credit="Atribución de prueba",
                                 png_base64=b64encode(image.getvalue()).decode("ascii"))])
    assert capture_financial_hub(report, tmp_path, cutoff)["status"] == "LINKS_ONLY"
    path = tmp_path / "instrument-SPY.json"
    path.write_text(json.dumps(material), encoding="utf-8")
    report["financial_hub"] = capture_financial_hub(report, tmp_path, cutoff)
    assert report["financial_hub"]["status"] == "IMPORTED"
    path.write_text(json.dumps(material | {"isin": "US0378331005"}), encoding="utf-8")
    assert capture_financial_hub(report, tmp_path, cutoff)["status"] == "IMPORT_ERROR"
    path.write_text(json.dumps(material | {"observed_at": (cutoff + timedelta(seconds=1)).isoformat()}),
                    encoding="utf-8")
    assert capture_financial_hub(report, tmp_path, cutoff)["status"] == "IMPORT_ERROR"

    pdf = PdfReader(BytesIO(dossier(report, {})))
    assert pdf.outline[-1]["/Title"] == "Financial Hub Pro"
    appendix = pdf.pages[3:]
    text = " ".join(page.extract_text() for page in appendix)
    assert "Patrimonio" in text and "USD" in text and "Atribución de prueba" in text
    assert any(page.images for page in appendix)
    assert any(annotation.get_object()["/A"]["/URI"] == url
               for page in appendix for annotation in page.get("/Annots", []))
    with ZipFile(BytesIO(excel(report))) as workbook:
        assert b"Financial Hub Pro" in workbook.read("xl/workbook.xml")
        series = workbook.read("xl/charts/chart1.xml")
        assert b"'Financial Hub Pro'!$B$" in series and b"<c:v>12</c:v>" in series
        assert workbook.read("xl/media/image1.png") == image.getvalue()


def test_biomedical_rejects_collaborator_and_similar_manufacturer():
    stamp = datetime(2026,11,21,tzinfo=timezone.utc)
    trial = dict(protocolSection=dict(identificationModule={"nctId":"NCT12345678","briefTitle":"Trial"},
        sponsorCollaboratorsModule={"leadSponsor":{"name":"Example Inc."}},
        armsInterventionsModule={"interventions":[{"type":"DRUG","name":"Drug X"}]},
        designModule={"phases":["PHASE2"]}),hasResults=False)
    wrong = dict(trial,protocolSection=trial["protocolSection"] | {"sponsorCollaboratorsModule":{"leadSponsor":{"name":"Example Other"}}})
    label = dict(set_id="12345678-1234-1234-1234-123456789012",openfda={"manufacturer_name":["Example Inc."],"brand_name":["X"]},
                 mechanism_of_action=["Observed mechanism from source"])
    class Http:
        def get(self,provider,*args,**kwargs):
            payload = {"studies":[trial,wrong],"nextPageToken":"more"} if provider=="clinicaltrials" else {
                "results":[label, label | {"openfda":{"manufacturer_name":["Example Other"]}}]}
            return SimpleNamespace(json=lambda:payload,retrieved_at=stamp)
    data = biomedical(Http(),"Example Inc.")
    assert len(data["trials"])==len(data["labels"])==1
    assert data["trials_more_available"]
    assert data["labels"][0]["mechanism"]=="Observed mechanism from source"
    assert not data["trials"][0]["has_results"]


def test_fx_cache_expands_for_second_assets_longer_history():
    manager = PortfolioManager.__new__(PortfolioManager)
    recent = date(2026,11,10)
    def read(key):
        return [dict(at=datetime.combine(recent-timedelta(days=i),datetime.min.time(),tzinfo=timezone.utc),
                     adjusted_close=100) for i in range(5 if key=="short" else 100)]
    calls = []
    def fx(currency,start,end):
        calls.append((start,end))
        return {start+timedelta(days=i):.9 for i in range((end-start).days+1)},"fixture"
    manager.history = SimpleNamespace(read=read)
    manager.providers = SimpleNamespace(fx_history=fx)
    cache = {}
    short = manager.historical_eur({"history_ref":"short","market_series":{"currency":"USD"}},cache)
    long = manager.historical_eur({"history_ref":"long","market_series":{"currency":"USD"}},cache)
    assert len(short)==5 and len(long)==100 and len(calls)==2
    assert calls[1][0]<calls[0][0]


def test_minimum_ticket_cannot_bypass_small_optimizer_allocation():
    plan = make_plan("TEST",snapshot(),0,mark={"unit_eur":"50"},current_weight=0,current_cost_cents=0,metrics={"upside":.5})
    size_target(plan,.001,2_500_000)
    assert plan["target_units"]==0 and "MINIMUM_PURCHASE_EXCEEDS_LIMIT" in plan["reasons"]


def test_p10_uses_reporting_currency_comparison_in_multicurrency_portfolio():
    s = snapshot()
    s["reporting_currency"] = "EUR"
    s["risks"] = {"annualized_volatility":.2}
    s["valuation"]["assumptions"]["comparison_price"] = 100
    s["valuation"]["uncertainty"] = {"p10":70}
    opinion = score(s,125.53)
    assert opinion["p10_upside"]==pytest.approx(-.3)


def test_liquid_investments_are_excluded_from_operating_reinvestment_and_added_to_bridge():
    from finding_alphas.research.valuation import ModelInputs, _net_reinvestment, value_equity
    previous = dict(current_assets=300,cash=50,current_liabilities=100,current_debt_total=20,short_term_investments=100)
    current = previous | {"current_assets":400,"short_term_investments":200}
    assert _net_reinvestment(current,previous)==0
    years = [dict(period_end=f"{2026-i}-01-31",balance="PASS",values=dict(
        revenue=1000-i*100,ebit=250,tax=40,pretax_income=200,debt=100,cash=50,capex=50,depreciation=40,
        current_assets=300-i*20,current_liabilities=100,current_debt_total=20)) for i in range(2)]
    base = value_equity(years,40,40,ModelInputs())
    for i,row in enumerate(years):
        row["values"]["short_term_investments"] = 100-i*10
        row["values"]["current_assets"] += 100-i*10
    adjusted = value_equity(years,40,40,ModelInputs())
    assert adjusted["price"]==pytest.approx(base["price"]+100/40)
    assert adjusted["assumptions"]["net_reinvestment_ratio"]==base["assumptions"]["net_reinvestment_ratio"]
