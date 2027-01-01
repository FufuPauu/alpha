"""Generate a real, current research example and a past-fill brief; never execute orders."""
from finding_alphas.runtime import configure_environment
configure_environment()

import argparse
from hashlib import sha256
import json
from pathlib import Path
from uuid import uuid4

from finding_alphas.config import ROOT,Settings
from finding_alphas.portfolio.journal import report_document
from finding_alphas.reporting.decision_report import decision_report
from finding_alphas.research.primary_evidence import collect_primary_evidence
from finding_alphas.research.valuation import ModelInputs
from finding_alphas.services import Services


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol",default="LULU")
    args=parser.parse_args()
    services=Services(Settings());services.db.pool.open(wait=True)
    try:
        row=services.db.one("SELECT snapshot FROM analysis WHERE symbol=%s ORDER BY as_of DESC LIMIT 1",(args.symbol,))
        if not row:raise ValueError("An existing researched company is required")
        evidence=collect_primary_evidence(services.db,services.providers.http,row["snapshot"])
        snapshot=services.research.analyze(str(uuid4()),args.symbol,ModelInputs(discount_mode="AUTO"))
        report=services.reports.create(snapshot,services.ledger.filters())
        output=ROOT/"output"/"pdf";output.mkdir(parents=True,exist_ok=True)
        target=output/(args.symbol+"-dossier-profesional.pdf")
        target.write_bytes(services.reports.path(snapshot["id"]).read_bytes())
        latest=services.db.one("SELECT event_id FROM trade_journal ORDER BY at DESC LIMIT 1")
        brief=output/"memoria-operacion.pdf"
        if latest:brief.write_bytes(decision_report(report_document(services.db,latest["event_id"])))
        record=dict(analysis_id=snapshot["id"],source_evidence=evidence["status"],
            documents=len(evidence["documents"]),financial_disclosures=sum(d["financial_disclosure"] for d in evidence["documents"]),
            source_failures=evidence["failures"],report=report,path=str(target.relative_to(ROOT)),
            example_event=latest["event_id"] if latest else None,
            brief_sha256=sha256(brief.read_bytes()).hexdigest() if latest else None,
            scope="New immutable research only; no paper/order/manager job invoked")
        (ROOT/"output"/"verification"/"professional-report.json").write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding="utf-8")
        print(json.dumps(record,ensure_ascii=True))
    finally:services.db.pool.close()


if __name__=="__main__":main()
