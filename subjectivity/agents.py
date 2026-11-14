"""Independent bot calculations with explicit origins and no fabricated evidence."""
from dataclasses import dataclass, field
import math
import numpy as np


@dataclass
class BotResult:
    bot: str
    status: str = "SKIPPED"
    signal: float | None = None
    confidence: float = 0.
    evidence: dict = field(default_factory=dict)
    reason: str = "Faltan datos y fuentes"


def _result(name, signal, evidence, confidence=.5, reason=""):
    if not math.isfinite(signal):
        raise ValueError("Finite bot signal required")
    return BotResult(name, "OK", float(np.clip(signal, -1, 1)), confidence, evidence, reason)


def consensus_bot(data, price):
    target = data.get("target_mean")
    if target is None and data.get("recommendation_counts"):
        counts = data["recommendation_counts"]
        names, scores = ("strongBuy", "buy", "hold", "sell", "strongSell"), (1., .5, 0., -.5, -1.)
        values = [counts[k] for k in names]
        if any(not math.isfinite(v) or v < 0 for v in values):
            raise ValueError("Recuentos de analistas inválidos")
        total = sum(values)
        if total < 3:
            return BotResult("BOT-1 Consensus", reason="Menos de tres opiniones de analistas")
        return _result("BOT-1 Consensus", sum(v*s for v,s in zip(values,scores))/total, data, .45,
                       "Opiniones categóricas ponderadas; no es upside, precio objetivo ni probabilidad")
    if target is None or data.get("analyst_count", 0) < 3:
        return BotResult("BOT-1 Consensus")
    if price <= 0 or target <= 0:
        raise ValueError("Positive consensus target/price required")
    return _result("BOT-1 Consensus", (target/price-1)/.3, data, .6,
                   "Upside consenso escalado por 30%; no es probabilidad")


def news_bot(data, price):
    records = data.get("sentiment_records", [])
    if not records:
        return BotResult("BOT-2 News NLP", reason="Faltan noticias con scores NLP, edad y fuente del modelo")
    if any(not r.get("model_source") or not -1 <= r["score"] <= 1 or r["age_days"] < 0 for r in records):
        raise ValueError("News NLP requires model provenance, scores [-1,1] and nonnegative age")
    recent = [r["score"] for r in records if r["age_days"] <= 30]
    prior = [r["score"] for r in records if 30 < r["age_days"] <= 90]
    if not recent:
        return BotResult("BOT-2 News NLP", reason="Sin noticias de los últimos 30 días")
    mean = float(np.mean(recent))
    momentum = mean-float(np.mean(prior)) if prior else 0.
    return _result("BOT-2 News NLP", .7*mean+.3*momentum,
                   dict(score_30d=mean, momentum=momentum, records=records), .5,
                   "Scores del proveedor NLP; no sustituye análisis de hechos")


def insider_bot(data, price):
    records = [r for r in data.get("transactions", []) if 0 <= r["age_days"] <= 90 and r.get("open_market")]
    if not records:
        return BotResult("BOT-3 Insiders", reason="Sin transacciones verificadas de mercado abierto en 90 días")
    buys = sum(r["value_usd"] for r in records if r["side"] == "buy")
    sells = sum(r["value_usd"] for r in records if r["side"] == "sell")
    if any(r["value_usd"] < 0 or r["side"] not in {"buy", "sell"} for r in records):
        raise ValueError("Invalid insider transaction")
    buyers = len({r["insider_id"] for r in records if r["side"] == "buy"})
    signal = (buys-sells)/max(buys+sells, 100_000)
    return _result("BOT-3 Insiders", signal, dict(buy_usd=buys, sell_usd=sells, cluster_buyers=buyers, records=records), .5,
                   "Las ventas pueden responder a liquidez o planes preestablecidos")


def short_bot(data, price):
    interest = data.get("short_fraction_float")
    if interest is None:
        return BotResult("BOT-4 Short interest")
    if not 0 <= interest <= 1:
        raise ValueError("Short fraction must be in [0,1]")
    previous = data.get("previous_short_fraction")
    change = interest-previous if previous is not None else 0.
    return _result("BOT-4 Short interest", -min(interest/.15, 1.)-.5*change/.05, data, .45,
                   "Short interest es posición reportada; short-sale volume no equivale a short interest")


def options_flow_bot(data, price):
    records = data.get("records", [])
    unusual = [r for r in records if r.get("open_interest", 0) > 0 and r.get("volume", 0) > 5*r["open_interest"]]
    if not unusual:
        return BotResult("BOT-5 Options activity", reason="Sin actividad verificada volumen > 5× OI")
    calls = sum(r["volume"] for r in unusual if r["kind"] == "call" and r["strike"] > price)
    puts = sum(r["volume"] for r in unusual if r["kind"] == "put" and r["strike"] < price)
    if calls+puts == 0:
        return BotResult("BOT-5 Options activity", reason="Sin actividad OTM elegible")
    return _result("BOT-5 Options activity", (calls-puts)/(calls+puts), dict(records=unusual), .25,
                   "Sesgo de actividad OTM, sin identificación de comprador/vendedor; no demuestra smart money")


def macro_narrative_bot(data, price):
    if "signal" not in data or not data.get("narrative") or not data.get("model_source"):
        return BotResult("BOT-6 Macro narrative", reason="Falta narrativa y score de un modelo con fuente")
    if not -1 <= data["signal"] <= 1:
        raise ValueError("Macro narrative signal outside [-1,1]")
    return _result("BOT-6 Macro narrative", data["signal"], data, .35, "Opinión externa; no señal macro calibrada")


AGENTS = (consensus_bot, news_bot, insider_bot, short_bot, options_flow_bot, macro_narrative_bot)
KEYS = ("consensus", "news", "insiders", "short", "options_flow", "macro_narrative")


def run_bots(ctx):
    inputs, results = ctx.data.get("bots", {}), []
    for key, agent in zip(KEYS, AGENTS):
        evidence = inputs.get(key, {})
        if evidence and not evidence.get("source"):
            results.append(BotResult(f"BOT-{len(results)+1}", "ERROR", reason="Falta procedencia del input"))
            continue
        try:
            results.append(agent(evidence, ctx.assumptions.market_price))
        except (KeyError, ValueError, TypeError) as exc:
            results.append(BotResult(f"BOT-{len(results)+1}", "ERROR", reason=str(exc)))
    weights = [w*r.confidence if r.status == "OK" else 0. for w, r in zip(ctx.config.bot_weights, results)]
    total = sum(weights)
    signal = sum(w*(r.signal or 0.) for w, r in zip(weights, results))/total if total else None
    return dict(results=results, score=signal, effective_coverage=total,
                active_bots=sum(r.status == "OK" for r in results))
