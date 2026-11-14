"""Distinguish a finished job from a usable, fully described valuation.

Coverage is availability of evidence and methods. It is not a probability of a
correct recommendation, and a skipped optional layer is not an arithmetic error.
"""
import math


def coverage_summary(result):
    layers=result.get("layers",{})
    rows=[]
    for number in range(9):
        layer=layers.get(str(number),{})
        status=layer.get("status","SKIPPED")
        reasons=layer.get("warnings") or []
        rows.append(dict(layer=number,name=layer.get("name",f"Capa {number}"),status=status,
                         reason="; ".join(str(r) for r in reasons),has_value=layer.get("target_price") is not None))
    checks=result.get("checkpoints",[])
    failed=[c.get("check","Control") for c in checks if c.get("status")=="FAIL"]
    data=result.get("data") or result.get("snapshot",{}).get("data",{})
    quote_status=data.get("quote_quality",{}).get("status","UNSPECIFIED")
    sources=result.get("sources") or data.get("sources",[])
    missing=[]
    for source in sources:
        if source.get("status") in {"UNAVAILABLE","ERROR","STALE","SCHEMA_CHANGED","SCHEMA_CHANGED_OR_UNAVAILABLE","SCHEMA_CHANGED_OR_INVALID","INVALID_DATA","SCHEMA_CHANGED_OR_MISSING"}:
            missing.append(dict(id=source.get("id","SOURCE"),status=source["status"],reason=source.get("reason","")))
    final=result.get("final",{})
    target=final.get("target_price")
    target_ok=isinstance(target,(int,float)) and not isinstance(target,bool) and math.isfinite(target) and target>=0
    core_ok=all(layers.get(str(k),{}).get("status")=="OK" for k in (2,3))
    core_missing=[f"L{k}: "+layers.get(str(k),{}).get("status","SKIPPED") for k in (2,3) if layers.get(str(k),{}).get("status")!="OK"]
    calculated=sum(r["status"]=="OK" for r in rows)
    if failed or final.get("status")=="BLOCKED_BY_CHECKS":
        state="BLOCKED";status="BLOCKED"
        summary="Valoración bloqueada por controles: "+", ".join(failed or ["revisión matemática"])
    elif not core_ok or not target_ok:
        state="INCOMPLETE";status="PARTIAL"
        summary="Datos disponibles; falta una valoración fundamental y coste de capital válidos. "+"; ".join(core_missing)
    elif quote_status in {"STALE","INVALID","UNVERIFIED_TIME"}:
        state="INCOMPLETE";status="PARTIAL"
        summary="Modelo calculado; la cotización no permite emitir un upside actualizado: "+quote_status
    else:
        has_gaps=calculated<9 or bool(missing)
        state="CORE_CALCULATED_WITH_GAPS" if has_gaps else "CORE_CALCULATED"
        status="COMPLETE"
        summary=f"Modelo fundamental y coste de capital calculados. {calculated}/9 capas con datos utilizables."
    return dict(status=state,analysis_status=status,calculated_layers=calculated,total_layers=9,
                layers=rows,missing_sources=missing,quote_status=quote_status,failed_checks=failed,
                summary=summary,definition="Cobertura de datos y métodos; no probabilidad de acertar ni validación de los datos del emisor")


def apply_coverage(result):
    """Operate on the new result before it is persisted, never on a saved file."""
    coverage=coverage_summary(result)
    result["coverage"]=coverage
    result["status"]=coverage["analysis_status"]
    if result["status"]!="COMPLETE":
        result["reason"]=coverage["summary"]
        old=dict(result.get("final",{}))
        result["diagnostic_final"]=old
        result["final"]=dict(old,status="BLOCKED_BY_CHECKS" if result["status"]=="BLOCKED" else "INCOMPLETE_ANALYSIS",
            rating="UNRATED",target_price=None,upside=None,actionable=False,decision_status="REVIEW_REQUIRED")
    return result
