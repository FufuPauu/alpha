"""Visible arithmetic and machine-readable, unrounded calculation records in the PDF."""
from io import BytesIO
import json
import numpy as np
from pypdf import PdfWriter, PdfReader
from ..research.valuation import ModelInputs, value_equity
from ..research.hub_committee import positive_ev


def append_calculations(book, snapshot, review, decision):
    audit = snapshot["pre_delivery_audit"]
    models = audit["independent_models"]
    vote = audit["agent_synthesis"]
    view = snapshot["filter_trace"]
    book.page("Decisión conjunta", "Retornos de precio a 63 sesiones en moneda local", title="Modelos y riesgo")
    book.headline("Filtro de entrada")
    book.text(f"Mediana móvil de {view['window']} sesiones previas. Se sustituyen por la mediana "
              f"los retornos alejados más de {view['threshold']} escalas robustas (1,4826 × MAD). "
              f"{view['outlier_count']} de {len(view['dates'])} retornos se marcaron. El riesgo conserva los originales.")
    labels = dict(quantitative="Cuantitativo",heuristic="Heurístico",stochastic="Estocástico",
                  probabilistic="Probabilístico",neural="Red en sombra")
    book.table(["Modelo","Cálculo","Estimación"],[
        [labels[name],models[name]["result"]["formula"],f"{models[name]['result']['estimate']:.4%}"]
        for name in labels],[1,2.7,.85])
    book.headline("Agregación y control de ruido")
    book.text("Cada bloque acumula el producto de (1 + retorno diario) menos uno. "
              "La mediana de cuatro votos reduce la influencia de un modelo extremo. "
              "La dispersión MAD mide la mediana de distancias absolutas a ese consenso.")
    book.text(vote["formula"])
    book.table(["Magnitud","Resultado"],[[label,f"{vote[k]:.6%}"] for label,k in [
        ("Mediana de votos","gross"),("MAD de votos","disagreement"),("Penalización sobre retornos originales","penalty"),
        ("Coste supuesto de ida y vuelta","cost"),("EV neto","net_ev"),("EV bajo estrés","conservative_ev")]], [3,1])
    result = "positivos" if positive_ev(snapshot) else "de signo mixto o no positivos"
    book.text(f"EV neto, EV estresado y potencial fundamental {result}. El gestor usa el estrés como diagnóstico. "
              "La asignación se calcula para la cartera completa.",lead=True)
    book.page("Bloques históricos", "El último bloque termina en el último cierre completo", title="Cálculos del comité")
    x = models["quantitative"]["result"]["returns"]
    dates = view["dates"][-len(x)*63:]
    book.table(["Desde","Hasta","Original","Filtrado"],
               [[dates[i*63],dates[i*63+62],f"{a:.5%}",f"{b:.5%}"]
                for i,(a,b) in enumerate(zip(vote["raw_returns"],x))])
    p = models["probabilistic"]["result"]
    b = models["stochastic"]["result"]
    n = models["neural"]["result"]
    book.text(f"Probabilidad suavizada ({p['wins']} + 1) / ({p['n']} + 2) = {p['p']:.4%}. "
              f"Ganancia media {p['gain']:.4%}. Pérdida media {p['loss']:.4%}. "
              f"Percentil 5 de {b['draws']} remuestreos {b['p05']:.4%}. Semilla {b['seed']}.")
    book.text(f"Red neuronal por emisor. {n['examples']} ejemplos vencidos. Error cuadrático medio "
              f"{n['mse']:.7f} frente a {n['baseline']:.7f} al predecir cero. El gestor registra el peso aplicado en cada revisión.")
    if snapshot.get("external_engines"):
        book.page("Motores externos","Resultados individuales",title="Evaluación por motor")
        from .committee_report import output, pct
        book.table(["Motor","Resultado de investigación"],[[name,output(name,row,snapshot["symbol"])]
            for name,row in snapshot["external_engines"]["results"].items()],[1,4])
        book.text("Los modelos de precio usan cinco pasos. El sentimiento clasifica titulares, sin validar su veracidad. Estos resultados no entran en la media de valoración.",small=True)
        validation = snapshot.get("neural_validation",{})
        if "raw_mse" in validation:
            book.headline("Validación temporal de la red a 63 sesiones")
            book.text(f"En {validation['observations']} bloques sin solapamiento, el error cuadrático medio pasó de {validation['raw_mse']:.6f} a {validation['mse']:.6f} con calibración. "
                f"Referencias de retorno cero y media histórica de {validation['baseline_zero']:.6f} y {validation['baseline_mean']:.6f}.")
            book.text(f"Mejora respecto a la mejor referencia del {pct(validation['skill'])}. Cada ajuste utiliza solo bloques vencidos. Peso operativo del 0%.")
            from ..research.hub_neural import error_patterns
            errors = validation.get("error_patterns") or error_patterns(validation)
            book.page("Validación", "Prueba retrospectiva por cotización", title="Errores de predicción a 63 sesiones")
            from ..research.hub_committee import historical_errors
            comparison = historical_errors(snapshot["filter_trace"],validation["folds"])
            book.table(["Modelo","Raíz del error cuadrático medio"],[
                [name,pct(comparison[key])] for key,name in (("quantitative","Cuantitativo"),
                ("heuristic","Heurístico"),("stochastic","Estocástico"),("probabilistic","Probabilístico"),
                ("committee","Comité de cuatro modelos"),("zero","Retorno cero"))],[2,1.5])
            book.text(f"Los seis cálculos usan los mismos {errors['blocks']} bloques. Cada predicción usa únicamente los datos disponibles al inicio del bloque.",small=True)
            book.headline("Sesgo histórico por dirección de la señal")
            book.text(f"Pronóstico publicado a 63 sesiones {pct(errors['estimate'])}. "
                      + ("Corrección aplicada." if errors["applied"] else "La corrección sigue en evaluación."))
            book.text(f"Error típico de la señal base {pct(errors['rmse']['base'])}. "
                      f"Con ajuste candidato {pct(errors['rmse']['candidate'])}. "
                      f"Con la regla de publicación {pct(errors['rmse']['published'])}.")
            book.text("Error medio observado menos previsto por signo de la señal inicial. " + " / ".join(
                f"{label} ({errors['bias'][key]['n']} bloques) {pct(errors['bias'][key]['mean_residual'])}"
                for key,label in (("positive","Positiva o cero"),("negative","Negativa"))),small=True)
            news = snapshot["company"].get("news") or []
            if news:
                book.headline("Titulares capturados por Financial Hub")
                for row in news[:3]:
                    book.text(row["published"][:10]+"   /   "+str(row.get("outlet") or "MCP")+"   /   "+row["title"][:150],small=True)
    book.text("El archivo calculos.json adjunto a este PDF conserva el detalle diario, las comprobaciones, "
              "las simulaciones, los supuestos y los resultados sin el redondeo de las tablas.")
    trace = {}
    if snapshot.get("version") in {"research-3.4-hub","research-3.4.1-hub","research-3.5-hub","research-3.6-hub"}:
        from ..research.hub_thesis import price_model
        result = price_model(ModelInputs(**snapshot["hub_parameters"]),snapshot["macro"],snapshot["annual"],
            float(snapshot["quote"]["price"]),snapshot["financial"],snapshot["research_scope"]["sector_key"],trace)
    else:
        result = value_equity(snapshot["annual"],float(snapshot["quote"]["price"]),
                              snapshot["annual"][0]["values"]["shares_outstanding"],
                              ModelInputs(**snapshot["hub_parameters"]), financial=snapshot["financial"],
                              sector_key=snapshot["research_scope"]["sector_key"],trace=trace)
    if result!=snapshot["valuation"] or not review["delivery_allowed"]:
        raise ValueError("No se pudo reproducir la valoración.")
    draws = np.random.default_rng(b["seed"]).choice(x,(b["draws"],len(x))).mean(axis=1)
    document = {k:v for k,v in snapshot.items() if k!="financial_hub_mcp"}
    for key in ("macro_lineage","fx_lineage"):
        if key in document:
            document[key] = document[key] | dict(captures=[{k:v for k,v in row.items() if k!="path"}
                for row in document[key]["captures"]])
    document.update(captures=[{k:v for k,v in row.items() if k!="path"}
                              for row in snapshot["financial_hub_mcp"]["captures"]],
                    approval=review,decision=decision,simulation=trace,bootstrap_means=draws.tolist())
    writer = PdfWriter(clone_from=PdfReader(BytesIO(book.finish())))
    writer.add_attachment("calculos.json",json.dumps(document,ensure_ascii=False,allow_nan=False).encode())
    output = BytesIO()
    writer.write(output)
    return output.getvalue()
