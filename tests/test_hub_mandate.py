from copy import deepcopy
from datetime import date, timedelta

import numpy as np
import pytest

from test_hub_adaptive import asset, review
from finding_alphas.portfolio.hub_simulation import empty_book
from finding_alphas.portfolio.hub_mandate import adjust, evidence
from finding_alphas.portfolio.hub_adaptive import settle
from finding_alphas.research.hub_online import fit, learn


def test_holm_counts_missing_and_is_monotone():
    tests = {k:dict(p=v) for k,v in enumerate([.017,.015,None])}
    adjust(tests)
    assert tests[0]["adjusted"]==pytest.approx(.045)
    assert tests[1]["passed"] and not tests[2]["passed"]
    tests[1]["p"] = .02
    adjust(tests)
    assert not any(t["passed"] for t in tests.values())


def test_no_stitching_gaps_and_fees_apply():
    rows = [dict(date=i,value=.001) for i in range(252)]
    assert evidence(rows,.0025)["p"]==2**-12
    assert evidence(rows[1:],.0025,list(range(252)))["p"] is None
    assert evidence(rows,.02)["p"]==1


def test_no_evidence_no_capital_and_no_old_unverified_fill():
    b = empty_book(2500000)
    s = asset()
    for r in s["filter_trace"]["raw_points"]:
        r["value"] = -.001
    d = review(b,[s])[s["id"]]
    assert d["significance"]["adjusted"]==1 and not b["pending"]
    review(b,[asset()])
    b["pending"]["0"]["significance"]["adjusted"]=.051
    later = asset(n=801)
    settle(b,{"0":later},later["as_of"])
    assert not b["positions"] and b["events"][-1]["action"]=="CANCEL"


def test_deployment_tracks_fills_separately_and_preserves_start():
    b = empty_book(2500000)
    review(b,[asset(i) for i in range(12)])
    first = b["deployment"]
    assert first["invested"]==0 and first["reserved"]>first["target"]==2375000
    assert date.fromisoformat(first["deadline"])-date.fromisoformat(first["start"])==timedelta(days=42)
    review(b,[asset(i,n=801) for i in range(12)],1)
    assert b["deployment"]["gap"]==0 and b["deployment"]["start"]==first["start"]
    assert b["cash"]>=0 and len(b["positions"])==12


def test_multioutput_revision_keeps_frozen_predictions_and_scores_risk():
    first = asset()
    prior = fit(first)
    corrected = deepcopy(first)
    corrected["filter_trace"]["raw_points"][-2]["value"] = -.4
    revised = fit(corrected,prior)
    assert revised["forecast"]==prior["forecast"] and revised["tasks"]!=prior["tasks"]
    assert revised["tasks"]==fit(corrected)["tasks"]
    later = asset(n=863)
    result = fit(later,prior)
    assert result["tasks"]==pytest.approx(fit(later)["tasks"])
    assert set(result["losses"][0]["task_errors"])=={"volatility","drawdown"}


def test_numerical_failure_is_local(monkeypatch):
    class Empty:
        def execute(self,*args):
            return self
        def fetchone(self):
            return None
    def fail(*args):
        raise np.linalg.LinAlgError("singular")
    monkeypatch.setattr(np.linalg,"solve",fail)
    stats = learn(Empty(),asset())
    assert stats["error"] and stats["weight"]==0


def test_bootstrap_has_no_second_vote_and_heuristic_adapts():
    from finding_alphas.research.hub_committee import consensus, heuristic, H
    assert consensus(dict(quantitative=.1,heuristic=.2,probabilistic=.3,stochastic=100))==.2
    steady = heuristic(dict(model_values=[.002]*(12*H)))
    assert 0<steady["scale"]<1 and steady["examples"]==8
    losing = heuristic(dict(model_values=[.002]*(4*H)+[-.005]*H))
    assert losing["scale"]==0


def test_scan_acceleration_respects_queue(monkeypatch,tmp_path):
    from finding_alphas.research.hub_inputs import style_pages
    from types import SimpleNamespace
    sizes = []
    def screen(tool,args):
        sizes.append(args["pageSize"])
        return dict(structuredContent=dict(data=dict(data=[])))
    svc = SimpleNamespace(financial_hub_mcp=SimpleNamespace(call_tool=screen),
                          db=SimpleNamespace(settings=SimpleNamespace(storage=tmp_path)))
    style_pages(svc,{},10)
    assert sizes==[10]*3
