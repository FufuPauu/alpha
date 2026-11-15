"""Shared layer orchestrator used by CLI, API and Streamlit."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, replace
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from uuid import uuid4
import logging
import re
import platform
from importlib.metadata import version, PackageNotFoundError
from layers import (layer_0_qualitative, layer_1_multiples, layer_2_fundamental,
                    layer_3_cost_capital, layer_4_stochastic, layer_5_advanced_quant,
                    layer_6_macro, layer_7_ml, layer_8_bonds)
from layers.contracts import AnalysisContext, LayerResult
from subjectivity.agents import run_bots
from subjectivity.enrichment import enrich
from validation.confidence_engine import aggregate
from validation.consistency_checks import check
from validation.cross_layer_nodes import validate
from valuation.engine import value_model
from valuation.models import Scenario
from valuation.serialization import jsonable, dumps, write_json

LOG = logging.getLogger(__name__)
MODULES = {0: layer_0_qualitative, 1: layer_1_multiples, 2: layer_2_fundamental,
           3: layer_3_cost_capital, 4: layer_4_stochastic, 5: layer_5_advanced_quant,
           6: layer_6_macro, 7: layer_7_ml, 8: layer_8_bonds}


def code_fingerprint():
    root = Path(__file__).resolve().parents[1]
    paths = []
    for folder in ("financial_core", "layers", "subjectivity", "valuation", "validation", "macro", "config", "data", "reports", "visualization", "dashboard", "api"):
        paths.extend((root/folder).glob("*.py"))
    digest = sha256()
    for path in sorted(paths):
        digest.update(str(path.relative_to(root)).encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def runtime_versions():
    versions = {"python": platform.python_version()}
    for package in ("numpy", "scipy", "pandas", "scikit-learn", "streamlit", "plotly", "reportlab", "yfinance", "xlsxwriter"):
        try:
            versions[package] = version(package)
        except PackageNotFoundError:
            versions[package] = "not installed"
    return versions


def analyze(context: AnalysisContext) -> dict:
    """Execute without mutating the caller; fail closed on critical accounting errors."""
    started = perf_counter()
    ctx = replace(context, assumptions=replace(context.assumptions, scenario=Scenario.BASE), results={})
    ctx.data = enrich(ctx.data)
    ctx.assumptions.erp = ctx.config.equity_risk_premium
    times = {}
    def execute(layer):
        begin = perf_counter()
        try:
            if layer in (2, 4, 6) and (3 not in ctx.results or ctx.results[3].status != "OK"):
                result = LayerResult.skipped(layer, MODULES[layer].__name__, "Falta coste de capital válido L3")
            else:
                result = MODULES[layer].run(ctx)
        except Exception as exc:
            LOG.warning("layer_error layer=%s type=%s detail=%s", layer, type(exc).__name__, str(exc))
            result = LayerResult(layer, MODULES[layer].__name__, "ERROR", warnings=[str(exc)])
        return layer, result, perf_counter()-begin
    k, result, elapsed = execute(3)
    ctx.results[k], times[str(k)] = result, elapsed
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(execute, k) for k in (0, 1, 2, 5, 7, 8)]
        for future in as_completed(futures):
            k, result, elapsed = future.result()
            ctx.results[k], times[str(k)] = result, elapsed
            LOG.info("layer_complete layer=%s status=%s seconds=%.3f", k, result.status, elapsed)
    for layer in (4, 6):
        k, result, elapsed = execute(layer)
        ctx.results[k], times[str(k)] = result, elapsed
    nodes, bots, checks = validate(ctx), run_bots(ctx), check(ctx)
    final = aggregate(ctx, nodes, bots)
    from valuation.scenarios import stress_scenarios
    stresses = stress_scenarios(ctx.assumptions, ctx.results[3].metrics["wacc"]) if "base_price" in ctx.results[2].metrics else []
    from valuation.robustness import valuation_robustness
    robustness = valuation_robustness(ctx.assumptions,ctx.results[3].metrics["wacc"]) if "base_price" in ctx.results[2].metrics else dict(status="SKIPPED",reason="Sin FCFF")
    if any(c["status"] == "FAIL" for c in checks):
        final.update(status="BLOCKED_BY_CHECKS", rating="UNRATED", target_price=None, upside=None)
    erp_comparison = {}
    for erp in sorted({ctx.config.equity_risk_premium, ctx.config.erp_reference}):
        try:
            model = replace(ctx.assumptions, erp=erp, wacc_override=None, ke_override=None)
            if "residual_income" in ctx.results[2].metrics:
                from layers.layer_2_fundamental import residual_income
                from layers.layer_3_cost_capital import capital_inputs
                f=ctx.data["fundamentals"];ke=capital_inputs(model).calculate()["ke"]
                price=residual_income(f["book_value_per_share"],f["roe"],f["payout_ratio"],ke,max(model.years(),2))["target_price"]
                erp_comparison[str(erp)]=dict(ke=ke,target_price=price,upside=price/model.market_price-1,method="Residual Income; no FCFF for financial issuers")
            else:
                res = value_model(model)
                erp_comparison[str(erp)] = dict(wacc=res.wacc, target_price=res.target_price,upside=res.target_price/model.market_price-1)
        except ValueError as exc:
            erp_comparison[str(erp)] = dict(status="INVALID", reason=str(exc))
    snapshot = jsonable(dict(assumptions=ctx.assumptions, config=ctx.config, data=ctx.data,
                            observed_at=ctx.observed_at, source=ctx.source, mode=ctx.mode, data_quality=ctx.data_quality))
    result = dict(schema_version="las-1.0", math_model_version="fcff-v4-normalized-terminal",generated_at=datetime.now(timezone.utc).isoformat(),
                  ticker=ctx.assumptions.ticker, currency=ctx.assumptions.currency, price=ctx.assumptions.market_price,
                  source=ctx.source, mode=ctx.mode, observed_at=ctx.observed_at,
                  layers={str(k): ctx.results[k] for k in sorted(ctx.results)}, nodes=nodes, bots=bots,
                  final=final, checkpoints=checks, erp_comparison=erp_comparison, snapshot=snapshot,
                  stress_scenarios=stresses, valuation_robustness=robustness,source_comparisons=ctx.data.get("source_comparisons", []),
                  diagnostics=ctx.data.get("diagnostics", {}), sources=ctx.data.get("sources", []),
                  quote_metadata=ctx.data.get("quote_metadata", {}), input_warnings=ctx.data.get("input_warnings", []),
                  reproducibility=dict(seed=ctx.config.seed, code_sha256=code_fingerprint(),
                    snapshot_sha256=sha256(dumps(snapshot).encode("utf-8")).hexdigest(), runtime_versions=runtime_versions()),
                  execution=dict(layer_seconds=times, total_seconds=perf_counter()-started),
                  limitations=["Research, sin ejecución automática de órdenes.",
                    "Las valoraciones no son predicciones calibradas ni garantizan error del 2%.",
                    "Sin datos no se ejecuta la capa; revisar estados, procedencia y cobertura."])
    from financial_core.business_quality import build_business_quality
    from financial_core.sector_policy import sector_policy
    result=jsonable(result)
    from valuation.explanation import build_valuation_explanation
    result['valuation_explanation']=build_valuation_explanation(result)
    result['business_quality']=build_business_quality(result)
    from financial_core.company_facts import build_company_facts,apply_investment_gate
    result['financial_facts']=build_company_facts(result)
    apply_investment_gate(result)
    result['sector_policy']=sector_policy(result)
    return jsonable(result)


def export_analysis(result, output_dir="results") -> Path:
    """Isolated run folder, JSON, interactive charts, 24-page PDF and Excel."""
    ticker = re.sub(r"[^A-Za-z0-9_.-]", "_", result["ticker"])[:40] or "analysis"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = Path(output_dir)/f"{ticker}_{stamp}_{uuid4().hex[:8]}"
    path.mkdir(parents=True)
    write_json(path/"summary.json", result)
    write_json(path/"validation_report.json", {"nodes": result["nodes"], "checkpoints": result["checkpoints"]})
    write_json(path/"target_price.json", result["final"])
    from visualization.layer_charts import build_charts
    charts = path/"charts"
    charts.mkdir()
    figures = build_charts(result)
    for name, fig in figures.items():
        fig.write_html(str(charts/(name+".html")), include_plotlyjs="directory")
    from reports.offline_dashboard import build_offline_dashboard
    (path/"index.html").write_text(build_offline_dashboard(result, figures, artifact_stem=ticker), encoding="utf-8")
    from reports.pdf_report import build_layer_report
    (path/f"{ticker}_full_report.pdf").write_bytes(build_layer_report(result))
    from reports.excel_report import build_layer_workbook
    (path/f"{ticker}_analysis.xlsx").write_bytes(build_layer_workbook(result))
    return path
