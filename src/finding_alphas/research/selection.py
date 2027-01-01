"""Issuer-aware discovery and dated sector comparisons; no fitted return forecasts."""
from collections import defaultdict,Counter
from datetime import datetime
from math import ceil,isfinite,log1p
import re
from urllib.parse import urlsplit
from finding_alphas.db import normalize
from finding_alphas.market_data.identity import listing_isin
from .security import snapshot_security


SELECTION_VERSION = "issuer-sector-1"


def legal_cik(snapshot):
    value = str(snapshot.get("cik") or "")
    return str(int(value)) if value.isdigit() else value


def business_alias(snapshot):
    company = snapshot.get("company") or {}
    host = urlsplit(company.get("website") or "").hostname
    name = re.sub(r"[^a-z0-9 ]"," ",str(snapshot.get("name") or "").casefold())
    words = [w for w in name.split() if w not in {"inc","corp","corporation","plc","limited","ltd","sa","nv","ag","the"}]
    country = company.get("country")
    if not host or not words or not country:
        return None
    return "BUSINESS:"+host.removeprefix("www.")+":"+" ".join(words)+":"+country.casefold()


def same_issuer(left,right):
    if left.get("cik") and right.get("cik"):
        return legal_cik(left)==legal_cik(right)
    return bool(issuer_tokens(left) & issuer_tokens(right))


def issuer_tokens(snapshot):
    tokens = set()
    if isin := listing_isin(snapshot):
        tokens.add("ISIN:"+isin)
    if alias := business_alias(snapshot):
        tokens.add(alias)
        # The company profile supplies the domicile. Market country and web
        # domain can both differ for the same issuer's alternate listing.
        name = normalize(str(snapshot.get("name") or "").replace(".",""))
        country = normalize(str((snapshot.get("company") or {}).get("country") or ""))
        if len(name) >= 7 and country:
            tokens.add(f"LEGAL_NAME:{country}:{name}")
    return tokens


def issuer_groups(snapshots):
    """Join listing identities without allowing weak evidence to bridge conflicting CIKs."""
    members = defaultdict(set)
    parent, ciks = {}, {}
    for snapshot in snapshots:
        symbol = snapshot["symbol"]
        parent[symbol] = symbol
        cik = legal_cik(snapshot)
        ciks[symbol] = {cik} if cik else set()
        tokens = issuer_tokens(snapshot)
        if cik:
            tokens.add("CIK:"+cik)
        for token in tokens:
            members[token].add(symbol)

    def root(symbol):
        while parent[symbol]!=symbol:
            parent[symbol] = parent[parent[symbol]]
            symbol = parent[symbol]
        return symbol

    strengths = {"CIK":0,"ISIN":1,"BUSINESS":2,"LEGAL_NAME":3}
    for token, symbols in sorted(members.items(),key=lambda pair:(strengths[pair[0].split(":",1)[0]],pair[0])):
        roots = sorted({root(symbol) for symbol in symbols})
        known = set().union(*(ciks[symbol] for symbol in roots))
        if len(known)<=1:
            ciks[roots[0]] = known
            for symbol in roots[1:]:
                parent[symbol] = roots[0]
    keys = {symbol:("CIK:"+next(iter(ciks[symbol])) if ciks[symbol] else "SYMBOL:"+symbol)
            for symbol in parent if parent[symbol]==symbol}
    return {symbol:keys[root(symbol)] for symbol in parent}


def listing_identities(conn,symbols):
    if not symbols:
        return []
    return [discovery_snapshot(row) for row in conn.execute("""
        SELECT s.symbol,i.name,i.cik,i.isin,a.snapshot FROM unnest(%s::text[]) s(symbol)
        LEFT JOIN instrument i ON i.symbol=s.symbol
        LEFT JOIN LATERAL (
            SELECT snapshot FROM analysis WHERE symbol=s.symbol
            ORDER BY (snapshot#>>'{company,country}' IS NOT NULL) DESC,as_of DESC,created_at DESC LIMIT 1
        ) a ON true
    """,(sorted(set(symbols)),)).fetchall()]


def listing_priority(snapshot):
    m = snapshot.get("metrics") or {}
    turnover = m.get("daily_turnover_eur") or 0
    return (bool((snapshot.get("security_identity") or {}).get("common_equity_model_allowed",True)),
            bool(snapshot.get("controls",{}).get("execution_quote_available",True)),
            turnover>=500_000,log1p(max(0,turnover)),snapshot.get("as_of") or "",snapshot["symbol"])


def sector_context(snapshot,peers,available_at):
    sector = snapshot.get("research_scope",{}).get("sector_key") or snapshot.get("sector") or "UNKNOWN"
    cutoff = datetime.fromisoformat(available_at)
    rows = [s for s in peers if s.get("research_scope",{}).get("sector_key",s.get("sector"))==sector
            and s.get("controls",{}).get("balance")=="PASS"
            and not s.get("controls",{}).get("conflicting_fields")
            and not (s.get("information_audit") or {}).get("blocking")
            and s.get("controls",{}).get("fiscal_age_days") is not None
            and 0<=s["controls"]["fiscal_age_days"]<=550
            and s.get("as_of") and datetime.fromisoformat(s["as_of"])<=cutoff
            and snapshot_security(s)["common_equity_model_allowed"]]
    groups = issuer_groups(rows+[snapshot])
    by_issuer = {}
    own = groups[snapshot["symbol"]]
    for s in rows:
        group = groups[s["symbol"]]
        if group==own:
            continue
        if group not in by_issuer or listing_priority(s)>listing_priority(by_issuer[group]):
            by_issuer[group] = s
    financial = snapshot.get("research_scope",{}).get("sector_key") in {"BANKS","INSURANCE"}
    metrics = ("roe","net_margin") if financial else ("roic","fcf_margin","cfo_margin")
    ranks = {}
    for key in metrics:
        value = snapshot.get("metrics",{}).get(key)
        values = [s.get("metrics",{}).get(key) for s in by_issuer.values()]
        values = [v for v in values if v is not None and isfinite(v)]
        if value is not None and isfinite(value) and len(values)>=8:
            rank = (sum(v<value for v in values)+.5*sum(v==value for v in values))/len(values)
            ranks[key] = dict(percentile=rank,observations=len(values))
    percentile = sum(r["percentile"] for r in ranks.values())/len(ranks) if ranks else .5
    strength = min((r["observations"] for r in ranks.values()),default=0)
    shrunk = .5+(percentile-.5)*strength/(strength+20)
    return dict(version=SELECTION_VERSION,available_at=available_at,sector=sector,peer_issuers=len(by_issuer),
        metrics=ranks,quality_percentile=shrunk,score_adjustment=.04*(shrunk-.5),
        peer_analysis_ids=sorted(str(s["id"]) for s in by_issuer.values()),
        status="AVAILABLE" if ranks else "INSUFFICIENT_COMPARABLE_PEERS",
        interpretation="Comparación sectorial regularizada; ajuste heurístico máximo de dos puntos, no rentabilidad esperada")


def research_priority(snapshot):
    """Bounded research utility, independent of any purchase or return probability."""
    s=snapshot or {}
    m,c,v=s.get("metrics") or {},s.get("controls") or {},s.get("valuation") or {}
    def finite(value,default=0):
        return float(value) if value is not None and isfinite(value) else default
    potential=min(.70,max(0,finite(v.get("upside"))))/.70
    coverage=min(1,max(0,finite(c.get("coverage"))))
    liquidity=min(1,log1p(max(0,finite(m.get("daily_turnover_eur")))/500_000)/log1p(20))
    width=min(2,max(0,finite((v.get("uncertainty") or {}).get("relative_interval_width"),2)))/2
    integrity=not c.get("conflicting_fields") and not (s.get("information_audit") or {}).get("blocking")
    priority=.35*potential+.30*coverage+.20*liquidity+.15*(1-width)
    from .intelligence import information_value
    information=information_value(s)
    priority=.95*priority+.05*information["score"]
    return dict(score=round(priority if integrity else priority*.25,6),potential=potential,
        coverage=coverage,liquidity=liquidity,uncertainty_penalty=width,information_value=information,
        interpretation="Prioridad de investigación acotada; no elegibilidad ni rentabilidad esperada")


def discovery_snapshot(row):
    snapshot=dict(row.get("snapshot") or {})
    for key in ("symbol","name","cik","isin"):
        if not snapshot.get(key):
            snapshot[key]=row.get(key)
    return snapshot


def discovery_batch(items,capacity,*,pending=(),discovery_slots=None):
    """Protect holdings, reserve discovery capacity, balance sectors and block active issuers."""
    snapshots = [discovery_snapshot(r) for r in items]
    groups = issuer_groups([*snapshots,*pending])
    active = {groups[s["symbol"]] for s in pending}
    chosen = {}
    for row,s in zip(items,snapshots):
        key = groups[s["symbol"]]
        if key in active or (not row.get("held") and not snapshot_security(s)["common_equity_model_allowed"]):
            continue
        previous = chosen.get(key)
        priority = (bool(row.get("held")),-row["research_tier"],listing_priority(s),row["symbol"])
        if previous is None or priority>previous[0]:
            chosen[key] = priority,row,s
    buckets = defaultdict(list)
    for _,row,s in chosen.values():
        sector = s.get("research_scope",{}).get("sector_key") or row.get("sector") or "UNKNOWN"
        lane="HELD" if row.get("held") else "DISCOVERY" if not row.get("snapshot") else "REFRESH"
        buckets[lane].append((row,s,sector,research_priority(s)))
    selected,counts = [],Counter()
    def take(lane,limit):
        pool=buckets[lane]
        while pool and len(selected)<min(capacity,limit):
            best=min(range(len(pool)),key=lambda i:(counts[(pool[i][0].get("country"),pool[i][2])],
                pool[i][0]["research_tier"],-pool[i][3]["score"],pool[i][0].get("stage",0),pool[i][0]["symbol"]))
            row,s,sector,priority=pool.pop(best)
            selected.append(row | {"issuer_group":groups[s["symbol"]],"selection_sector":sector,
                "selection_lane":lane,"research_priority":priority})
            counts[(row.get("country"),sector)] += 1
    take("HELD",capacity)
    # A rolling backlog must retain new-issuer discovery even while older models
    # require refresh. Unused quota returns to refresh, then to discovery.
    quota=ceil(max(0,capacity-len(selected))/3) if discovery_slots is None else max(0,discovery_slots)
    take("DISCOVERY",len(selected)+quota)
    take("REFRESH",capacity)
    take("DISCOVERY",capacity)
    return selected
