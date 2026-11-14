"""CLI for layer research and the preserved alpha pipeline."""
import argparse
from dataclasses import replace
import json
import logging
from pathlib import Path
import sys
from config.valuation import ValuationConfig
from data.fetcher import DataFetcher, assumptions_from_snapshot
from layers.contracts import AnalysisContext
from valuation.demo import demo_context
from valuation.input_loader import context_from_payload
from valuation.pipeline import analyze, export_analysis


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Finding Alphas · valoración compartida y análisis por capas")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--demo", action="store_true", help="Datos ilustrativos explícitos; sin descargar mercado")
    source.add_argument("--ticker")
    source.add_argument("--input", type=Path, help="Snapshot o summary JSON reproducible")
    source.add_argument("--research", action="store_true", help="Pipeline de alphas existente")
    parser.add_argument("--provider", choices=["yahoo", "synthetic"], default="yahoo")
    parser.add_argument("--erp", type=float, default=None, help="Prima de riesgo decimal; default 0.02")
    parser.add_argument("--rf", type=float, help="Rf decimal en moneda de flujos; FRED opcional para USD")
    parser.add_argument("--kd", type=float, help="Coste marginal de deuda decimal")
    parser.add_argument("--simulations", type=int, default=None)
    parser.add_argument("--exit-multiple", type=float)
    parser.add_argument("--output", type=Path, default=Path("results"))
    parser.add_argument("--bot",action="store_true",help="Opinión generativa local; requiere modelo gratuito instalado")
    parser.add_argument("--no-sec",action="store_true",help="Omitir contraste SEC")
    parser.add_argument("--cik",help="CIK explícito para contraste SEC")
    parser.add_argument("--years",type=int,choices=[5,8,10],default=8)
    parser.add_argument("--review-file",type=Path,help="Importar revisión generada por un bot externo, con identidad y citas del dossier")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    if args.research:
        from main import run_pipeline, render_summary
        render_summary(run_pipeline(provider=args.provider, output_dir=args.output))
        return
    kwargs = {}
    if args.erp is not None:
        kwargs["equity_risk_premium"] = args.erp
    if args.simulations is not None:
        kwargs["simulations"] = args.simulations
    if args.exit_multiple is not None:
        kwargs["exit_multiple"] = args.exit_multiple
    try:
        config = ValuationConfig(**kwargs)
        if args.input:
            if args.input.stat().st_size > 10_000_000:
                raise ValueError("Snapshot supera 10 MB")
            ctx = context_from_payload(json.loads(args.input.read_text(encoding="utf-8")))
            if kwargs:
                ctx.config = replace(ctx.config, **kwargs)
        elif args.ticker:
            from data.research_service import company_context
            ctx=company_context(args.ticker,config,risk_free_rate=args.rf,cost_of_debt=args.kd,verify_sec=not args.no_sec,cik=args.cik)
            ctx.assumptions=replace(ctx.assumptions,n_years=args.years)
        else:
            ctx = demo_context(config)
        result = analyze(ctx)
        if args.bot:
            from subjectivity.analyst_bot import generate_review
            logging.info("Generando opinión local con evidencias...")
            result["analyst_review"]=generate_review(result)
        if args.review_file:
            from subjectivity.review_import import attach_external_review
            result=attach_external_review(result,args.review_file)
        output = export_analysis(result, args.output)
        final = result["final"]
        print(f"Modo: {result['mode']} | {result['ticker']} | {result['currency']}")
        print(f"Rating: {final['rating']} | Target: {final.get('target_price')} | Upside: {final.get('upside')}")
        print(f"Export: {output.resolve()}")
        print("Dashboard: python launcher.py --dashboard-only")
    except (ValueError, KeyError, OSError) as exc:
        parser.exit(2, f"No se pudo completar el análisis: {exc}\n")
