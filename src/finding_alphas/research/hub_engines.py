"""Isolated inference from the same verified MCP vintage as the issuer valuation."""
from datetime import datetime, timedelta
from hashlib import sha256
from math import isfinite
from ..adapters.financial_models import ENGINES, run_model, validate_packet
def canonical(value):
    from .service import canonical as serialize
    return serialize(value).encode("utf-8")

EXPECTED = dict(qlib="QLIB_RESEARCH_EVALUATED",kronos="KRONOS_FORECAST_COMPUTED",
                tsfm="TSFM_FORECAST_COMPUTED",finbert="FINANCIAL_SENTIMENT_COMPUTED",
                fingpt="FINGPT_INFERENCE_COMPUTED",finer="SEC_BERT_ENCODED_NO_XBRL_HEAD")


def context(dossier, management, stamp):
    news, seen, officers = [], set(), []
    for item in (dossier.get("news") or {}).get("data",[]):
        try:
            published = datetime.fromisoformat(item["publishedAt"].replace("Z","+00:00"))
            title = " ".join(item["title"].split())
            if not title or not timedelta(0)<=stamp-published<=timedelta(days=7) or title.casefold() in seen:
                continue
        except (ValueError,TypeError,KeyError,AttributeError):
            continue
        seen.add(title.casefold())
        news.append(dict(title=title,published=published.isoformat(),language=item.get("language"),
                         outlet=item.get("sourceOutlet"),id=item.get("id")))
    day=stamp.date().isoformat()
    for person in management.get("issuerPeople",[])+management.get("managers",[]):
        if not person.get("name") or (person.get("validFrom") or "")>day or (person.get("validTo") or "9999")<=day:
            continue
        if (person.get("knownAt") or "")[:10]>day:
            continue
        officers.append(dict(name=person["name"],title=person.get("title") or person.get("role"),
                             valid_from=person.get("validFrom")))
    for person in management.get("members",[]):
        if not person.get("name") or person.get("status") not in {"confirmed","presumed"}:
            continue
        if (person.get("validFrom") or "")[:10]>day:
            continue
        officers.append(dict(name=person["name"],title=person.get("roleTitle") or person.get("roleType"),
                             status=person["status"],confidence=person.get("confidence"),
                             valid_from=person.get("validFrom"),last_evidence=person.get("validTo")))
    return dict(news=sorted(news,key=lambda n:n["published"],reverse=True),officers=officers,
                next_earnings=(dossier.get("earnings") or {}).get("next"),
                events=(dossier.get("events") or {}).get("data",[]))


def prepare(symbol, profile, series, view, stamp):
    # Rebase filtered returns at the last observed close. Rescale each OHLC bar
    # uniformly to retain its internal range. Never use these prices for fills.
    prices = [series[-1]["close"]]
    for r in reversed(view["model_values"][-511:]):
        prices.append(prices[-1]/(1+r))
    prices.reverse()
    candles = []
    for bar, price in zip(series[-128:],prices[-128:]):
        scale=price/bar["close"]
        if not all(type(bar.get(k)) in (float,int) and isfinite(bar[k]) and bar[k]>0 for k in ("open","high","low","close")):
            break
        if bar.get("volume") is None or bar["low"]>min(bar["open"],bar["close"]) or bar["high"]<max(bar["open"],bar["close"]):
            break
        candles.append(dict(at=bar["at"].isoformat(),volume=bar["volume"],
                            **{k:bar[k]*scale for k in ("open","high","low","close")}))
    texts = [n["title"][:1000] for n in profile.get("news",[]) if n["language"]=="en"][:8]
    return validate_packet(dict(as_of=stamp.isoformat(),horizon=5,
        dates=[r["at"].date().isoformat() for r in series[-512:]],prices={symbol:prices},
        benchmark=[1.0]*len(prices),active_basis="LOCAL_FILTERED_PRICE_VS_ZERO_CASH",
        return_basis="LOCAL_FILTERED_PRICE",candles={symbol:candles} if len(candles)==128 else {},texts=texts))


def run(packet, engines=ENGINES):
    results = {}
    for name in engines:
        if name not in EXPECTED:
            raise ValueError("Motor desconocido")
        available = bool(packet["texts"]) if name in ("finbert","fingpt","finer") else (
            bool(packet["candles"]) if name=="kronos" else True)
        if not available:
            results[name] = dict(status="INPUT_UNAVAILABLE")
            continue
        result = run_model(name,packet,timeout=600 if name=="fingpt" else 180)
        if result["status"]=="MODEL_WORKER_BUSY":
            from ..adapters.http import ModelBusy
            raise ModelBusy()
        artifact = result.pop("model_artifact",None)
        if artifact:
            result["artifact_sha256"]=sha256(artifact.encode()).hexdigest()
        results[name]=result
    complete = [name for name,row in results.items() if row["status"]==EXPECTED[name]]
    return dict(input_sha256=sha256(canonical(packet)).hexdigest(),results=results,completed=complete,
                results_sha256=sha256(canonical(results)).hexdigest(),execution_eligible=False)



def verify_external(report, packet):
    results = report["results"]
    complete = {k for k,r in results.items() if EXPECTED.get(k)==r.get("status")}
    return (set(results)==set(ENGINES) and complete==set(report["completed"])
            and report["input_sha256"]==sha256(canonical(packet)).hexdigest()
            and report["results_sha256"]==sha256(canonical(results)).hexdigest()
            and all(not row.get("execution_eligible") for row in results.values()))
