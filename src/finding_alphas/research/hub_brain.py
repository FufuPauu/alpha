"""Forward comparisons are observational. No writes to the book or model coefficients."""

import logging
from datetime import date
from hashlib import sha256
from math import isfinite, prod, sqrt
from statistics import mean

import numpy as np
from scipy.stats import binomtest

from ..db import Jsonb, now
from .hub_challengers import current
from .hub_committee import H
from .hub_memory import verified_feature
from .service import RESEARCH_VERSION, canonical

VERSION = "brain-1"
PREFIX = "hub_experiment:" + VERSION + ":"
log = logging.getLogger(__name__)


def score(rows, name):
    pairs = [(r["loss"]["online"], r["loss"][name]) for r in rows if name in r["loss"]]
    n = len(pairs)
    wins = sum(a > b for a, b in pairs)
    p = float(binomtest(wins, n, 0.5, alternative="greater").pvalue) if n else None
    gain = mean(a - b for a, b in pairs) if n else None
    # Two predeclared challengers per listing. Re-evaluate only on mature outcomes.
    return dict(
        blocks=n,
        wins=wins,
        p=p,
        gain=gain,
        eligible=bool(n >= 12 and p <= 0.025 and gain > 0 and sum(a - b for a, b in pairs[-4:]) > 0),
    )


def advance(state, s, plan, feature, day):
    view = s["filter_trace"]
    dates = view["dates"]
    last = dates[-1]
    if last >= day or state.get("through", "") > last:
        return state
    rows = list(state.get("results", []))
    pending = state.get("pending")
    if pending:
        # Entry is the first close strictly after publication, not the last input.
        start = next((i for i, d in enumerate(dates) if d > pending["recorded"]), len(dates))
        if start == 0:
            return state | dict(warning="Falta el cierre de referencia del seguimiento")
        if start + H >= len(dates):
            return state
        y = prod(1 + p["value"] for p in view["raw_points"][start + 1 : start + H + 1]) - 1
        loss = {k: (v - y) ** 2 for k, v in pending["predictions"].items()}
        if not all(isfinite(x) for x in loss.values()):
            raise ValueError("Pérdida no finita")
        reasons = []
        if loss["online"] > loss["committee"]:
            reasons.append("La red tuvo más error que el comité")
        if pending["predictions"]["online"] * y < 0:
            reasons.append("Signo de retorno incorrecto")
        if pending.get("risk") is not None and abs(y) > pending["risk"]:
            reasons.append("Movimiento superior a una volatilidad del horizonte")
        if "document" in loss and loss["document"] >= loss["online"]:
            reasons.append("El margen documental no redujo el error")
        rows.append(
            pending
            | dict(start=dates[start], through=dates[start + H], observed=y, loss=loss, reasons=reasons)
        )
    elif state.get("through") == last:
        return state
    online = plan["online"]
    if online.get("error") or online["through"] != last:
        return state
    predictions = dict(
        online=online["estimate"],
        candidate=current(view)["estimates"]["online_v2"],
        committee=plan["synthesis"]["gross"],
        zero=0.0,
    )
    # Fit the residual only on previously frozen and matured document observations.
    history = [r for r in rows if r.get("feature")]
    slope = sum(r["feature"]["margin"] * (r["observed"] - r["predictions"]["online"]) for r in history)
    slope /= 1 + sum(r["feature"]["margin"] ** 2 for r in history)
    if feature:
        predictions["document"] = predictions["online"] + max(-0.05, min(0.05, slope * feature["margin"]))
    verdict = {name: score(rows, name) for name in ("candidate", "document")}
    winner = max(
        (k for k in verdict if verdict[k]["eligible"] and k in predictions),
        key=lambda k: verdict[k]["gain"],
        default="online",
    )
    risk = online.get("tasks", {}).get("volatility") if online.get("tasks") else None
    pending = dict(
        origin=last,
        recorded=day,
        analysis=s["id"],
        feature=feature,
        slope=slope,
        predictions=predictions,
        choice=winner,
        action=plan["action"],
        risk=risk * sqrt(H / 252) if risk is not None else None,
    )
    return dict(
        through=last,
        results=rows,
        pending=pending,
        comparison=verdict,
        symbol=s["symbol"],
        sector=s.get("sector"),
        version=VERSION,
    )


def record(services, run):
    """Call after commit. A failed experiment cannot roll back portfolio updates."""
    db = services.db
    if not db.settings.launch_authority or db.settings.offline_replay:
        return
    stamp = now()
    with db.transaction() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('hub_brain'))")
        plans = conn.execute(
            """SELECT d.document,a.snapshot,a.snapshot_hash FROM manager_decision d
            JOIN analysis a ON a.id=d.analysis_id WHERE d.run_id=%s AND d.document->'online' IS NOT NULL
            ORDER BY a.as_of DESC""",
            (run,),
        ).fetchall()
        for row in plans:
            s, d = row["snapshot"], row["document"]
            if not d.get("online") or not s.get("isin") or not d.get("significance"):
                continue
            key = PREFIX + str(s["company"]["listing_id"]) + ":" + s["isin"] + ":" + s["reporting_currency"]
            try:
                with conn.transaction():
                    if sha256(canonical(s).encode()).hexdigest() != row["snapshot_hash"]:
                        raise ValueError("Informe modificado")
                    feature = verified_feature(conn, s, stamp)
                    for suffix, input_feature in (("", None), (":document", feature)):
                        trial_key = key + suffix
                        previous = conn.execute(
                            "SELECT value FROM app_config WHERE key=%s", (trial_key,)
                        ).fetchone()
                        if suffix and not feature and not previous:
                            continue
                        old = previous["value"] if previous else {}
                        state = advance(old, s, d, input_feature, stamp.date().isoformat())
                        if state is not old:
                            conn.execute(
                                """INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key)
                                DO UPDATE SET value=excluded.value,updated_at=now()""",
                                (trial_key, Jsonb(state | dict(document_trial=bool(suffix)))),
                            )
            except (ValueError, TypeError, KeyError, IndexError, ArithmeticError, np.linalg.LinAlgError):
                log.exception("Experimento omitido en %s", s["symbol"])
        book = conn.execute("SELECT value FROM app_config WHERE key='hub_forward_book'").fetchone()
        if not book or not book["value"].get("deployment_start"):
            return
        b = book["value"]
        week = max(0, (stamp.date() - date.fromisoformat(b["deployment_start"])).days // 7)
        stats = conn.execute("""SELECT count(*) models,
            coalesce(sum(jsonb_array_length(value->'model'->'losses')),0) blocks,
            count(*) FILTER(WHERE (value #>> '{model,weight}')::float>0) contributing
            FROM app_config WHERE key LIKE 'hub_learner:%%'""").fetchone()
        summary = dict(
            **stats,
            week=week,
            at=stamp.isoformat(),
            nav=b["nav"],
            cash=b["cash"],
            unpriced=b.get("unpriced", []),
            run=str(run),
            decisions=len(plans),
            passed=sum(bool((p["document"].get("significance") or {}).get("passed")) for p in plans),
        )
        conn.execute(
            """INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT DO NOTHING""",
            ("hub_week:" + b["deployment_start"] + ":" + str(week), Jsonb(summary)),
        )


def diagnostics(db):
    learners = []
    rejected = 0
    for row in db.all("""SELECT value,updated_at FROM app_config WHERE key LIKE 'hub_learner:%%'
                         ORDER BY updated_at DESC"""):
        packet = row["value"]
        m = packet.get("model")
        if not m or sha256(canonical(m).encode()).hexdigest() != packet.get("checksum"):
            rejected += 1
            continue
        learners.append(
            dict(
                listing=m["key"][2],
                isin=m["key"][1],
                at=row["updated_at"],
                through=m["through"],
                examples=m["examples"],
                updates=m["updates"],
                estimate=m["estimate"],
                weight=m["weight"],
                remaining=m["remaining"],
                tasks=m.get("tasks"),
                losses=m["losses"][-24:],
                blocks=len(m["losses"]),
            )
        )
    companies = db.all(
        """SELECT DISTINCT ON (symbol) symbol,snapshot->>'sector' sector,
        snapshot #>> '{company,listing_id}' listing,snapshot->>'isin' isin,as_of
        FROM analysis WHERE snapshot->>'version'=%s AND snapshot->>'isin' IS NOT NULL
        ORDER BY symbol,as_of DESC""",
        (RESEARCH_VERSION,),
    )
    experiments = [
        r["value"] for r in db.all("SELECT value FROM app_config WHERE starts_with(key,%s)", (PREFIX,))
    ]
    weeks = [
        r["value"]
        for r in db.all(
            "SELECT value FROM app_config WHERE starts_with(key,'hub_week:') ORDER BY updated_at DESC LIMIT 28"
        )
    ]
    gaps = db.all("""SELECT payload->>'symbol' symbol,coalesce(payload->>'gap','Documento') reason,
        state,created_at,result->>'status' result FROM job WHERE kind='research'
        AND (key LIKE 'hub-gap:%%' OR key LIKE 'hub-document:%%') ORDER BY created_at DESC LIMIT 20""")
    return dict(
        learners=learners,
        rejected=rejected,
        companies=companies,
        experiments=experiments,
        weeks=weeks,
        gaps=gaps,
    )


def history(audit):
    names = ["online", "online_v2", "heuristic", "quantitative", "probabilistic", "stochastic", "committee"]
    rows = [b for s in audit["series"] for b in s["blocks"]]
    matrix = {}
    for k in names:
        x = [r["forecasts"][k] for r in rows]
        matrix[k] = {}
        for j in names:
            y = [r["forecasts"][j] for r in rows]
            matrix[k][j] = (
                float(np.corrcoef(x, y)[0, 1])
                if len(x) > 1 and min(x) != max(x) and min(y) != max(y)
                else None
            )
    return dict(
        matrix=matrix,
        at=audit["at"],
        models=audit["models"],
        recent=audit["recent"],
        series=[
            dict(
                symbol=s["symbol"],
                listing=s["listing"],
                partial=s["partial"],
                blocks=[
                    dict(
                        day=b["through"],
                        observed=b["observed"],
                        prediction=b["forecasts"]["online"],
                        candidate=b["forecasts"]["online_v2"],
                        base=b["forecasts"]["historical"],
                    )
                    for b in s["blocks"]
                ],
            )
            for s in audit["series"]
        ],
    )
