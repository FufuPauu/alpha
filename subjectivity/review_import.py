"""Import an externally generated analyst review without embedding prose in code.

This records the actual author/model and evidence references. It does not make
the external interpretation statistically certified or change numerical values.
"""
from datetime import datetime,timezone
from hashlib import sha256
from pathlib import Path
import json
from subjectivity.analyst_bot import evidence_for


def attach_external_review(result:dict,path:str|Path)->dict:
    path=Path(path)
    if path.stat().st_size>200000:
        raise ValueError("Review exceeds 200kB")
    review=json.loads(path.read_text(encoding="utf-8"))
    if not review.get("model") or not review.get("reviewer"):
        raise ValueError("External review requires model and reviewer identity")
    facts=evidence_for(result)
    if not review.get("sections"):
        raise ValueError("No externally generated sections supplied")
    for section in review["sections"]:
        if not section.get("reasoning_summary") or not section.get("evidence_ids") or any(k not in facts for k in section["evidence_ids"]):
            raise ValueError("Review references missing evidence")
    review.update(status="EXTERNAL_BOT_REVIEW",generated_at=review.get("generated_at",datetime.now(timezone.utc).isoformat()),
        facts=facts,evidence_sha256=sha256(json.dumps(facts,sort_keys=True,ensure_ascii=False).encode()).hexdigest(),
        qualification="Opinión de un bot externo identificado, revisada en esta sesión. No es certificación contable ni predicción calibrada.")
    result=dict(result)
    if result.get("analyst_review"):
        result["previous_bot_draft"]=result["analyst_review"]
    result["analyst_review"]=review
    return result
