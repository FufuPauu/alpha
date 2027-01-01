"""Cross-sectional shadow network. No trading APIs or access to order weights."""

import json
import math
from collections import defaultdict
from datetime import date, datetime, timedelta
from hashlib import sha256
from pathlib import Path

import numpy as np
from sklearn.neural_network import MLPRegressor
from threadpoolctl import threadpool_limits

from ..db import Jsonb, now
from .financial_hub_pipeline import verify_capture
from .hub_committee import H
from .hub_inputs import decode, require, resolve_equity
from .hub_sectors import metrics
from .service import RESEARCH_VERSION, canonical

KEY = "hub_transfer_v1"
TASKS = ("return", "volatility", "drawdown")


def observed_trace(record, profile, identity, currency):
    """Reuse only monitored prices whose archived listing and currency still match."""
    from ..portfolio.hub_monitor import daily_view

    stamp = datetime.fromisoformat(record["observed_at"])
    require(stamp <= now(), "Observación futura")

    def extract(ref, dataset):
        require(verify_capture(ref), "Observación alterada")
        packet = json.loads(Path(ref["path"]).read_bytes())
        payload = packet["raw_result"]["structuredContent"]
        age = stamp - datetime.fromisoformat(packet["captured_at"])
        require(
            payload["dataset"] == dataset and timedelta(0) <= age < timedelta(minutes=10),
            "Observación incompatible",
        )
        return payload["data"]

    search, chart = record["captures"][:2]
    security = resolve_equity(extract(search, "search.resolve")["data"], identity["isin"])
    require(
        security["instrumentId"] == profile["instrument_id"]
        and security["listingId"] == profile["listing_id"]
        and security["currency"] == currency,
        "Identidad de seguimiento incompatible",
    )
    trace = daily_view(extract(chart, "get_prices.bars"), profile["listing_id"], stamp.date())
    require(trace["dates"][-1] == record["close"], "Cierre no conciliado")
    return trace


def panel(db):
    """Select exactly one verified series per primary listing, including price-only investigations."""
    rows = db.all(
        """WITH candidates AS (
        SELECT symbol,id,as_of AS stamp,false AS partial FROM analysis
        WHERE snapshot->>'version'=%s AND as_of<=now()
        UNION ALL
        SELECT result->>'symbol',id,created_at,true FROM job WHERE kind='research' AND state='DONE'
          AND result->>'status'='PRICE_ONLY' AND created_at<=now())
        SELECT DISTINCT ON(symbol) * FROM candidates ORDER BY symbol,stamp DESC,id DESC""",
        (RESEARCH_VERSION,),
    )
    monitored = {
        str(row["value"]["listing"]): row["value"]
        for row in db.all("""
        SELECT DISTINCT ON(value->>'listing') value FROM app_config WHERE starts_with(key,'hub_observed:')
        ORDER BY value->>'listing',value->>'close' DESC,updated_at DESC""")
    }
    series, excluded = {}, []
    for row in sorted(rows, key=lambda r: r["stamp"], reverse=True):
        symbol = row["symbol"]
        try:
            if row["partial"]:
                source = db.one("SELECT result FROM job WHERE id=%s", (row["id"],))["result"]
                stamp = datetime.fromisoformat(source["as_of"])
            else:
                stored = db.one("SELECT snapshot,snapshot_hash FROM analysis WHERE id=%s", (row["id"],))
                doc = stored["snapshot"]
                if sha256(canonical(doc).encode()).hexdigest() != stored["snapshot_hash"]:
                    raise ValueError("Huella del informe incorrecta")
                source = doc["financial_hub_mcp"]
                stamp = datetime.fromisoformat(source["captured_at"])
            if stamp > now():
                raise ValueError("Captura futura")
            review = {}
            profile, identity, quote, years, _, trace = decode(
                source["captures"],
                symbol,
                stamp,
                modern=True,
                allow_partial=True,
                sector_models=True,
                forward_inputs=True,
                review=review,
            )
            listing = str(profile["listing_id"])
            if listing in series:
                raise ValueError("Cotización repetida")
            sector = profile["sector"]
            if not sector:
                raise ValueError("Sin sector verificable")
            observation = monitored.get(listing)
            if observation and observation["close"] > trace["dates"][-1]:
                trace = observed_trace(observation, profile, identity, quote.currency)
            review.update(metrics=metrics(review, years), error=profile.get("accounting_error"))
            recovered = bool(
                row["partial"]
                and years
                and not review["block"]
                and "truncado dentro de la ventana" in source.get("reason", "")
            )
            item = {
                "review": review,
                "recovered": recovered,
                "symbol": symbol,
                "listing": listing,
                "isin": identity.get("isin"),
                "sector": sector,
                "currency": quote.currency,
                "trace": trace,
                "partial": row["partial"],
                "source": str(row["id"]),
                "fiscal_end": years[0]["period_end"] if years else None,
                "publication": years[0]["published_on"] if years else None,
            }
            samples(item)  # A malformed listing must not abort the shared fit.
            series[listing] = item
        except (ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError, OSError) as exc:
            excluded.append({"symbol": symbol, "reason": str(exc)[:155]})
    return list(series.values()), excluded


def predictors(values):
    x = np.asarray(values, float)
    vol = max(0.001, float(x.std()))
    return np.clip(
        [
            *(x[-n:].sum() / (vol * math.sqrt(n)) for n in (5, 21, H)),
            math.log(vol / 0.015),
            x[-21:].std() / vol - 1,
        ],
        -4,
        4,
    )


def samples(item):
    trace = item["trace"]
    dates = trace["dates"]
    raw = np.array([p["value"] for p in trace["raw_points"]], float)
    clean = trace["model_values"]
    if (
        dates != [p["date"] for p in trace["raw_points"]]
        or dates != sorted(set(dates))
        or len(raw) != len(clean)
        or len(raw) < 2 * H
        or not np.isfinite([raw, clean]).all()
        or min(raw) <= -1
        or min(clean) <= -1
    ):
        raise ValueError("Serie transversal no válida")
    rows = []
    # Anchoring to the beginning avoids changing past folds on each appended close.
    for i in range(H, len(raw) + 1, H):
        row = {
            "listing": item["listing"],
            "sector": item["sector"],
            "origin": dates[i - 1],
            "x": predictors(clean[i - H : i]),
        }
        if i + H <= len(raw):
            future = raw[i : i + H]
            path = np.cumprod(1 + future)
            y = [
                path[-1] - 1,
                future.std(ddof=1) * math.sqrt(252),
                max(1 - path / np.maximum.accumulate(np.maximum(path, 1))),
            ]
            if not np.isfinite(y).all():
                raise ValueError("Objetivo transversal no válido")
            rows.append(row | {"y": y, "end": dates[i + H - 1]})
    current = {
        "listing": item["listing"],
        "sector": item["sector"],
        "origin": dates[-1],
        "x": predictors(clean[-H:]),
    }
    return rows, current


def hidden(x, model):
    z = np.tanh(np.asarray(x) @ model["weights"] + model["bias"])
    return np.column_stack([np.ones(len(z)), z])


def fit(rows):
    x = np.array([r["x"] for r in rows])
    y = np.array([r["y"] for r in rows])
    center = y.mean(axis=0)
    scale = np.maximum(0.001, y.std(axis=0))
    targets = (y - center) / scale
    net = MLPRegressor(
        hidden_layer_sizes=(12,),
        activation="tanh",
        solver="adam",
        random_state=763,
        alpha=1.0,
        max_iter=350,
        batch_size=min(128, len(rows)),
        tol=1e-4,
    )
    net.fit(x, targets)
    if net.n_iter_ >= net.max_iter:
        raise ValueError("Ajuste global sin convergencia")
    model = {
        "weights": net.coefs_[0].tolist(),
        "bias": net.intercepts_[0].tolist(),
        "base": np.vstack([net.intercepts_[1], net.coefs_[1]]).tolist(),
        "center": center.tolist(),
        "scale": scale.tolist(),
        "through": max(r["end"] for r in rows),
    }
    design = hidden(x, model)
    residual = targets - design @ model["base"]
    for field, penalty in (("sector", 48.0), ("listing", 96.0)):
        groups = defaultdict(list)
        for i, row in enumerate(rows):
            groups[row[field]].append(i)
        heads = {}
        for key, ids in groups.items():
            if field == "sector" and len({rows[i]["listing"] for i in ids}) < 2:
                continue
            if len(ids) < 4:
                continue
            a = design[ids]
            coef = np.linalg.solve(a.T @ a + penalty * np.eye(a.shape[1]), a.T @ residual[ids])
            residual[ids] -= a @ coef
            heads[key] = coef.tolist()
        model[field] = heads
    canonical(model)
    return model


def predict(model, row):
    if model["through"] > row["origin"]:
        raise ValueError("Etiquetas posteriores al origen")
    z = hidden([row["x"]], model)[0]
    eta = z @ model["base"]
    result = {}
    for level in ("global", "sector", "listing"):
        if level != "global" and row[level] in model[level]:
            eta = eta + z @ model[level][row[level]]
        y = eta * model["scale"] + model["center"]
        if not np.isfinite(y).all():
            raise ValueError("Predicción no finita")
        result[level] = [float(max(y[0], -1.0)), float(max(y[1], 0)), float(np.clip(y[2], 0, 1))]
    return result


def pretrain(series):
    rows, latest = [], []
    for item in series:
        examples, point = samples(item)
        rows.extend(examples)
        latest.append(point)
    if len(series) < 2 or len(rows) < 40:
        raise ValueError("Faltan cotizaciones para el entrenamiento compartido")
    last = max(p["origin"] for p in latest)
    cut = (date.fromisoformat(last) - timedelta(days=365)).isoformat()
    train = [r for r in rows if r["end"] < cut]
    test = [r for r in rows if r["origin"] >= cut]
    if len(train) < 20 or not test:
        raise ValueError("Sin partición temporal válida")
    with threadpool_limits(limits=1, user_api="blas"):
        validation = fit(train)
        errors = defaultdict(list)
        for row in test:
            estimates = predict(validation, row)
            estimates["mean"] = validation["center"]
            for name, estimate in estimates.items():
                errors[name].append((np.array(row["y"]) - estimate) ** 2)
        rmse = {k: dict(zip(TASKS, np.sqrt(np.mean(v, axis=0)).tolist())) for k, v in errors.items()}
        fresh = (date.fromisoformat(last) - timedelta(days=5)).isoformat()
        common = min(point["origin"] for point in latest if point["origin"] >= fresh)
        final = fit([row for row in rows if row["end"] <= common])
        outputs = []
        for item, point in zip(series, latest):
            record = {k: v for k, v in item.items() if k != "trace"}
            record.update(
                origin=point["origin"],
                sector_head=item["sector"] in final["sector"],
                local_head=item["listing"] in final["listing"],
            )
            # Stale markets cannot receive predictions from a later common cutoff.
            if (
                final["through"] <= point["origin"]
                and (date.fromisoformat(last) - date.fromisoformat(point["origin"])).days <= 5
            ):
                record["predictions"] = {k: dict(zip(TASKS, v)) for k, v in predict(final, point).items()}
            outputs.append(record)
    return {
        "model": final,
        "report": {
            "mode": "SHADOW",
            "weight": 0,
            "cut": cut,
            "through": final["through"],
            "validation_through": validation["through"],
            "examples": len(rows),
            "train": len(train),
            "test": len(test),
            "sectors": len(final["sector"]),
            "listings": len(final["listing"]),
            "rmse": rmse,
            "outputs": outputs,
        },
    }


def report(db):
    stored = db.one("SELECT value FROM app_config WHERE key=%s", (KEY,))
    if not stored:
        return None
    return verified_report(stored["value"])


def verified_report(packet):
    try:
        body = {k: packet[k] for k in ("report", "model")}
        if (
            sha256(canonical(body).encode()).hexdigest() == packet.get("checksum")
            and body["report"]["version"] == KEY
        ):
            return body["report"]
    except (ValueError, TypeError, KeyError):
        pass
    return {"error": "Red compartida descartada por integridad", "outputs": []}


def follow(outputs, series, prior, day):
    """Freeze the first prediction until 63 post-recording returns mature."""
    previous = {(r["listing"], r["isin"], r["currency"]): r for r in prior}
    for row, item in zip(outputs, series):
        old = previous.get((row["listing"], row["isin"], row["currency"]), {})
        pending = old.get("pending")
        history = list(old.get("history", []))
        trace = item["trace"]
        dates = trace["dates"]
        if pending:
            start = next((i for i, d in enumerate(dates) if d > pending["day"]), len(dates))
            if start == 0:
                row["warning"] = "Se perdió el cierre inicial"
                pending = None
            elif start + H < len(dates):
                outcome = (
                    math.prod(1 + p["value"] for p in trace["raw_points"][start + 1 : start + 1 + H]) - 1
                )
                history.append(pending | {"observed": outcome, "through": dates[start + H]})
                pending = None
        if (
            not pending
            and row.get("predictions")
            and 0 < (date.fromisoformat(day) - date.fromisoformat(row["origin"])).days <= 5
        ):
            pending = {
                "day": day,
                "origin": row["origin"],
                "estimate": row["predictions"]["listing"]["return"],
            }
        row.update(pending=pending, history=history[-24:])


def run(db):
    series, excluded = panel(db)
    if len(series) < 2:
        return {"status": "INSUFFICIENT_DATA", "excluded": excluded}
    packet = pretrain(series)
    summary = packet["report"]
    prior = report(db) or {}
    stamp = now()
    follow(summary["outputs"], series, prior.get("outputs", []), stamp.date().isoformat())
    summary.update(at=stamp.isoformat(), excluded=excluded, version=KEY)
    packet["checksum"] = sha256(canonical(packet).encode()).hexdigest()
    with db.transaction() as conn:
        account = conn.execute(
            "SELECT managed,write_authority FROM paper_account WHERE id=1 FOR UPDATE"
        ).fetchone()
        control = conn.execute("SELECT value FROM app_config WHERE key='hub_autonomy'").fetchone()
        if (
            not db.settings.launch_authority
            or db.settings.offline_replay
            or not account
            or not account["managed"]
            or not account["write_authority"]
            or control
            and not control["value"]["active"]
        ):
            return {"status": "PAUSED"}
        conn.execute(
            """INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key)
            DO UPDATE SET value=excluded.value,updated_at=now()
            WHERE app_config.value #>> '{report,at}' < excluded.value #>> '{report,at}'""",
            (KEY, Jsonb(packet, dumps=canonical)),
        )
    return {
        "status": "SHADOW",
        "examples": summary["examples"],
        "symbols": len(series),
        "test": summary["test"],
    }
