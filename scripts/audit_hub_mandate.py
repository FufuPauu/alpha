"""Read-only rehearsal with archived data. No worker, network, or SQL writes."""
from collections import Counter
from hashlib import sha256
import json

import psycopg

from finding_alphas.config import Settings
from finding_alphas.db import now
from finding_alphas.portfolio.hub_adaptive import rebalance
from finding_alphas.portfolio.hub_simulation import KEY, empty_book
from finding_alphas.research.financial_hub_pipeline import verify_capture
from finding_alphas.research.hub_online import fit
from finding_alphas.research.math_approval import review_snapshot
from finding_alphas.research.service import RESEARCH_VERSION, canonical
from finding_alphas.research.valuation import ModelInputs


def archived_fx(folder, snapshots, references):
    histories = {}
    listings = {s["reporting_currency"]:(s.get("fx") or {}).get("listing_id") for s in snapshots if s.get("fx")}
    for currency,digest in references:
        if currency not in listings or currency in histories or not listings[currency]:
            continue
        path = folder/(digest+".json")
        if not path.is_file():
            continue
        packet = json.loads(path.read_bytes())
        if not verify_capture(dict(packet,path=path,sha256=digest)):
            continue
        content = packet["raw_result"]["structuredContent"]
        data = content["data"]
        if (content["dataset"]!="get_prices.bars" or data["listingId"]!=listings[currency]
                or data.get("truncated") or data["resolution"]!="1d"):
            continue
        bars = data["bars"]
        dates = bars["t"]
        if len(dates)>=505 and dates==sorted(set(dates)) and len(dates)==len(bars["c"]):
            histories[currency] = dict(quotes=dict(zip(dates,bars["c"])),capture=path.stem)
    return histories


def main():
    settings = Settings()
    stamp = now()
    with psycopg.connect(settings.dsn,options="-c default_transaction_read_only=on") as conn:
        saved = conn.execute("SELECT value FROM app_config WHERE key=%s",(KEY,)).fetchone()
        book = saved[0] if saved else empty_book(conn.execute(
            "SELECT initial_cents FROM paper_account WHERE id=1").fetchone()[0])
        rows = conn.execute("""SELECT DISTINCT ON (snapshot #>> '{company,listing_id}') snapshot,snapshot_hash
            FROM analysis WHERE snapshot->>'version'=%s AND as_of BETWEEN now()-interval '24 hours' AND now()
            AND snapshot->'hub_parameters' IN (%s::jsonb,%s::jsonb)
            ORDER BY snapshot #>> '{company,listing_id}',as_of DESC,created_at DESC,id DESC""",
            (RESEARCH_VERSION,canonical(vars(ModelInputs())),canonical(vars(ModelInputs(discount_mode="AUTO"))))).fetchall()
        references = conn.execute("""SELECT a.snapshot->>'reporting_currency',d.document->>'fx_capture'
            FROM manager_decision d JOIN analysis a ON a.id=d.analysis_id JOIN manager_run r ON r.id=d.run_id
            WHERE d.document->>'fx_capture' IS NOT NULL AND r.at BETWEEN now()-interval '24 hours' AND now()
            GROUP BY 1,2 ORDER BY max(r.at) DESC""").fetchall()
    snapshots = [s for s,h in rows if sha256(canonical(s).encode()).hexdigest()==h and review_snapshot(s)["delivery_allowed"]]
    histories = archived_fx(settings.storage/"financial-hub"/"raw",snapshots,references)
    models = {s["id"]:fit(s) for s in snapshots if s.get("isin")}
    before = len(book["events"])
    details = rebalance(book,snapshots,models,stamp,histories)
    tests = [d["significance"] for d in details.values() if d.get("significance")]
    print(json.dumps(dict(as_of=stamp.isoformat(),reports=len(rows),approved=len(snapshots),
        archived_currencies=sorted(histories),tested=sum(t["p"] is not None for t in tests),
        passed=sum(t["passed"] for t in tests),min_adjusted=min((t["adjusted"] for t in tests
        if t["adjusted"] is not None),default=None),actions=Counter(d["action"] for d in details.values()),
        events=Counter(e["action"] for e in book["events"][before:]),deployment=book["deployment"]),indent=2))


if __name__=="__main__":
    main()
