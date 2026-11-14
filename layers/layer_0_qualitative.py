"""Evidence-backed qualitative scoring; optional external model via callable."""
from layers.contracts import AnalysisContext, LayerResult
import math

DIMENSIONS = ("moat", "management", "esg", "competitive_dynamics", "regulatory_safety")


def run(ctx: AnalysisContext) -> LayerResult:
    evidence = ctx.data.get("qualitative")
    if not evidence:
        return LayerResult.skipped(0, "Cualitativo", "Faltan scores cualitativos documentados o adaptador LLM con evidencia")
    if not evidence.get("sources") or not evidence.get("summary"):
        raise ValueError("Qualitative scores require sources and a narrative justification")
    scores = {k: float(evidence["scores"][k]) for k in DIMENSIONS}
    if any(not math.isfinite(x) or not 0 <= x <= 1 for x in scores.values()):
        raise ValueError("Every qualitative dimension must be in [0,1]")
    score = sum(scores.values())/len(scores)
    return LayerResult(0, "Cualitativo", confidence=min(float(evidence.get("confidence", .4)), .8)*ctx.data_quality,
                       metrics=dict(scores=scores, qualitative_score=score, summary=evidence["summary"],
                                    sources=evidence["sources"], origin=evidence.get("origin", "analyst")),
                       methodology="Media de cinco dimensiones de evidencia; no convierte un score sin calibrar en precio")
