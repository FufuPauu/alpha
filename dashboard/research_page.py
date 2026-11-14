"""Streamlit research view for launching and inspecting alpha runs."""

from __future__ import annotations

from typing import Any

import httpx
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from main import run_pipeline


def render_research() -> None:
    st.title("Research de alphas")
    st.caption("Runner operativo para datos, senales, backtest, cartera y artefactos.")

    payload, run_mode, api_url = _sidebar_controls()

    col_run, col_latest = st.columns([1, 1])
    with col_run:
        if st.button("Ejecutar pipeline", type="primary", use_container_width=True):
            _run_pipeline(payload, run_mode=run_mode, api_url=api_url)
    with col_latest:
        if st.button("Cargar ultimo run del backend", use_container_width=True):
            _load_latest_from_api(api_url)

    summary = st.session_state.get("research_summary")
    if not summary:
        st.info("Configura los parametros y ejecuta el pipeline. Si el backend no esta levantado, usa modo Local.")
        return

    _render_summary(summary)


def _sidebar_controls() -> tuple[dict[str, Any], str, str]:
    st.sidebar.header("Runner")
    run_mode = st.sidebar.radio("Modo de ejecucion", ["Local", "API"], horizontal=True)
    api_url = st.sidebar.text_input("Backend API", value="http://127.0.0.1:8000")

    st.sidebar.divider()
    st.sidebar.header("Datos")
    symbols_text = st.sidebar.text_input("Simbolos", value="AAPL, MSFT, NVDA, AMZN")
    start_date = st.sidebar.date_input("Fecha inicio", value=pd.Timestamp("2024-01-01"))
    end_enabled = st.sidebar.checkbox("Usar fecha fin", value=False)
    end_date = st.sidebar.date_input("Fecha fin", value=pd.Timestamp.today()) if end_enabled else None
    provider = st.sidebar.selectbox("Proveedor", ["yahoo", "yfinance", "synthetic"], index=0)

    st.sidebar.divider()
    st.sidebar.header("Modelo")
    lookback = st.sidebar.slider("Lookback momentum", 2, 252, 10)
    horizon = st.sidebar.slider("Horizonte forward", 1, 60, 1)
    top_n = st.sidebar.slider("Top N cartera", 1, 25, 2)
    cost_bps = st.sidebar.slider("Coste ida-vuelta (bps)", 0.0, 100.0, 5.0, step=0.5)

    payload = {
        "symbols": _parse_symbols(symbols_text),
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat() if end_date else None,
        "provider": provider,
        "lookback": lookback,
        "horizon": horizon,
        "top_n": top_n,
        "cost_bps": cost_bps,
    }
    return payload, run_mode, api_url.rstrip("/")


def _parse_symbols(raw: str) -> list[str]:
    symbols = [item.strip().upper() for item in raw.split(",") if item.strip()]
    return list(dict.fromkeys(symbols)) or ["AAPL", "MSFT", "NVDA", "AMZN"]


def _run_pipeline(payload: dict[str, Any], *, run_mode: str, api_url: str) -> None:
    try:
        if run_mode == "API":
            with st.spinner("Ejecutando en backend..."):
                response = httpx.post(f"{api_url}/api/pipeline/run", json=payload, timeout=180.0)
                response.raise_for_status()
                summary = response.json()["result"]
        else:
            with st.spinner("Ejecutando localmente..."):
                summary = run_pipeline(**payload, verbose=False)
    except Exception as exc:  # noqa: BLE001 - surfaced to the user in the UI.
        st.error(f"No se pudo ejecutar el pipeline: {exc}")
        return

    st.session_state.research_summary = summary
    st.success(f"Run completado: {summary.get('timestamp')}")


def _load_latest_from_api(api_url: str) -> None:
    try:
        response = httpx.get(f"{api_url}/api/runs/latest", timeout=30.0)
        response.raise_for_status()
        st.session_state.research_summary = response.json()["result"]
        st.success("Ultimo run cargado desde el backend.")
    except Exception as exc:  # noqa: BLE001
        st.warning(f"No pude cargar el ultimo run: {exc}")


def _render_summary(summary: dict[str, Any]) -> None:
    if summary.get("data_source") == "synthetic":
        st.warning("DATOS ILUSTRATIVOS · Este backtest usa una serie sintética, sin observaciones reales de mercado.")
    backtest = summary.get("backtest") or {}
    decay = summary.get("decay") or {}

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Sharpe", _fmt(backtest.get("sharpe"), "{:.3f}"))
    c2.metric("Ret. anual", _fmt_pct(backtest.get("annualized_return")))
    c3.metric("Max DD", _fmt_pct(backtest.get("max_drawdown")))
    c4.metric("IC", _fmt(decay.get("ic"), "{:.3f}"))
    c5.metric("Turnover", _fmt_pct(backtest.get("turnover")))

    meta_cols = st.columns(4)
    meta_cols[0].metric("Filas", f"{summary.get('rows', 0):,}")
    meta_cols[1].metric("Panel", f"{summary.get('panel_rows', 0):,}")
    meta_cols[2].metric("Fuente", str(summary.get("data_source", "n/a")))
    meta_cols[3].metric("Dias", str(backtest.get("n_days", "n/a")))

    tab_curve, tab_portfolio, tab_log, tab_artifacts = st.tabs(["Equity", "Cartera", "Calculos", "Artefactos"])

    with tab_curve:
        _render_equity_curve(backtest)

    with tab_portfolio:
        portfolio = summary.get("portfolio") or {}
        weights = portfolio.get("weights") or {}
        if weights:
            weight_frame = pd.DataFrame(
                [{"symbol": symbol, "weight": weight} for symbol, weight in weights.items()]
            ).sort_values("weight", ascending=False)
            st.dataframe(weight_frame, use_container_width=True, hide_index=True)
        st.json({key: value for key, value in portfolio.items() if key != "weights"})

    with tab_log:
        log_rows = summary.get("calc_log") or []
        if log_rows:
            st.dataframe(pd.DataFrame(log_rows), use_container_width=True, hide_index=True)
        else:
            st.caption("Sin pasos registrados.")

    with tab_artifacts:
        st.json(
            {
                "timestamp": summary.get("timestamp"),
                "symbols": summary.get("symbols"),
                "validation": summary.get("validation"),
                "artifacts": summary.get("artifacts"),
            }
        )


def _render_equity_curve(backtest: dict[str, Any]) -> None:
    dates = backtest.get("daily_dates") or []
    returns = backtest.get("daily_returns") or []
    if not dates or not returns:
        st.info("Este run no contiene retornos diarios para graficar.")
        return

    equity = (1 + pd.Series(returns, index=pd.to_datetime(dates), dtype=float)).cumprod()
    fig = go.Figure()
    fig.add_scatter(x=equity.index, y=equity.values, name="Equity", mode="lines")
    fig.update_layout(
        height=380,
        margin=dict(l=10, r=10, t=30, b=10),
        title="Curva de equity (1 inicial)",
        yaxis_title="Equity",
        xaxis_title="Fecha",
    )
    st.plotly_chart(fig, use_container_width=True)


def _fmt(value: Any, template: str) -> str:
    try:
        return template.format(float(value))
    except Exception:
        return "n/a"


def _fmt_pct(value: Any) -> str:
    try:
        return f"{float(value):.2%}"
    except Exception:
        return "n/a"
