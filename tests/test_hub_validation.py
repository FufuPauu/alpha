from copy import deepcopy
from math import prod, sqrt
from statistics import median

import pytest

from test_hub_adaptive import asset
from test_rebuild_integration import hub_services as services
from finding_alphas.research.hub_committee import H, historical_errors
from finding_alphas.research.hub_online import fit
from finding_alphas.research.hub_validation import replay, metrics, summarize, VOTERS


def test_paired_replay_is_causal_and_keeps_real_shocks():
    view = asset(n=12*H)["filter_trace"]
    initial = replay(view)
    assert len(initial)==7
    assert all(a["through"]==b["origin"] for a,b in zip(initial,initial[1:]))
    changed = deepcopy(view)
    changed["raw_points"][5*H]["value"] = -.55
    changed["model_values"][5*H] = -.03
    later = replay(changed)
    assert later[0]["forecasts"]==initial[0]["forecasts"]
    assert later[0]["observed"]==pytest.approx(prod(1+p["value"] for p in changed["raw_points"][5*H:6*H])-1)
    assert later[0]["observed"]!=initial[0]["observed"]
    assert later[1]["forecasts"]["online"]!=initial[1]["forecasts"]["online"]
    forecasts = later[0]["forecasts"]
    for k in VOTERS:
        assert forecasts["without_"+k]==median(forecasts[j] for j in VOTERS if j!=k and j!="stochastic")
    reference = historical_errors(view,[dict(origin=r["origin"],realized=r["observed"]) for r in initial])
    scores = summarize([dict(metrics=metrics(initial))])
    for key in reference:
        assert scores[key]["rmse"]==pytest.approx(reference[key])


def test_listing_weights_and_degenerate_reference():
    def row(value):
        return dict(observed=value,forecasts=dict(committee=1.,zero=0.,historical=0.))
    a = dict(metrics=metrics([row(0.)]*20))
    b = dict(metrics=metrics([row(2.)]))
    assert summarize([a])["committee"]["skill"] is None
    assert summarize([a,b])["zero"]["rmse"]==pytest.approx(sqrt(2))
    assert summarize([a,b])["committee"]["skill"]==pytest.approx(.5)


@pytest.mark.parametrize("bad",[float("nan"),float("inf"),-1,True])
def test_bad_input_rejected_even_with_cached_network(bad):
    s = asset()
    old = fit(s)
    s["filter_trace"]["model_values"][0] = bad
    with pytest.raises(ValueError):
        fit(s,old)


def test_alignment_required():
    s = asset()
    s["filter_trace"]["raw_points"][0]["date"]="1999-12-31"
    with pytest.raises(ValueError):
        fit(s)


def test_audit_empty_or_corrupt_does_not_invent_performance(services):
    from uuid import uuid4
    from finding_alphas.db import Jsonb
    from finding_alphas.research.service import RESEARCH_VERSION
    client, svc = services
    svc.db.execute("""INSERT INTO analysis(id,symbol,as_of,snapshot,snapshot_hash)
        VALUES(%s,'INVALID',now(),%s,'bad')""",(uuid4(),Jsonb(dict(version=RESEARCH_VERSION))))
    data = client.get("/api/validation/prices").json()
    assert data["blocks"]==0 and data["models"]=={} and data["excluded"][0]["symbol"]=="INVALID"
    assert not svc.db.one("SELECT 1 FROM job")

def test_filter_keeps_direction_flat_windows_and_extreme_outcomes():
    from finding_alphas.research.hub_challengers import prepare
    view = asset()["filter_trace"]
    for row in view["raw_points"][:31]:
        row["value"] = 0.
    view["raw_points"][31]["value"] = .1
    view["raw_points"][130]["value"] = -.8
    raw,filtered,quality = prepare(view)
    assert filtered[31]==.1 and quality["flat"]>0
    assert raw[130]==-.8 and -.8<filtered[130]<0
    assert all(a*b>=0 and abs(b)<=abs(a) for a,b in zip(raw,filtered))
    assert view["raw_points"][130]["value"]==-.8
    view["raw_points"][150]["value"]=float("nan")
    with pytest.raises(ValueError):
        prepare(view)


def test_current_and_replay_agree_at_identical_origin():
    from finding_alphas.research.hub_challengers import current
    view = asset()["filter_trace"]
    for i,block in enumerate(replay(view)):
        end = (5+i)*H
        prefix = {k:view[k][:end] for k in ("dates","raw_points","model_values")}
        now = current(prefix)
        assert not now["weight"]
        for key,value in now["estimates"].items():
            assert block["forecasts"][key]==pytest.approx(value,abs=1e-12)


def test_forward_excludes_already_known_returns_and_never_rescores():
    from datetime import datetime
    from finding_alphas.research.hub_challengers import forward
    first = asset()["filter_trace"]
    later = asset(n=870)["filter_trace"]
    stamp = datetime.fromisoformat(later["dates"][805])
    trial = forward(first,None,stamp)
    assert forward(first,trial,stamp) is trial
    frozen = deepcopy(trial["pending"])
    later["raw_points"][806]["value"] = -.99
    final = forward(later,trial,datetime.fromisoformat(later["dates"][-1]))
    row, = final["results"]
    assert row["forecasts"]==frozen["forecasts"]
    assert row["observed"]==pytest.approx(prod(1+p["value"] for p in later["raw_points"][807:870])-1)
    assert forward(later,final,stamp) is final
    assert "online_v2" in summarize([dict(metrics=metrics(final["results"]))])
