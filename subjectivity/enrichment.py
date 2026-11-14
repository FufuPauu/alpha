"""Optional LLM research wired into the pipeline using user-supplied evidence."""
from subjectivity.external_agent import JsonResearchAgent


def enrich(data):
    evidence = data.get("external_research", {})
    if not evidence.get("enabled"):
        return data
    data = dict(data)
    bots = dict(data.get("bots", {}))
    notes = list(data.get("input_warnings", []))
    client = JsonResearchAgent()
    tasks = {"qualitative": "Evalúa moat, management, ESG, competencia y seguridad regulatoria en [0,1]. Devuelve scores, summary, sources, confidence y origin. Cita solo evidencia suministrada.",
             "news": "Evalúa sentimiento financiero [-1,1] de noticias. Devuelve sentiment_records con score, age_days, model_source y source. No inventes hechos ni noticias.",
             "macro_narrative": "Evalúa contexto macro del sector. Devuelve signal [-1,1], narrative, model_source y source. Usa solo evidencia suministrada."}
    for key, task in tasks.items():
        if not evidence.get(key):
            continue
        try:
            response = client.analyze(task, evidence[key])
            if key == "qualitative":
                data[key] = response
            else:
                bots[key] = response
        except Exception as exc:
            notes.append(f"Agente externo {key}: {type(exc).__name__}; no se genera evidencia de sustitución")
    data["bots"], data["input_warnings"] = bots, notes
    return data
