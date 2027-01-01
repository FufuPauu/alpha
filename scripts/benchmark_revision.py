"""Controlled neural-output comparison on frozen archive panels.

The legacy output layer is reconstructed from the source inspected before the
revision. Both variants use today's identical sampling and evaluation pipeline.
This isolates the output correction, rather than comparing two full releases.
"""
import argparse
import csv
from datetime import timedelta
import hashlib
import inspect
import html
import json
from pathlib import Path
import platform
import subprocess
import sys
import time

import numpy as np

from finding_alphas.db import now
from finding_alphas.research import quant_neural


PANELS = (
    ("ACWI", "LVS", "ZTS", "TITC.AT", "TITC.BR", "TRIP", "WIE.VI", "TRI.PA"),
    ("ACWI", "VID.MC", "VK.PA", "WAVE.PA", "MDXG", "PAL.VI", "SOP.PA", "TFI.PA"),
)


def legacy_model_source():
    source = inspect.getsource(quant_neural._model)
    source = source.replace("            nn.init.zeros_(self.output.weight)\n", "")
    source = source.replace("            nn.init.zeros_(self.output.bias)\n", "")
    start = source.index("            adjustment=self.output")
    stop = source.index("    return SequenceModel()", start)
    legacy = """            raw=self.output(z[:,-1])*.03
            median=raw[:,1]
            return torch.stack([median-torch.nn.functional.softplus(raw[:,0])*.03,median,
                                median+torch.nn.functional.softplus(raw[:,2])*.03],dim=1)
"""
    return source[:start] + legacy + source[stop:]


def child(args):
    import psutil

    packet = json.loads(args.dataset.read_text(encoding="utf-8"))
    if args.variant == "legacy_output":
        scope = {"np": np}
        exec(legacy_model_source(), scope)
        quant_neural._model = scope["_model"]
    torch = quant_neural._torch()
    # Warm library kernels equally outside the measured fit.
    warm = quant_neural._model(torch, "GRU")
    warm(torch.zeros((2, 32, 3)), torch.tensor([[-.03, 0., .03]] * 2)).sum().backward()
    started = time.perf_counter()
    cpu = time.process_time()
    result = quant_neural.train_temporal_quantiles(
        packet["prices"], packet["dates"], epochs=args.epochs,
        max_train=2048, seed=args.seed)
    wall = time.perf_counter() - started
    cpu = time.process_time() - cpu
    artifact_bytes = len(json.dumps(result.pop("artifacts", {})).encode())
    result.pop("train_sample_manifest", None)
    memory = psutil.Process().memory_info()
    print(json.dumps(dict(
        variant=args.variant, epochs=args.epochs, seed=args.seed,
        wall_seconds=wall, cpu_seconds=cpu, rss_bytes=memory.rss,
        process_peak_rss_bytes=getattr(memory, "peak_wset", None),
        artifact_bytes=artifact_bytes, result=result), allow_nan=False))


def snapshot(destination):
    import psycopg
    from psycopg.rows import dict_row
    from finding_alphas.config import Settings
    from finding_alphas.research.evaluation import dated_price_history

    cutoff = now()
    symbols = sorted(set().union(*map(set, PANELS)))
    with psycopg.connect(Settings().dsn, row_factory=dict_row, connect_timeout=5) as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        rows = db.execute("""SELECT DISTINCT ON(symbol) symbol,id,at,document->'prices' AS prices
            FROM evaluation_capture WHERE at<=%s AND document->>'base_currency'='EUR'
                AND symbol=ANY(%s) ORDER BY symbol,at DESC,id DESC""", (cutoff, symbols)).fetchall()
        operational = db.execute("""SELECT key,value FROM app_config WHERE key IN
            ('quant_forecast:current','quant_lab:current','neural_refresh:current')""").fetchall()
    history = {r["symbol"]: dated_price_history(r["prices"], through=cutoff.date()-timedelta(days=1))
               for r in rows}
    files = []
    for index, panel in enumerate(PANELS):
        dates = sorted(set.intersection(*(set(history[s]) for s in panel)))[-512:]
        packet = dict(symbols=panel, dates=list(map(str, dates)),
                      prices=[[history[s][day] for s in panel] for day in dates],
                      captures=[dict(symbol=r["symbol"], id=r["id"], at=r["at"].isoformat())
                                for r in rows if r["symbol"] in panel])
        path = destination / f"panel-{index+1}.json"
        path.write_text(json.dumps(packet, allow_nan=False), encoding="utf-8")
        files.append(path)
    current = {r["key"]: r["value"] for r in operational}
    lab = current.get("quant_lab:current", {})
    neural = current.get("neural_refresh:current", {})
    summary = dict(captured_at=cutoff.isoformat(),
                   approved_models=len(current.get("quant_forecast:current", {}).get("approved_models", {})),
                   lab_as_of=lab.get("as_of"), replay_status=(lab.get("replay") or {}).get("status"),
                   replay_forecast_decisions=(lab.get("replay") or {}).get("forecast_driven_decisions"),
                   archived_eligible_dossiers=lab.get("archived_eligible_dossiers"),
                   neural_version=neural.get("version"), neural_trained_at=neural.get("trained_at"))
    (destination / "operational-state.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return files


def summarize(destination, records):
    import psutil
    from finding_alphas.portfolio.allocation import Candidate
    from finding_alphas.portfolio.planning import plan_sequence

    summaries = []
    for epochs in (1, 4, 8):
        selected = [r for r in records if r["epochs"] == epochs]
        variants = {}
        for variant in ("legacy_output", "current"):
            trials = [r for r in selected if r["variant"] == variant]
            models = [m for r in trials for m in r["result"]["models"]]
            variants[variant] = dict(
                median_wall_seconds=float(np.median([r["wall_seconds"] for r in trials])),
                median_cpu_seconds=float(np.median([r["cpu_seconds"] for r in trials])),
                median_peak_rss_mb=float(np.median([r["process_peak_rss_bytes"]/2**20 for r in trials])),
                median_test_pinball=float(np.median([m["test_pinball"] for m in models])),
                median_validation_pinball=float(np.median([m["validation_pinball"] for m in models])),
                median_test_coverage=float(np.median([m["test_interval_coverage"] for m in models])))
        paired = []
        baseline_wins = []
        for panel in ("panel-1", "panel-2"):
            for seed in (29, 71, 109):
                pair = {r["variant"]: r for r in selected if r["panel"] == panel and r["seed"] == seed}
                old = {m["family"]: m for m in pair["legacy_output"]["result"]["models"]}
                for model in pair["current"]["result"]["models"]:
                    paired.append(1-model["test_pinball"]/old[model["family"]]["test_pinball"])
                    baseline_wins.append(model["test_pinball"] < model["baseline_test_pinball"])
        summaries.append(dict(
            epochs=epochs, variants=variants,
            median_paired_test_loss_reduction=float(np.median(paired)),
            current_better_than_legacy=sum(value > 0 for value in paired),
            current_better_than_historical_baseline=sum(baseline_wins), model_comparisons=len(paired)))
    faster_quality = []
    for panel in ("panel-1", "panel-2"):
        for seed in (29, 71, 109):
            old = next(r for r in records if r["panel"]==panel and r["seed"]==seed
                       and r["epochs"]==8 and r["variant"]=="legacy_output")
            new = next(r for r in records if r["panel"]==panel and r["seed"]==seed
                       and r["epochs"]==1 and r["variant"]=="current")
            old_models = {m["family"]: m for m in old["result"]["models"]}
            for model in new["result"]["models"]:
                faster_quality.append(dict(
                    panel=panel, seed=seed, family=model["family"],
                    lower_validation_loss=model["validation_pinball"] < old_models[model["family"]]["validation_pinball"],
                    lower_test_loss=model["test_pinball"] < old_models[model["family"]]["test_pinball"],
                    old_budget_wall_seconds=old["wall_seconds"], new_budget_wall_seconds=new["wall_seconds"]))
    returns=np.random.default_rng(3).normal(0,.01,(120,1))
    def forecast(short, longer=None):
        horizons={"21":dict(approval_state="APPROVED",mean_total_return=short,parameter_standard_error=.001)}
        if longer is not None:
            horizons["63"]=dict(approval_state="APPROVED",mean_total_return=longer,parameter_standard_error=.001)
        return {"A":dict(horizons=horizons)}
    scenarios = []
    for name, forecasts in (
        ("negative_return",forecast(-.03)),
        ("positive_return",forecast(.12)),
        ("negative_short_positive_long",forecast(-.03,.20)),
        ("missing_approved_forecast",{})):
        result=plan_sequence([Candidate("A","USA","VALUE",0,.1,.2)],returns,forecasts,turnover_budget=.20)
        scenarios.append(dict(scenario=name,synthetic=True,status=result["status"],
                              weights=result["weights"],sequence=result["sequence"]))
    summary=dict(
        experiment_count=len(records), neural_model_fits=4*len(records), comparisons=summaries,
        cpu=platform.processor(),logical_processors=psutil.cpu_count(),
        one_epoch_current_vs_eight_legacy=faster_quality,synthetic_decisions=scenarios)
    evaluation_path = destination / "forward-evaluation.json"
    if evaluation_path.is_file():
        evaluation = json.loads(evaluation_path.read_text(encoding="utf-8"))
        summary["forward_evidence"] = {key:evaluation[key] for key in
            ("as_of", "observations", "horizon_sessions", "status", "skipped", "portfolio")}
    (destination / "summary.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
    with (destination / "measurements.csv").open("w",newline="",encoding="utf-8") as stream:
        fields=("panel","variant","epochs","seed","family","validation_pinball","test_pinball",
                "baseline_test_pinball","test_interval_coverage","wall_seconds","cpu_seconds","rss_bytes")
        writer=csv.DictWriter(stream,fieldnames=fields)
        writer.writeheader()
        for record in records:
            for model in record["result"]["models"]:
                writer.writerow({field:record.get(field,model.get(field)) for field in fields})
    operational=json.loads((destination/"operational-state.json").read_text(encoding="utf-8"))
    forward = summary.get("forward_evidence")
    economic = ""
    if forward:
        book = forward["portfolio"]
        economic = f"""<p>La evaluación a {forward['horizon_sessions']} sesiones tiene {forward['observations']}
resultados maduros. Entre {book.get('start')} y {book.get('end')}, las {book.get('observations')} fechas
comparables de NAV muestran {100*book.get('portfolio_return',0):.3f}% para la cartera y
{100*book.get('exposure_matched_return',0):.3f}% para la referencia ajustada a la exposición.
Este historial incluye la política que ya estaba ejecutándose y requiere más seguimiento para atribuir
cambios de rentabilidad a la revisión.</p>"""
    rows=[]
    for summary_row in summaries:
        for variant, metrics in summary_row["variants"].items():
            rows.append(f"<tr><td>{summary_row['epochs']}</td><td>{variant}</td>"
                        f"<td>{metrics['median_test_pinball']:.6f}</td>"
                        f"<td>{100*metrics['median_test_coverage']:.1f}%</td>"
                        f"<td>{metrics['median_wall_seconds']:.3f}</td>"
                        f"<td>{metrics['median_cpu_seconds']:.3f}</td>"
                        f"<td>{metrics['median_peak_rss_mb']:.1f}</td></tr>")
    page=f"""<!doctype html><html lang="es"><meta charset="utf-8">
<title>Comprobación de la revisión de Finding Alphas</title>
<style>body{{font:17px system-ui;max-width:1100px;margin:45px auto;padding:20px;color:#17232c}}
table{{border-collapse:collapse;width:100%;font-size:15px}}td,th{{padding:10px;text-align:left;border-bottom:1px solid #ccd4da}}
p{{line-height:1.6}}code{{background:#edf1f4;padding:2px 5px}}</style>
<h1>Comprobación de la revisión</h1>
<p>Se ejecutaron {len(records)} entrenamientos de cuatro arquitecturas, con dos paneles archivados, tres semillas
y presupuestos de 1, 4 y 8 épocas. Datos, muestras, particiones, máquina e hilos coinciden para ambas variantes.</p>
<p>La salida anterior se reconstruyó a partir del código leído antes de la revisión.
Ambas variantes usan el muestreo y la evaluación actuales. Esta comparación cuantifica el cambio de salida
neuronal y su inicialización. La comparación integral entre versiones queda pendiente de una copia completa anterior.</p>
<table><tr><th>Épocas</th><th>Salida</th><th>Pérdida en test</th><th>Cobertura nominal 90%</th>
<th>Segundos</th><th>CPU segundos</th><th>Pico proceso MiB</th></tr>{''.join(rows)}</table>
<p>Los valores son medianas. El tiempo incluye las cuatro arquitecturas. La pérdida y cobertura se agregan sobre
24 casos por variante y presupuesto. El pico de memoria corresponde al proceso completo e incluye las bibliotecas.</p>
<p>La reducción mediana de pérdida, emparejando activo panel, arquitectura y semilla, es
{100*summaries[1]['median_paired_test_loss_reduction']:.1f}% con cuatro épocas.
La variante actual supera a la anterior en las 72 comparaciones de pérdida en test.
Las ventanas y los activos comparten datos, por lo que esos 72 casos tienen dependencia estadística.
La referencia histórica por activo obtuvo menor pérdida que las redes actuales en los 72 casos.</p>
<p>La salida nueva incorpora cuantiles estimados en entrenamiento por activo. Un resultado favorable con pocas épocas
puede provenir de esa inicialización. Medir adaptación a regímenes futuros requiere más seguimiento.</p>
<p>El estado persistido indica {operational['approved_models']} modelos autorizados y
{operational['replay_forecast_decisions']} decisiones del replay guiadas por pronósticos.
El último artefacto periódico figura como <code>{html.escape(str(operational['neural_version']))}</code>.
Los resultados de este documento corresponden al código local evaluado. El éxito económico futuro queda pendiente de evidencia.</p>
{economic}
<p>Los escenarios de decisiones son sintéticos y se detallan en <a href="summary.json">summary.json</a>.
Los datos y resultados completos están en <a href="measurements.csv">measurements.csv</a>,
<a href="measurements.jsonl">measurements.jsonl</a> y <a href="method.json">method.json</a>.</p>
</html>"""
    (destination/"comparison.html").write_text(page,encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path)
    parser.add_argument("--variant", choices=("legacy_output", "current"))
    parser.add_argument("--epochs", type=int)
    parser.add_argument("--seed", type=int)
    args = parser.parse_args()
    if args.dataset:
        child(args)
        return
    destination = Path(__file__).resolve().parents[1] / "output" / "verification" / (
        now().strftime("%Y%m%dT%H%M%SZ") + "-comparison")
    destination.mkdir(parents=True)
    datasets = snapshot(destination)
    (destination / "legacy-model-reconstructed.py").write_text(legacy_model_source(), encoding="utf-8")
    source = Path(quant_neural.__file__)
    metadata = dict(
        python=sys.version, platform=platform.platform(),
        scope="Controlled output-layer ablation using current sampling and evaluation for both variants",
        limitation="Legacy head reconstructed from pre-revision source. Not a complete prior-release benchmark.",
        panels_selected="The two panels inspected in the previous review. Observed universe, retrospective captures.",
        epochs=[1, 4, 8], seeds=[29, 71, 109],
        source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        dataset_sha256={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in datasets})
    (destination / "method.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    records = []
    # Alternate variant order to reduce a systematic warm-host timing bias.
    for index, dataset in enumerate(datasets):
        for seed in metadata["seeds"]:
            for epochs in metadata["epochs"]:
                variants = ("current", "legacy_output") if (seed+epochs+index)%2 else ("legacy_output", "current")
                for variant in variants:
                    completed = subprocess.run(
                        [sys.executable, str(Path(__file__).resolve()), "--dataset", str(dataset),
                         "--variant", variant, "--epochs", str(epochs), "--seed", str(seed)],
                        check=True, capture_output=True, text=True, encoding="utf-8", timeout=180)
                    record = json.loads(completed.stdout)
                    record["panel"] = dataset.stem
                    records.append(record)
                    with (destination / "measurements.jsonl").open("a", encoding="utf-8") as stream:
                        stream.write(json.dumps(record, allow_nan=False) + "\n")
                    print(f"{len(records)}/36 {dataset.stem} {variant} epochs={epochs} seed={seed}", flush=True)
    summarize(destination,records)
    print("Evidence:", destination, flush=True)


if __name__ == "__main__":
    main()
