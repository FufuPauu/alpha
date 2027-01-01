"""Reconcile publication evidence without assigning a fiscal close as a filing date."""

from datetime import datetime, timezone


def reconcile(years, sections, facts, stamp, digest):
    if not isinstance(facts, dict) or facts.get("basis") != "as_reported":
        return
    docs = facts.get("documents") or []
    if not isinstance(docs, list) or any(
        not isinstance(doc, dict) or type(doc.get("finDocumentId")) is not int for doc in docs
    ):
        return
    by_id = {doc["finDocumentId"]: doc for doc in docs}
    if not docs or len(by_id) != len(docs):
        return
    for i, year in enumerate(years):
        periods = [s["data"]["data"]["data"]["periods"][-1 - i] for s in sections.values()]
        ids = [set(p.get("filingIds") or []) for p in periods]
        if len(ids) != 4 or not all(ids):
            continue
        times = []
        matched = set()
        for key in sorted(set.union(*ids)):
            doc = by_id.get(key)
            if not doc or doc.get("currency") != year["currency"] or doc.get("fiscalPeriod") != "FY":
                continue
            if doc.get("knownAtBasis") not in {"accepted", "published"} or not doc.get("knownAt"):
                continue
            if (
                not isinstance(doc["knownAt"], str)
                or not isinstance(doc.get("periodEnd"), str)
                or "fiscalYear" not in doc
            ):
                continue
            at = datetime.fromisoformat(doc["knownAt"].replace("Z", "+00:00"))
            if not at.tzinfo or at > stamp or at.date().isoformat() < doc["periodEnd"]:
                raise ValueError("Fecha de publicación documental inválida o posterior a la captura")
            times.append(at.astimezone(timezone.utc))
            if doc["periodEnd"] == year["period_end"] and str(doc["fiscalYear"]) == year["fiscal_label"]:
                matched.add(key)
        # Later comparative amendments must not be backdated to the original filing.
        if len(times) != len(set.union(*ids)) or not all(group & matched for group in ids):
            continue
        known = max(times)
        year["filing_evidence"] = {
            "known_at": known.isoformat(),
            "ids": sorted(set.union(*ids)),
            "capture_sha256": digest,
        }
        year["published_on"] = max(year.get("published_on") or "", known.date().isoformat())
