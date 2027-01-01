"""Rebuild verified reports and quantitative audit artifacts from the frozen evidence file."""

from argparse import ArgumentParser
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
from importlib.metadata import version
import json
import logging
from pathlib import Path
import re
from time import perf_counter

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from audit_analysis import (BLOCK, BOOTSTRAPS, Checks, SEED, annual_checks, descriptive,
                            distribution_fits, financial_extensions, hypothesis_tests, issuer_inputs,
                            legacy_risk, pairs_and_models, portfolio_experiment, valuation_checks)
from finding_alphas.adapters.providers import completed_chart_bar
from finding_alphas.reporting.dossier import dossier, fmt, million, pct
from finding_alphas.reporting.exports import excel
from finding_alphas.research.risk import compare_returns, daily_returns, market_signals, metrics
from finding_alphas.research.valuation import ModelInputs, analytics, value_equity


LOGGER = logging.getLogger(__name__)
SYMBOLS = ("AAPL", "MSFT", "ITX.MC")
ROOT = Path(__file__).resolve().parents[1]
DEPENDENCIES = ("numpy","scipy","pandas","statsmodels","matplotlib","psycopg","pymupdf","requests","reportlab","xlsxwriter")


def csv_frame(data: pd.DataFrame, file: Path) -> None:
    """Export a clean spreadsheet-friendly UTF-8 CSV without filling missing observations."""
    data.to_csv(file, encoding="utf-8-sig", index=False, date_format="%Y-%m-%d", na_rep="")


def chart_rows(raw: list[dict], cutoff: datetime, metadata: dict | None = None) -> list[dict]:
    """Read source timestamps in UTC and optionally require that the daily bars were final."""
    output = []
    for row in raw:
        stamp = datetime.fromisoformat(row["at"]).astimezone(timezone.utc)
        if stamp <= cutoff and (metadata is None or completed_chart_bar(int(stamp.timestamp()),metadata,cutoff)):
            output.append(row | {"at":stamp})
    return output


def build_snapshot(symbol: str, evidence: dict, checks: Checks) -> tuple[dict, dict, list[dict], list[dict]]:
    """Reproduce the archived model and rebuild with confirmed closes without DB writes."""
    original = evidence["dossiers"][symbol]
    snapshot = original["snapshot"]
    cut = datetime.fromisoformat(snapshot["as_of"])
    benchmark = snapshot["benchmark"]["symbol"]
    vendor = evidence["charts"][symbol]
    ref = evidence["charts"][benchmark]
    vendor_cut = datetime.fromisoformat(vendor["retrieved_at"])
    reference_cut = datetime.fromisoformat(ref["retrieved_at"])
    archived_rows = chart_rows(original["prices"],cut)
    archive_vendor = chart_rows(vendor["prices"],cut)
    assert archived_rows == archive_vendor, f"Parquet y respuesta histórica difieren en {symbol}."
    historical_reference = chart_rows(ref["prices"],cut)
    prices = chart_rows(original["prices"],min(cut,vendor_cut),vendor["meta"])
    reference = chart_rows(ref["prices"],min(cut,reference_cut),ref["meta"])
    old_returns = daily_returns(archived_rows)
    old_benchmark_returns = daily_returns(historical_reference)
    old_risk = legacy_risk(np.array(list(old_returns.values())))
    old_pair = compare_returns(old_returns,old_benchmark_returns)
    original_risk = snapshot["risks"]
    for key, computed in old_risk.items():
        if not np.isclose(computed,original_risk[key],rtol=1e-12,atol=1e-12):
            raise ValueError(f"Riesgo previo difiere para {symbol}: {key}")
    for field in ("beta","active_volatility","covariance","correlation","observations"):
        np.testing.assert_allclose(old_pair[field], snapshot["benchmark"][field], rtol=1e-12, atol=1e-12)
    target = deepcopy(snapshot)
    target["version"] = "research-2.2 · auditoría"
    target["market_series"]["completed_sessions_only"] = True
    returns = daily_returns(prices)
    target["risks"] = metrics(returns.values())
    signals = market_signals(prices)
    target["signals"] = signals
    target["benchmark"].update(compare_returns(returns,daily_returns(reference)))
    scale = 100 if target["market_series"]["currency"] in {"GBp","GBX","ZAc","ILA"} else 1
    target["sparkline"] = [dict(date=row["at"].date().isoformat(),close=row["close"]/scale,volume=row["volume"])
                          for row in prices[-125:]]
    old_model = snapshot["valuation"]["assumptions"]
    model = ModelInputs(**{name:old_model[name] for name in ("discount_rate","terminal_growth","years","seed")})
    price = float(snapshot["quote"]["price"])
    assert snapshot["quote"]["currency"] == snapshot["reporting_currency"]
    valuation_started = perf_counter()
    target["valuation"] = value_equity(snapshot["annual"], price, old_model["shares"], model, financial=snapshot["financial"])
    dcf_seconds = perf_counter()-valuation_started
    np.testing.assert_allclose(target["valuation"]["price"],snapshot["valuation"]["price"],rtol=1e-12)
    market_cap = price*old_model["shares"]
    to_eur = float(snapshot["fx"]["eur_per_unit"])
    expected = analytics(snapshot["annual"],market_cap)
    for key,value in expected.items():
        original_value = snapshot["metrics"].get(key)
        if value is None or original_value is None:
            assert value is original_value, f"Cobertura cambia para {symbol}: {key}"
        else:
            np.testing.assert_allclose(value,original_value,rtol=1e-12,atol=1e-12)
    target["metrics"]["average_daily_volume_20d"] = (sum(row["volume"] for row in prices[-20:])/20
        if len(prices)>=20 and all(row["volume"] is not None for row in prices[-20:]) else None)
    volume = target["metrics"]["average_daily_volume_20d"]
    target["metrics"]["daily_turnover_eur"] = volume*price*to_eur if volume is not None else None
    checks.add(symbol,"pp. 1 y 13","capitalización",snapshot["metrics"]["market_cap_eur"],
              (market_cap*to_eur, float(Decimal(snapshot["quote"]["price"])*Decimal(old_model["shares"])
              *Decimal(snapshot["fx"]["eur_per_unit"])), old_model["shares"]*(to_eur*price)))
    price_model = snapshot["valuation"]["price"]
    checks.add(symbol,"p. 1","potencial",snapshot["valuation"]["upside"],
               (price_model/price-1,(price_model-price)/price,float(Decimal(str(price_model))/Decimal(str(price))-1)))
    checks.add(symbol,"pp. 1 y 21","margen de seguridad",snapshot["metrics"]["margin_of_safety"],
               (1-price/price_model,(price_model-price)/price_model,float(1-Decimal(str(price))/Decimal(str(price_model)))))
    # Monte Carlo legacy uses the exact original draws, even though the current model now applies a floor.
    uncertainty = snapshot["valuation"]["uncertainty"]
    from finding_alphas.research.valuation import DCF_SHOCK_SD
    rng = np.random.default_rng(old_model["seed"])
    draws = rng.normal(tuple(old_model[key] for key in ("growth","operating_margin","discount_rate","terminal_growth")),
                       DCF_SHOCK_SD,(old_model["simulations"],4))
    g,m,r,tg = draws.T
    g,m,r,tg = draws[(r>.015)&(r-tg>=.01)&(g>-.8)].T
    t = np.arange(1,old_model["years"]+1)
    sales = snapshot["annual"][0]["values"]["revenue"]
    pv = sales*(1+g[:,None])**t*(m[:,None]*(1-old_model["tax_rate"])-old_model["net_reinvestment_ratio"])/(1+r[:,None])**t
    simulated = (pv.sum(axis=1)+pv[:,-1]*(1+tg)/(r-tg)-old_model["net_debt"])/old_model["shares"]
    assert len(simulated) == uncertainty["accepted"]
    np.testing.assert_allclose(np.quantile(simulated,[.10,.50,.90]),[uncertainty[key] for key in ("p10","p50","p90")])
    np.testing.assert_allclose((simulated<price).mean(),uncertainty["below_market"])
    latest = vendor["meta"]["currentTradingPeriod"]["regular"]["end"]
    audit = {"archived_id":snapshot["id"],"pdf_sha256":original["pdf"]["sha256"],"captured":snapshot["as_of"],
             "benchmark":benchmark,"observations_original":len(old_returns),"observations_corrected":len(returns),
             "bars_excluded":len(archived_rows)-len(prices), "last_regular_close_utc":datetime.fromtimestamp(latest,timezone.utc).isoformat(),
             "price":price_model,"quote":price,"currency":snapshot["reporting_currency"],"old_risk":original_risk,
             "risk":target["risks"],"old_benchmark":snapshot["benchmark"],"new_benchmark":target["benchmark"],
             "snapshot_sha256":original["snapshot_sha256"],"parquet_sha256":original["parquet_sha256"],
             "old_mc":uncertainty,"new_mc":target["valuation"]["uncertainty"],"old_signals":snapshot["signals"],
             "new_signals":target["signals"],"source_sessions":{"first":prices[0]["at"].date().isoformat(),
             "last":prices[-1]["at"].date().isoformat()},"dcf_seconds":dcf_seconds}
    return target,audit,prices,reference


def read_pdf_checks(checks: Checks, symbol: str, source: dict) -> None:
    """Match headline and risk values back to the printed sections and rounding units."""
    pdf,snapshot = source["pdf"],source["snapshot"]
    pages = {page["page"]:page["text"] for page in pdf["pages"]}
    values = snapshot["valuation"]
    currency = snapshot["reporting_currency"]
    matrices = {1:{"Último precio observado":fmt(float(snapshot["quote"]["price"]))+" "+snapshot["quote"]["currency"],
                   "Precio de modelo":fmt(values["price"])+" "+currency,"Potencial":pct(values["upside"]),
                   "Margen de seguridad":pct(snapshot["metrics"]["margin_of_safety"]),
                   "Capitalización":million(snapshot["metrics"]["market_cap_eur"])+" M EUR"},
                17:{"P10":fmt(values["uncertainty"]["p10"])+" "+currency,"Mediana":fmt(values["uncertainty"]["p50"])+" "+currency,
                    "P90":fmt(values["uncertainty"]["p90"])+" "+currency,"Muestras aceptadas":fmt(values["uncertainty"]["accepted"],0)},
                19:{"Observaciones":fmt(snapshot["risks"]["observations"],0),"Volatilidad":pct(snapshot["risks"]["annualized_volatility"]),
                    "VaR diario":pct(snapshot["risks"]["var"]),"Expected shortfall":pct(snapshot["risks"]["expected_shortfall"]),
                    "Caída máxima":pct(snapshot["risks"]["max_drawdown"]),"Retorno anualizado":pct(snapshot["risks"]["annualized_return"])}}
    for page,fields in matrices.items():
        rows = pages[page].splitlines()
        for label,value in fields.items():
            found = rows[rows.index(label)+1]
            checks.add(symbol,f"p. {page}",label,found,(value,value,value),displayed=found,unit="según la tabla")
    projection_rows = pages[15].splitlines()
    position = projection_rows.index("Valor presente") + 1
    for item in values["projections"]:
        assert projection_rows[position] == str(item["year"])
        for key, actual in zip(("revenue","fcff","present_value"),projection_rows[position+1:position+4]):
            value = million(item[key])
            checks.add(symbol,f"p. 15 · año {item['year']}",key,actual,(value,)*3,displayed=actual,unit="M "+currency)
        position += 4
    bridge_rows = pages[16].splitlines()
    for name,item in values["scenarios"].items():
        offset = bridge_rows.index(name)+1
        for key, formatting, actual in zip(("ev","equity","price","terminal_share"),(million,million,fmt,pct),
                                           bridge_rows[offset:offset+4]):
            expected = formatting(item[key])
            checks.add(symbol,f"p. 16 · {name}",key,actual,(expected,)*3,displayed=actual,unit="según la tabla")
    sensitivity = values["sensitivity"]
    tuning_start = bridge_rows.index("Descuento / g")+4
    for index in range(0,len(sensitivity),3):
        assert bridge_rows[tuning_start] == pct(sensitivity[index]["discount_rate"])
        for item, actual in zip(sensitivity[index:index+3],bridge_rows[tuning_start+1:tuning_start+4]):
            expected = fmt(item["price"])
            checks.add(symbol,"p. 16 · matriz","valor por acción",actual,(expected,)*3,displayed=actual,unit=currency)
        tuning_start += 4
    for page,text in pages.items():
        assert re.search(rf"\b{page:02}  /  25\b",text), (symbol,page)
    assert snapshot["id"] in pages[25] and snapshot["history_ref"] in pages[25]


def charts(target: Path, fiscal: pd.DataFrame, market: pd.DataFrame, models: dict, statistics: dict) -> None:
    """Save publication-ready plots showing the principal accounting and market diagnostics."""
    plt.rcParams.update({"font.family":"DejaVu Sans","axes.spines.top":False,"axes.spines.right":False,
                         "axes.titleweight":"bold","axes.labelcolor":"#243c54","text.color":"#21374d",
                         "axes.titlecolor":"#182d45","axes.grid":True,"grid.alpha":.17,"savefig.facecolor":"white"})
    palette = ("#176e65","#1260a3","#b44631")
    fig, ax = plt.subplots(2,2,figsize=(12,8),layout="constrained")
    last = fiscal.iloc[-8:]
    for key,label,color in zip(("revenue","revenue_real_2026_usd"),("Nominal","USD de septiembre de 2026"),palette):
        ax[0,0].plot(last.index.year,last[key]/1e9,marker="o",color=color,label=label)
    ax[0,0].set(title="Ingresos por ejercicio",ylabel="Miles de millones USD")
    ax[0,0].legend(frameon=False)
    aapl = market["AAPL"]
    ax[0,1].plot(aapl.index,aapl*100,color=palette[0],linewidth=.8)
    out = aapl.index.isin(pd.to_datetime(statistics["outliers_3sd"]))
    ax[0,1].scatter(aapl.index[out],aapl[out]*100,color=palette[2],s=16,label="Más de 3σ")
    ax[0,1].set(title="Retorno diario y valores atípicos",ylabel="Retorno (%)")
    ax[0,1].legend(frameon=False)
    ax[1,0].hist(np.array(models["residuals"])*100,bins="fd",color=palette[1],edgecolor="white")
    ax[1,0].set(title="Residuos de la regresión con SPY y MSFT",xlabel="Residuo (pp)",ylabel="Sesiones")
    forecast = models["forecast"]["models"]["SARIMA"]
    recent = aapl.iloc[-models["forecast"]["holdout"]:]
    band = np.asarray(forecast["intervals"]["95"])*100
    ax[1,1].fill_between(recent.index,band[:,0],band[:,1],color=palette[1],alpha=.16,label="Intervalo predictivo 95 %")
    ax[1,1].plot(recent.index,recent*100,color=palette[0],lw=.9,label="Observado")
    ax[1,1].plot(recent.index,np.array(forecast["mean"])*100,color=palette[2],lw=1.2,label="SARIMA")
    ax[1,1].set(title="Validación cronológica del pronóstico",ylabel="Retorno diario (%)")
    ax[1,1].legend(frameon=False,fontsize=8,loc="lower left")
    for plot in (ax[0,1],ax[1,1]):
        plot.tick_params(axis="x",labelrotation=15)
    fig.savefig(target,dpi=220)
    plt.close(fig)


def jsonify(value):
    """Serialize numpy scalars and dates without permitting NaN in audited JSON."""
    if isinstance(value,np.generic):
        return value.item()
    if isinstance(value,(datetime,pd.Timestamp)):
        return value.isoformat()
    if isinstance(value,Decimal):
        return str(value)
    raise TypeError(type(value))


def run(evidence_path: Path, output: Path) -> None:
    """Execute validation, then statistical modeling and reproducible report export."""
    started = perf_counter()
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    output.mkdir(parents=True,exist_ok=True)
    check = Checks()
    filing = evidence["external"].get("filing_inputs") or issuer_inputs(evidence["external"])
    rows, revisions, replicates, models, close_series, returns_series = [], {}, {}, {}, {}, {}
    for symbol in SYMBOLS:
        archived = evidence["dossiers"][symbol]
        rows.extend(annual_checks(check,symbol,archived["snapshot"],archived["pdf"],filing if symbol=="AAPL" else None))
        models[symbol] = valuation_checks(check,symbol,archived["snapshot"])
        read_pdf_checks(check,symbol,archived)
        rebuilt, comparisons, prices, bench = build_snapshot(symbol,evidence,check)
        revisions[symbol] = rebuilt
        replicates[symbol] = comparisons
        for key, series in ((symbol,prices),(comparisons["benchmark"],bench)):
            close_series[key] = pd.Series({pd.Timestamp(r["at"].date()):r["adjusted_close"] for r in series})
            returns_series[key] = pd.Series({pd.Timestamp(d):r for d,r in daily_returns(series).items()})
    csv_frame(pd.DataFrame(check.rows),output/"validaciones.csv")
    check.require_no_conflicts()
    historical = pd.DataFrame(rows)
    assert not historical.duplicated(["symbol","date","metric"]).any()
    csv_frame(historical,output/"datos_contables_y_procedencia.csv")
    stage_ingest = perf_counter()
    financial, fiscal, segments = financial_extensions(models["AAPL"], evidence["dossiers"]["AAPL"]["snapshot"],
                                                      filing,evidence["external"]["cpi_september"])
    close = pd.DataFrame(close_series).sort_index()
    returns = pd.DataFrame(returns_series).sort_index()
    sample = returns[["AAPL","SPY","MSFT"]].dropna()
    stats_aapl = descriptive(returns["AAPL"].dropna())
    fiscal_stats = descriptive(fiscal["revenue"].dropna())
    distribution = distribution_fits(returns["AAPL"].dropna().to_numpy())
    hypotheses = hypothesis_tests(sample)
    analytical = pairs_and_models(sample)
    portfolio = portfolio_experiment(close,sample)
    end = perf_counter()
    aapl = close["AAPL"].dropna()
    moving = pd.DataFrame({"close_adjusted":aapl,"base_100":aapl/aapl.iloc[0]*100,
        "sma_20":aapl.rolling(20).mean(),"ema_20":aapl.ewm(span=20,adjust=False,min_periods=20).mean(),
        "z_return":(returns["AAPL"]-stats_aapl["mean"])/stats_aapl["sd"],
        "minmax_close":(aapl-aapl.min())/(aapl.max()-aapl.min())})
    periods = {}
    for key, frequency in (("MoM","M"),("QoQ","Q"),("YoY","Y")):
        price_period = aapl.groupby(aapl.index.to_period(frequency),sort=True).last()
        returns_period = price_period.pct_change().dropna()
        if len(returns_period):
            complete = returns_period[returns_period.index < aapl.index[-1].to_period(frequency)]
        else:
            complete = returns_period
        periods[key] = {str(period):value for period,value in complete.items()}
    csv_frame(fiscal.rename_axis("period_end").reset_index(),output/"aapl_fiscal.csv")
    csv_frame(segments.rename_axis("category").reset_index(),output/"aapl_categorias_10k.csv")
    csv_frame(returns.rename_axis("date").reset_index(),output/"retornos_diarios.csv")
    csv_frame(moving.rename_axis("date").reset_index(),output/"aapl_indicadores_mercado.csv")
    csv_frame(pd.DataFrame(portfolio["replay"]["curve"]),output/"replay_cronologico.csv")
    charts(output/"AAPL - diagnosticos.png",fiscal,sample,analytical,stats_aapl)
    for symbol in SYMBOLS:
        corrected = revisions[symbol]
        # Mark these research copies explicitly. The original analysis UUID and cache remain historical evidence.
        corrected["warnings"] = ["Copia de auditoría del snapshot histórico. Riesgo y Monte Carlo recalculados.",
                                  "El Parquet de origen puede contener una barra intradía. Consulte el CSV auditado."]+corrected.get("warnings",[])
        (output/f"Finding Alphas - {symbol} auditado.pdf").write_bytes(dossier(corrected,evidence["paper_filters_at_capture"]))
    (output/"Finding Alphas - AAPL auditado.xlsx").write_bytes(excel(revisions["AAPL"]))
    payload = dict(dossiers=replicates,financial=financial,descriptive_aapl=stats_aapl,descriptive_revenue=fiscal_stats,
                   hypothesis_tests=hypotheses,distribution=distribution,models=analytical,portfolio=portfolio,period_returns=periods,
                   checks_count=len(check.rows),source_items=len(historical),null_fields=int(historical["value"].isna().sum()),
                   zero_fields=int(historical["zero_flag"].sum()),bootstrap_iterations=BOOTSTRAPS,bootstrap_block=BLOCK,
                   versions={name:version(name) for name in DEPENDENCIES},seed=SEED,
                   table_memory_bytes={"ledger":int(historical.memory_usage(deep=True).sum()),
                                       "market":int(returns.memory_usage(deep=True).sum())},
                   timings={"ingest_checks_seconds":stage_ingest-started,"model_seconds":end-stage_ingest,"report_seconds":perf_counter()-end})
    (output/"resultados.json").write_text(json.dumps(payload,default=jsonify,ensure_ascii=False,allow_nan=False,indent=2),encoding="utf-8")
    LOGGER.info("%s verificaciones y %s filas contables procesadas",len(check.rows),len(historical))


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("evidence",type=Path)
    parser.add_argument("output",type=Path)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    try:
        run(args.evidence,args.output)
    except (OSError, ValueError, KeyError, AssertionError, np.linalg.LinAlgError):
        LOGGER.exception("La auditoría no superó todas sus comprobaciones")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
