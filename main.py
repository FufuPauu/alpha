"""Main entry point for the Finding Alphas research pipeline.

Workflow:
1. Load observed market data, or explicitly requested illustrative data
2. Validate the dataset
3. Build a causal close-based momentum factor (source is not PIT certified)
4. Attach forward returns (labels only)
5. Validate / decay
6. Cross-sectional backtest
7. Build the last-date portfolio
8. Persist artifacts and a calculation log
"""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4
from typing import Any

from alpha_generator.alpha_repository import AlphaRepository
from alpha_generator.signals import build_research_panel
from backtesting.engine import BacktestEngine
from data_engine.market_data import MarketDataClient, MarketDataRequest
from feature_factory.feature_builder import MomentumFactor
from portfolio_optimizer.optimizer import PortfolioOptimizer
from utils.calc_trace import CalcTrace
from utils.platform import ensure_directory, utc_now
from validation.alpha_decay import AlphaDecayAnalyzer


def run_pipeline(
    symbols: list[str] | None = None,
    *,
    start_date: str = "2024-01-01",
    end_date: str | None = None,
    provider: str = "yahoo",
    lookback: int = 10,
    horizon: int = 1,
    top_n: int = 2,
    cost_bps: float = 5.0,
    output_dir: str | Path | None = None,
    verbose: bool = True,
    allow_synthetic_fallback: bool = False,
) -> dict[str, Any]:
    """Execute the full research pipeline and persist the outputs."""

    tracer = CalcTrace(verbose=verbose)
    symbols = _normalize_symbols(symbols)
    _validate_pipeline_inputs(lookback=lookback, horizon=horizon, top_n=top_n, cost_bps=cost_bps)

    output_path = ensure_directory(output_dir or Path("reports") / "pipeline_run")
    timestamp = utc_now().strftime("%Y%m%d_%H%M%S")
    run_id=timestamp+"_"+uuid4().hex[:8]
    tracer.record(
        "start",
        "Pipeline de investigacion",
        symbols=symbols,
        start_date=start_date,
        end_date=end_date,
        provider=provider,
        allow_synthetic_fallback=allow_synthetic_fallback,
        lookback=lookback,
        horizon=horizon,
    )

    client = MarketDataClient()
    request = MarketDataRequest(
        symbols=tuple(symbols),
        start_date=start_date,
        end_date=end_date,
        provider=provider,
        allow_synthetic_fallback=allow_synthetic_fallback,
    )
    cleaned_frame = client.fetch(request)

    rows_per_symbol = cleaned_frame.groupby("symbol").size()
    min_rows = int(rows_per_symbol.min()) if len(rows_per_symbol) else 0
    data_source = str(cleaned_frame["data_source"].iloc[0]) if "data_source" in cleaned_frame else "unknown"
    tracer.record(
        "data",
        "Mercado cargado y limpiado",
        source=data_source,
        rows=int(len(cleaned_frame)),
        min_rows=min_rows,
        symbols=int(cleaned_frame["symbol"].nunique()) if not cleaned_frame.empty else 0,
    )

    validation = client.validator.validate(cleaned_frame)
    tracer.record(
        "validate",
        "Validacion de dataset",
        is_valid=validation.is_valid,
        errors=len(validation.errors),
        warnings=len(validation.warnings),
    )

    factor_builder = MomentumFactor(lookback=lookback)
    factor_frame = factor_builder.build(cleaned_frame)
    tracer.record(
        "factors",
        f"Momentum lookback={lookback} (solo closes <= t)",
        momentum_nan=int(factor_frame["momentum"].isna().sum()),
    )

    panel = build_research_panel(cleaned_frame, factor_frame, horizon=horizon, tracer=tracer)

    alpha_repository = AlphaRepository(root_dir=output_path)
    export_cols = [
        column
        for column in ("symbol", "timestamp", "signal", "target", "strategy_return", "return_end", "label_end", "target_horizon", "close", "momentum")
        if column in panel.columns
    ]
    alpha_path = alpha_repository.save(panel[export_cols], "alpha_candidates", version=run_id)
    tracer.record("persist", "Candidatos alpha en parquet", path=str(alpha_path))

    decay_analyzer = AlphaDecayAnalyzer()
    decay_summary = decay_analyzer.analyze(
        panel.copy(),
        lookback=lookback,
    )
    tracer.record("decay", "IC cross-sectional y curva por horizonte; sin vida media estimada", ic=decay_summary["ic"], decay_rate=decay_summary["decay_rate"])

    backtest_engine = BacktestEngine()
    backtest_result = backtest_engine.run(
        panel.copy(),
        cost_bps=cost_bps,
        tracer=tracer,
    )

    optimizer = PortfolioOptimizer()
    portfolio_weights = optimizer.optimize(
        panel.copy(),
        top_n=top_n,
        tracer=tracer,
    )

    summary: dict[str, Any] = {
        "timestamp": timestamp,
        "run_id":run_id,
        "symbols": symbols,
        "lookback": lookback,
        "horizon": horizon,
        "start_date": start_date,
        "end_date": end_date,
        "provider": provider,
        "data_source": data_source,
        "research_status":"IN_SAMPLE_BAR_RESEARCH",
        "data_assumptions":dict(cleaned_frame.attrs),
        "predictive_validation":{"status":"NOT_ESTABLISHED","reason":"No frozen external holdout, trial ledger, delisted universe or point-in-time corporate-action archive is supplied by this pipeline"},
        "rows": int(len(cleaned_frame)),
        "panel_rows": int(len(panel)),
        "validation": {
            "is_valid": validation.is_valid,
            "errors": list(validation.errors),
            "warnings": list(validation.warnings),
        },
        "decay": decay_summary,
        "backtest": {
            "sharpe": round(backtest_result.sharpe, 4) if backtest_result.sharpe is not None else None,
            "sharpe_iid": backtest_result.sharpe,
            "sharpe_hac": backtest_result.sharpe_hac,
            "annualized_return": round(backtest_result.annualized_return, 4),
            "max_drawdown": round(backtest_result.max_drawdown, 4),
            "turnover": round(backtest_result.turnover, 4),
            "ic": round(backtest_result.ic, 4) if backtest_result.ic is not None else None,
            "n_days": backtest_result.n_days,
            "daily_returns": backtest_result.daily_returns,
            "daily_dates": backtest_result.daily_dates,
            "assumptions":backtest_result.assumptions,"warnings":backtest_result.warnings,
            "per_asset_gross_pnl":backtest_result.per_asset_gross_pnl,"total_cost":backtest_result.total_cost,
            "annualized_arithmetic_return":backtest_result.annualized_arithmetic_return,
        },
        "portfolio": {
            "weights": portfolio_weights.weights,
            "expected_return": portfolio_weights.expected_return,
            "risk": portfolio_weights.risk,
            "cash_weight":portfolio_weights.cash_weight,"historical_mean_return":portfolio_weights.historical_mean_return,
            "definitions":portfolio_weights.definitions,
        },
        "artifacts": {
            "alpha_path": str(alpha_path),
            "output_dir": str(output_path),
        },
        "calc_log": tracer.as_dicts(),
    }

    summary_path = output_path / f"summary_{run_id}.json"
    summary["artifacts"]["summary_path"] = str(summary_path)
    tracer.record("done", "Pipeline terminado", elapsed_ms=tracer.elapsed_ms(), summary=str(summary_path))
    summary["calc_log"] = tracer.as_dicts()
    _write_json(summary_path, summary)
    return summary


def _normalize_symbols(symbols: list[str] | None) -> list[str]:
    cleaned = [item.strip().upper() for item in (symbols or ["AAPL", "MSFT", "NVDA", "AMZN"]) if item and item.strip()]
    unique = list(dict.fromkeys(cleaned))
    if not unique:
        raise ValueError("At least one symbol is required")
    return unique


def _validate_pipeline_inputs(*, lookback: int, horizon: int, top_n: int, cost_bps: float) -> None:
    if lookback < 2:
        raise ValueError("lookback must be >= 2")
    if horizon < 1:
        raise ValueError("horizon must be >= 1")
    if top_n < 1:
        raise ValueError("top_n must be >= 1")
    if cost_bps < 0:
        raise ValueError("cost_bps must be >= 0")


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    """Write JSON atomically so dashboards never read half-written summaries."""

    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(_jsonable(payload), indent=2), encoding="utf-8")
    tmp_path.replace(path)


def _jsonable(value: Any) -> Any:
    if hasattr(value, "to_pydatetime"):
        return value.to_pydatetime().isoformat()
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if hasattr(value, "tolist") and callable(value.tolist):
        return _jsonable(value.tolist())
    if hasattr(value, "item") and callable(value.item):
        try:
            return _jsonable(value.item())
        except Exception:
            pass
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(item) for item in value]
    if isinstance(value, float):
        if value != value or value in {float("inf"), float("-inf")}:
            return None
        return value
    return value


def render_summary(summary: dict[str, Any]) -> None:
    """Render a compact terminal report for the pipeline run."""

    print("\n===== Finding Alphas Pipeline =====")
    print(f"Run timestamp: {summary['timestamp']}")
    print(f"Symbols: {', '.join(summary['symbols'])}")
    print(f"Data source: {summary.get('data_source', 'unknown')}")
    print(f"Rows loaded: {summary.get('rows', 'n/a')}  |  panel: {summary.get('panel_rows', 'n/a')}")
    print("\nValidation")
    print(f"- Valid: {summary['validation']['is_valid']}")
    print(f"- Errors: {summary['validation']['errors'] or 'none'}")
    print(f"- Warnings: {summary['validation']['warnings'] or 'none'}")
    print("\nSignal Quality")
    fmt=lambda value:"N/D" if value is None else f"{value:.4f}"
    print(f"- IC: {fmt(summary['decay']['ic'])}")
    print(f"- Decay rate: {fmt(summary['decay']['decay_rate'])}")
    print("\nBacktest")
    print(f"- Sharpe IID: {fmt(summary['backtest']['sharpe'])}")
    print(f"- Sharpe HAC: {fmt(summary['backtest'].get('sharpe_hac'))}")
    print(f"- Annualized return: {summary['backtest']['annualized_return']:.4f}")
    print(f"- Max drawdown: {summary['backtest']['max_drawdown']:.4f}")
    print(f"- Turnover: {summary['backtest']['turnover']:.4f}")
    print(f"- Days: {summary['backtest'].get('n_days', 'n/a')}")
    print("\nPortfolio")
    print(f"- Weights: {summary['portfolio']['weights']}")
    print(f"- Expected forward return: {fmt(summary['portfolio']['expected_return'])}")
    print(f"- Trailing annual portfolio volatility: {fmt(summary['portfolio']['risk'])}")
    print("\nArtifacts")
    print(f"- Alpha parquet: {summary['artifacts']['alpha_path']}")
    print(f"- Summary JSON: {summary['artifacts'].get('summary_path', summary['artifacts']['output_dir'])}")
    print("\n--- Calculos ({} pasos) ---".format(len(summary.get("calc_log") or [])))
    for item in summary.get("calc_log") or []:
        print(f"  {item.get('step')}: {item.get('message')}")
    print()


if __name__ == "__main__":
    from valuation.cli import main as valuation_main
    valuation_main()
