"""Bounded primary-source retrieval, with conservative entity matching."""
import re
from urllib.parse import urlencode

from finding_alphas.adapters.http import SourceError


def entity_name(value):
    words = re.findall(r"[a-z0-9]+", str(value).casefold())
    suffixes = {"inc", "incorporated", "corp", "corporation", "plc", "ltd", "limited", "sa", "ag"}
    while words and words[-1] in suffixes:
        words.pop()
    return " ".join(words)


def biomedical(http, name):
    result = dict(status="PARTIAL", trials=[], labels=[], warnings=[],
                  scope="Muestra: hasta 12 ensayos y 4 etiquetas estadounidenses. No es el pipeline completo. Filiales y licencias requieren conciliación manual.")
    identity = entity_name(name)
    if not identity or len(identity) < 3:
        result["warnings"].append("Identidad demasiado ambigua para consultar fuentes biomédicas.")
        return result
    params = {"query.spons": '"'+identity+'"', "pageSize": 12, "format": "json", "sort": "LastUpdatePostDate:desc"}
    endpoint = "https://clinicaltrials.gov/api/v2/studies"
    try:
        packet = http.get("clinicaltrials", endpoint, params=params, ttl=86400)
        payload = packet.json()
        result["trials_query"] = endpoint+"?"+urlencode(params)
        result["trials_more_available"] = bool(payload.get("nextPageToken"))
        for study in payload.get("studies", []):
            p = study.get("protocolSection", {})
            sponsor = p.get("sponsorCollaboratorsModule", {}).get("leadSponsor", {}).get("name", "")
            if entity_name(sponsor) != identity:
                continue
            nct = p.get("identificationModule", {}).get("nctId", "")
            if not re.fullmatch(r"NCT\d{8}", nct):
                continue
            design, status = p.get("designModule", {}), p.get("statusModule", {})
            drugs = [dict(name=x.get("name"), description=str(x.get("description") or "")[:2400])
                     for x in p.get("armsInterventionsModule", {}).get("interventions", [])
                     if x.get("type") in {"DRUG", "BIOLOGICAL"}]
            if not drugs:
                continue
            result["trials"].append(dict(nct=nct, sponsor=sponsor,
                title=p.get("identificationModule", {}).get("briefTitle"),
                phases=design.get("phases", []), status=status.get("overallStatus"),
                conditions=p.get("conditionsModule", {}).get("conditions", []), interventions=drugs,
                primary_outcomes=p.get("outcomesModule", {}).get("primaryOutcomes", [])[:3],
                enrollment=design.get("enrollmentInfo"), completion=status.get("primaryCompletionDateStruct"),
                updated=status.get("lastUpdatePostDateStruct", {}).get("date"),
                has_results=bool(study.get("hasResults")), source="https://clinicaltrials.gov/study/"+nct,
                retrieved_at=packet.retrieved_at.isoformat()))
    except (SourceError, ValueError, TypeError, AttributeError) as exc:
        result["warnings"].append("ClinicalTrials.gov: "+str(exc)[:180])
    endpoint = "https://api.fda.gov/drug/label.json"
    params = {"search": 'openfda.manufacturer_name:"'+identity+'"', "limit": 4, "sort": "effective_time:desc"}
    try:
        packet = http.get("openfda", endpoint, params=params, ttl=86400)
        for label in packet.json().get("results", []):
            names = label.get("openfda", {})
            if identity not in {entity_name(x) for x in names.get("manufacturer_name", [])}:
                continue
            set_id = str(label.get("set_id") or "")
            if not re.fullmatch(r"[a-fA-F0-9-]{36}", set_id):
                continue
            def section(key):
                value = label.get(key) or []
                text = " ".join(value) if isinstance(value, list) else ""
                if len(text)>2800:
                    stop = text.rfind(". ",0,2700)
                    text = text[:stop+1 if stop>=1000 else 2700]+" [Extracto truncado; consultar la etiqueta íntegra.]"
                return text
            result["labels"].append(dict(brand=names.get("brand_name", []), generic=names.get("generic_name", []),
                manufacturer=names.get("manufacturer_name", []), effective=label.get("effective_time"),
                mechanism=section("mechanism_of_action"), pharmacodynamics=section("pharmacodynamics"),
                pharmacokinetics=section("pharmacokinetics"), indications=section("indications_and_usage"),
                warnings=section("boxed_warning") or section("warnings_and_cautions"),
                source="https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid="+set_id,
                retrieved_at=packet.retrieved_at.isoformat()))
    except (SourceError, ValueError, TypeError, AttributeError) as exc:
        result["warnings"].append("openFDA: "+str(exc)[:180])
    result["warnings"].append("Patrocinio no prueba propiedad económica. Una etiqueta SPL no demuestra aprobación; no atribuir ingresos, eficacia ni probabilidades de éxito sin evidencia adicional.")
    return result
