from copy import deepcopy
from datetime import date,timedelta

import pytest

from finding_alphas.research.counterfactual import reconstruct_snapshot,validate_counterfactual
from finding_alphas.research.valuation import ModelInputs,value_equity
from finding_alphas.research.context import research_scope
from finding_alphas.research.security import security_identity
from finding_alphas.portfolio.policy import POLICY_VERSION
from test_rebuild_models import years
from test_rebuild_integration import services
from test_trade_journal import settings


def historical_input():
    stamp="2014-12-31T23:59:59+00:00";annual=years()
    for i,y in enumerate(annual):
        y.update(period_end=f"{2014-i}-09-30",published_on=f"{2014-i}-11-15")
    profile=dict(quoteType="EQUITY",industry="Software - Application",sector="Technology")
    identity=dict(symbol="ABC",country="US",reporting_currency="EUR",quote_currency="EUR",sector_key="SOFTWARE",
        available_at="2010-01-01T00:00:00+00:00",security_identity=security_identity("ABC",profile,{}),
        research_scope=research_scope(profile,"Technology"))
    row=dict(as_of=stamp,identity=identity,shares=dict(value=40,available_at="2014-11-15T00:00:00+00:00"),annual=annual)
    days=[str(date(2013,1,1)+timedelta(days=i)) for i in range(730)]
    market=dict(ABC=dict(execution_prices={d:40 for d in days},research_prices={d:40+(i%7) for i,d in enumerate(days)},volume={d:1000000 for d in days}))
    market["ABC"]["execution_prices"]["2014-12-31"]=40
    market["ABC"]["research_prices"]["2014-12-31"]=40
    return row,market


def test_current_rules_reconstruct_a_date_before_the_application_existed():
    row,market=historical_input();before=deepcopy(row);params=ModelInputs()
    snapshot=reconstruct_snapshot(row,market,{},model=params)
    expected=value_equity(row["annual"],40,40,params,sector_key="SOFTWARE")
    assert snapshot["valuation"]["price"]==expected["price"]
    assert snapshot["selection_evidence"]["policy_version"]==POLICY_VERSION
    assert snapshot["selection_evidence"]["available_at"].startswith("2014-")
    assert snapshot["counterfactual_provenance"]["record_type"].startswith("RETROSPECTIVE")
    assert row==before


@pytest.mark.parametrize("part",["shares","identity","annual","macro","document"])
def test_counterfactual_rejects_future_information_from_each_layer(part):
    row,market=historical_input()
    if part in {"shares","identity"}:row[part]["available_at"]="2026-11-26T00:00:00+00:00"
    elif part=="annual":row["annual"][0]["published_on"]="2026-11-26"
    elif part=="macro":row["macro_context"]={"available_at":"2026-11-26T00:00:00+00:00"}
    else:row["primary_evidence"]={"available_at":"2014-01-01T00:00:00+00:00","documents":[{"retrieved_at":"2026-11-26T00:00:00+00:00"}]}
    with pytest.raises(ValueError,match="FUTURE"):reconstruct_snapshot(row,market,{},model=ModelInputs())


def test_counterfactual_does_not_use_future_price_history_or_present_calibration():
    row,market=historical_input();first=reconstruct_snapshot(row,market,{},model=ModelInputs())
    market["ABC"]["research_prices"]["2026-11-26"]=999999
    second=reconstruct_snapshot(row,market,{},model=ModelInputs())
    assert first==second and "learning" not in second["selection_evidence"]["signal"]


def test_changed_historical_market_input_changes_the_reconstruction_identity():
    row,market=historical_input();first=reconstruct_snapshot(row,market,{},model=ModelInputs())
    market["ABC"]["execution_prices"]["2014-12-31"]=44
    second=reconstruct_snapshot(row,market,{},model=ModelInputs())
    assert first["id"]!=second["id"]
    assert first["counterfactual_provenance"]["causal_market_sha256"]!=second["counterfactual_provenance"]["causal_market_sha256"]


def test_auto_discount_refuses_a_beta_benchmark_in_another_currency():
    row,market=historical_input()
    row["riskfree"]=dict(available_at="2014-12-31T00:00:00+00:00",date="2014-12-31",currency="EUR",rate=.02)
    market["ABC"]["local_beta_benchmark_currency"]="USD"
    with pytest.raises(ValueError,match="BETA_BENCHMARK_CURRENCY"):reconstruct_snapshot(row,market,{})


def test_non_euro_reconstruction_requires_historical_fx_for_each_price():
    row,market=historical_input()
    row["identity"].update(reporting_currency="USD",quote_currency="USD")
    market["ABC"]["execution_fx"]={"2014-12-31":.8}
    with pytest.raises(ValueError,match="HISTORICAL_PRICE_FX_MISSING"):reconstruct_snapshot(row,market,{},model=ModelInputs())


def test_counterfactual_reports_missing_inputs_instead_of_waiting_for_live_trade_history():
    result=validate_counterfactual({},end=date(2026,11,25),filters={})
    assert result["manager_wins"] is None and result["tested_rules_outperformed"] is None
    assert not result["counterfactual"]["original_live_archive_required"]
    assert result["counterfactual"]["reconstructed"]==0


def test_failed_reconstruction_cannot_silently_remove_a_company_from_the_test():
    row,market=historical_input();row["shares"]["available_at"]="2026-01-01T00:00:00+00:00"
    report=validate_counterfactual(dict(historical_inputs=[row],market=market),end=date(2026,11,25),filters={},model=ModelInputs())
    assert "COUNTERFACTUAL_INPUT_RECONSTRUCTION_FAILED" in report["audit"]["blockers"]
    assert len(report["counterfactual"]["rejected"])==1


def test_email_activation_authenticates_before_saving_and_normalizes_google_groups(monkeypatch):
    from finding_alphas.portfolio import email_alerts as mail
    calls=[]
    def check(config):
        assert config["password"]=="abcdefghijklmnop"
        calls.append("authenticate");return dict(status="SMTP_AUTHENTICATED",mail_sent=False)
    def save(config):
        assert calls==["authenticate"] and config["enabled"]
        calls.append("save");return mail.public_settings(config)
    monkeypatch.setattr(mail,"check_connection",check);monkeypatch.setattr(mail,"save_settings",save)
    result=mail.activate_settings(settings()|dict(host="smtp.gmail.com",password="abcd efgh ijkl mnop"))
    assert result["activated"] and not result["mail_sent"] and calls==["authenticate","save"]
    assert "password" not in result["settings"]


def test_rejected_email_authorization_preserves_existing_configuration(monkeypatch):
    from finding_alphas.portfolio import email_alerts as mail
    monkeypatch.setattr(mail,"check_connection",lambda config:dict(status="SMTP_CONNECTION_OR_AUTHORIZATION_FAILED"))
    monkeypatch.setattr(mail,"save_settings",lambda config:pytest.fail("must not save rejected credentials"))
    assert not mail.activate_settings(settings())["activated"]


def test_email_activation_endpoint_does_not_reflect_secrets_or_execute_a_trade(services,monkeypatch):
    from finding_alphas.portfolio import email_alerts as mail
    client,s=services
    monkeypatch.setattr(mail,"check_connection",lambda config:dict(status="SMTP_CONNECTION_OR_AUTHORIZATION_FAILED"))
    response=client.post("/api/portfolio/email-notifications/activate",json=settings())
    assert response.status_code==200 and not response.json()["activated"]
    invalid=client.post("/api/portfolio/email-notifications/activate",json=settings()|dict(password="do-not-reflect"*100))
    assert invalid.status_code==422 and "do-not-reflect" not in invalid.text
    assert not s.db.all("SELECT * FROM paper_event")
