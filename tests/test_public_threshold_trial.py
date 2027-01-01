from datetime import date
import pytest

from scripts.run_public_threshold_trial import historical_shares,prior_value,raw_split_factor
from test_counterfactual_and_email_setup import historical_input
from finding_alphas.research.counterfactual import reconstruct_snapshot
from finding_alphas.research.valuation import ModelInputs


def test_price_split_reconstruction_preserves_original_capitalization():
    splits=[dict(kind="splits",day="2020-08-31",numerator=4,denominator=1)]
    assert raw_split_factor(splits,"2019-12-31")==4
    assert raw_split_factor(splits,"2020-08-31")==1
    original_price=100*raw_split_factor(splits,"2019-12-31")
    assert original_price*1000==pytest.approx(100*4000)


def test_historical_shares_cannot_use_a_future_filing_and_adjusts_only_effective_splits():
    facts={"facts":{"dei":{"EntityCommonStockSharesOutstanding":{"units":{"shares":[
        dict(end="2019-12-31",filed="2020-02-01",val=1000,accn="old"),
        dict(end="2020-12-31",filed="2021-02-01",val=9999,accn="future")
    ]}}}}}
    splits=[dict(kind="splits",day="2020-08-31",numerator=4,denominator=1),
        dict(kind="splits",day="2022-01-01",numerator=2,denominator=1)]
    count=historical_shares(facts,splits,date(2020,9,1),date(2020,9,2))
    assert count["value"]==4000 and count["accession"]=="old"
    assert historical_shares(facts,splits,date(2020,1,1),date(2020,1,2)) is None


def test_fx_reference_is_strictly_prior_and_cannot_bridge_a_long_gap():
    values={"2020-01-01":.9,"2020-01-02":.8,"2020-02-01":.7}
    assert prior_value(values,date(2020,1,2))==(.9,"2020-01-01")
    assert prior_value(values,date(2020,1,20))==(None,None)


def test_optional_report_diagnostics_do_not_change_eligibility_or_signals():
    row,market=historical_input()
    full=reconstruct_snapshot(row,market,{},model=ModelInputs())
    lean=reconstruct_snapshot(row,market,{},model=ModelInputs(),include_diagnostics=False)
    assert full["valuation"]==lean["valuation"] and full["selection_evidence"]==lean["selection_evidence"]
    assert full["id"]==lean["id"] and "long_horizon_value" not in lean
