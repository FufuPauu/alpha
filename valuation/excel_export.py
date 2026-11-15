"""Professional multi-sheet DCF workbook (openpyxl)."""

from __future__ import annotations

from io import BytesIO
from datetime import datetime, timezone
import math

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.chart import LineChart, Reference
from openpyxl.worksheet.worksheet import Worksheet

from valuation.engine import DCFResult
from valuation.models import DCFAssumptions

NAVY = "1B365D"
GOLD = "C4A35A"
INPUT_FILL = "FFF2CC"
INPUT_FONT = "0000FF"
WHITE = "FFFFFF"
LIGHT = "F4F7FB"
GREEN = "E2EFDA"
RED = "FCE4D6"
THIN = Border(
    left=Side(style="thin", color="BFBFBF"),
    right=Side(style="thin", color="BFBFBF"),
    top=Side(style="thin", color="BFBFBF"),
    bottom=Side(style="thin", color="BFBFBF"),
)


def _header(ws: Worksheet, title: str, subtitle: str) -> None:
    ws.merge_cells("A1:L1")
    ws["A1"] = title
    ws["A1"].font = Font(name="Calibri", size=18, bold=True, color=WHITE)
    ws["A1"].fill = PatternFill("solid", fgColor=NAVY)
    ws["A1"].alignment = Alignment(vertical="center")
    ws.row_dimensions[1].height = 28
    ws.merge_cells("A2:L2")
    ws["A2"] = subtitle
    ws["A2"].font = Font(name="Calibri", size=11, italic=True, color=NAVY)
    ws.freeze_panes = "A5"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 1
    ws.sheet_properties.tabColor = NAVY
    ws.sheet_view.showGridLines = False
    ws.print_title_rows = "1:4"


def _style_range(ws: Worksheet, start: str, end: str, fmt: str | None = None, fill: str | None = None) -> None:
    from openpyxl.utils import range_boundaries

    min_col, min_row, max_col, max_row = range_boundaries(f"{start}:{end}")
    for row in ws.iter_rows(min_row=min_row, max_row=max_row, min_col=min_col, max_col=max_col):
        for cell in row:
            cell.border = THIN
            cell.font = Font(name="Calibri", size=10)
            if fmt:
                cell.number_format = fmt
            if fill:
                cell.fill = PatternFill("solid", fgColor=fill)


def _col_widths(ws: Worksheet, widths: dict[str, float]) -> None:
    for col, width in widths.items():
        ws.column_dimensions[col].width = width


def _years_header(ws: Worksheet, n: int, row: int = 4, start_col: int = 3) -> None:
    ws.cell(row, 2, "Métrica").font = Font(bold=True, color=WHITE)
    ws.cell(row, 2).fill = PatternFill("solid", fgColor=NAVY)
    for i in range(n):
        cell = ws.cell(row, start_col + i, f"Año {i + 1}")
        cell.font = Font(bold=True, color=WHITE)
        cell.fill = PatternFill("solid", fgColor=NAVY)
        cell.alignment = Alignment(horizontal="center")


def _write_series(ws: Worksheet, row: int, label: str, values, fmt: str, start_col: int = 3) -> None:
    ws.cell(row, 2, label).font = Font(name="Calibri", size=10, bold=True)
    ws.cell(row, 2).fill = PatternFill("solid", fgColor=LIGHT)
    for i, value in enumerate(values):
        cell = ws.cell(row, start_col + i, float(value) if value is not None and math.isfinite(float(value)) else "NO DISPONIBLE")
        cell.number_format = fmt
        cell.border = THIN
        if i % 2:
            cell.fill = PatternFill("solid", fgColor=LIGHT)


def build_dcf_workbook(result: DCFResult) -> bytes:
    model: DCFAssumptions = result.assumptions  # type: ignore[assignment]
    n = len(result.years)
    wb = Workbook()

    cover = wb.active
    cover.title = "00_Portada"
    _header(
        cover,
        f"DCF profesional — {model.company} ({model.ticker})",
        f"Importes: {model.amount_unit} de {model.currency}; precio por acción sin escalar. Generado {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}.",
    )
    cover["B5"] = "Método"
    cover["C5"] = model.method.value.upper()
    cover["B6"] = "Convención de descuento"
    cover["C6"] = model.discount.value
    cover["B7"] = "Escenario"
    cover["C7"] = model.scenario.value
    cover["B8"] = "Tipo de modelo"
    cover["C8"] = model.model_type.value
    cover["B9"] = "Fuente de datos"
    cover["C9"] = model.source.value
    kpis = [
        ("WACC", result.wacc, "0.00%"),
        ("Ke (CAPM)", result.ke, "0.00%"),
        ("Ke unlevered", result.ke_u, "0.00%"),
        ("g terminal", model.g_terminal, "0.00%"),
        ("Enterprise Value", result.ev, "#,##0.0"),
        ("APV diagnóstico parcial", result.apv, "#,##0.0"),
        ("EV (EVA) diagnóstico a cierre", result.ev_eva, "#,##0.0"),
        ("Equity Value", result.equity_value, "#,##0.0"),
        ("Precio objetivo", result.target_price, "#,##0.00"),
        ("Acciones diluidas", result.diluted_shares, "#,##0.00"),
        ("PV NOLs", result.nol_pv, "#,##0.0"),
        ("Deuda neta ajustada", result.net_debt_adjusted, "#,##0.0"),
    ]
    cover["B11"] = "Indicador"
    cover["C11"] = "Valor"
    cover["B11"].font = Font(bold=True, color=WHITE)
    cover["C11"].font = Font(bold=True, color=WHITE)
    cover["B11"].fill = PatternFill("solid", fgColor=NAVY)
    cover["C11"].fill = PatternFill("solid", fgColor=NAVY)
    for i, (label, value, fmt) in enumerate(kpis, start=12):
        cover.cell(i, 2, label)
        cell = cover.cell(i, 3, value)
        cell.number_format = fmt
        cell.font = Font(bold=True)
        cover.cell(i, 2).border = THIN
        cell.border = THIN
    cover["B25"] = "Alertas de consistencia"
    cover["B25"].font = Font(bold=True, color=NAVY)
    if result.flags:
        for i, flag in enumerate(result.flags, start=26):
            cover.cell(i, 2, "⚠ " + flag).fill = PatternFill("solid", fgColor=RED)
    else:
        cover["B26"] = "Sin alertas materiales. g < WACC y ROIC revisados."
        cover["B26"].fill = PatternFill("solid", fgColor=GREEN)
    cover["B32"] = "Convención de color: azul + amarillo = input del analista; negro = fórmula/cálculo."
    _col_widths(cover, {"A": 4, "B": 36, "C": 22, "D": 18})

    inputs = wb.create_sheet("01_Inputs")
    _header(inputs, "Hipótesis del analista", "Celdas azules son editables. Recalcular el modelo en Python tras cambios estructurales.")
    rows = [
        ("Empresa", model.company, "@"),
        ("Ticker", model.ticker, "@"),
        ("Años de proyección", model.n_years, "0"),
        ("Tasa impositiva T", model.tax_rate, "0.00%"),
        ("Rf", model.rf, "0.00%"),
        ("Beta levered (peers)", model.beta_levered, "0.00"),
        ("ERP", model.erp, "0.00%"),
        ("Kd", model.kd, "0.00%"),
        ("E de mercado", model.equity_value_market, "#,##0.0"),
        ("D de mercado", model.debt_value_market, "#,##0.0"),
        ("Caja", model.cash, "#,##0.0"),
        ("Deuda bruta", model.gross_debt, "#,##0.0"),
        ("PV arrendamientos IFRS 16", model.lease_pv, "#,##0.0"),
        ("Pensiones no financiadas", model.unfunded_pension, "#,##0.0"),
        ("Minoritarios", model.minorities, "#,##0.0"),
        ("Asociadas", model.associates, "#,##0.0"),
        ("Ingresos t0", model.revenue0, "#,##0.0"),
        ("D&A % ventas", model.da_pct_sales, "0.00%"),
        ("CapEx % ventas", model.capex_pct_sales, "0.00%"),
        ("NWC % ventas", model.nwc_pct_sales, "0.00%"),
        ("g terminal", model.g_terminal, "0.00%"),
        ("Inflación", model.inflation, "0.00%"),
        ("Fracción stub f", model.stub_fraction, "0.00"),
        ("NOL inicial", model.nol_balance, "#,##0.0"),
        ("Acciones básicas", model.shares_basic, "#,##0.00"),
        ("Opciones/RSU", model.options_rsu, "#,##0.00"),
        ("SBC recaudación", model.sbc_proceeds, "#,##0.0"),
        ("Precio de mercado", model.market_price, "#,##0.00"),
        ("Capital invertido t0", model.invested_capital0, "#,##0.0"),
        ("Ingresos diferidos t0", model.deferred_revenue0, "#,##0.0"),
        ("Activos financieros no operativos", model.non_operating_assets, "#,##0.0"),
        ("Prima riesgo país adicional", model.country_risk_premium, "0.00%"),
    ]
    inputs["B4"] = "Campo"
    inputs["C4"] = "Input"
    inputs["B4"].fill = PatternFill("solid", fgColor=NAVY)
    inputs["C4"].fill = PatternFill("solid", fgColor=NAVY)
    inputs["B4"].font = Font(color=WHITE, bold=True)
    inputs["C4"].font = Font(color=WHITE, bold=True)
    for i, (label, value, fmt) in enumerate(rows, start=5):
        inputs.cell(i, 2, label)
        cell = inputs.cell(i, 3, value)
        cell.number_format = fmt if fmt != "@" else "@"
        cell.font = Font(name="Calibri", color=INPUT_FONT, bold=True)
        cell.fill = PatternFill("solid", fgColor=INPUT_FILL)
        cell.border = THIN
        inputs.cell(i, 2).border = THIN
    inputs["E5"] = "Ke = Rf + β × ERP + prima país"
    inputs["E6"] = "WACC = E/V×Ke + D/V×Kd×(1-T)"
    inputs["E7"] = "βu = βL / [1+(1-T)×D/E]"
    for addr in ("E5", "E6", "E7"):
        inputs[addr].font = Font(italic=True, color=NAVY)
    _col_widths(inputs, {"A": 3, "B": 36, "C": 18, "E": 48})

    drivers = wb.create_sheet("02_Drivers")
    _header(drivers, "Proyección de ingresos y conductores de nicho", "Revenue_t = Revenue_{t-1}×(1+g_t)  |  SaaS: MRR_t = MRR_{t-1}+Nuevos-Churn+Expansion  |  Nichos: unidades×ASP")
    _years_header(drivers, n)
    _write_series(drivers, 5, "Ingresos", result.revenue, "#,##0.0")
    growth = model.pad(model.growth, 0.05)
    _write_series(drivers, 6, "g_t", growth, "0.00%")
    if result.mrr is not None:
        _write_series(drivers, 7, "MRR", result.mrr, "#,##0.0")
        _write_series(drivers, 8, "Nuevos", model.pad(model.mrr_new, 0), "#,##0.0")
        _write_series(drivers, 9, "Churn", model.pad(model.mrr_churn, 0), "#,##0.0")
        _write_series(drivers, 10, "Expansion", model.pad(model.mrr_expansion, 0), "#,##0.0")
    r = 12
    drivers.cell(r, 2, "Segmentos de nicho").font = Font(bold=True, color=NAVY)
    for seg in model.segments:
        r += 1
        drivers.cell(r, 2, seg.name)
        drivers.cell(r, 3, seg.revenue0).number_format = "#,##0.0"
        drivers.cell(r, 4, ", ".join(f"{g:.1%}" for g in seg.growth[:6]))
    chart = LineChart()
    chart.title = "Ingresos proyectados"
    chart.y_axis.title = f"{model.amount_unit} {model.currency}"
    chart.style = 10
    data = Reference(drivers, min_col=3, max_col=2 + n, min_row=5, max_row=5)
    cats = Reference(drivers, min_col=3, max_col=2 + n, min_row=4)
    chart.add_data(data, from_rows=True, titles_from_data=False)
    chart.set_categories(cats)
    chart.shape = 4
    drivers.add_chart(chart, "B18")
    _col_widths(drivers, {"B": 28})

    pnl = wb.create_sheet("03_NOPAT")
    _header(pnl, "NOPAT = EBIT × (1 − T)", "Beneficio operativo neto después de impuestos")
    _years_header(pnl, n)
    _write_series(pnl, 5, "Ingresos", result.revenue, "#,##0.0")
    _write_series(pnl, 6, "Margen EBIT", model.pad(model.ebit_margin, 0.18), "0.00%")
    _write_series(pnl, 7, "EBIT", result.ebit, "#,##0.0")
    _write_series(pnl, 8, "NOPAT", result.nopat, "#,##0.0")
    pnl["B10"] = "T"
    pnl["C10"] = model.tax_rate
    pnl["C10"].number_format = "0.00%"
    _col_widths(pnl, {"B": 22})

    nwc = wb.create_sheet("04_NWC_CapEx")
    _header(nwc, "D&A, CapEx y ΔNWC (incl. ingresos diferidos SaaS)", "ΔNWC = Δ(ACO) − Δ(PCO incl. deferred revenue). Un aumento de deferred revenue libera caja.")
    _years_header(nwc, n)
    _write_series(nwc, 5, "D&A", result.da, "#,##0.0")
    _write_series(nwc, 6, "CapEx", result.capex, "#,##0.0")
    _write_series(nwc, 7, "NWC operativo", result.nwc, "#,##0.0")
    _write_series(nwc, 8, "ΔNWC", result.delta_nwc, "#,##0.0")
    _write_series(nwc, 9, "Ingresos diferidos", result.deferred_revenue, "#,##0.0")
    _write_series(nwc, 11, "D&A / ventas proyectado", model.pad(model.da_forecast or [model.da_pct_sales], model.da_pct_sales), "0.00%")
    _write_series(nwc, 12, "Capex / ventas proyectado", model.pad(model.capex_forecast or [model.capex_pct_sales], model.capex_pct_sales), "0.00%")
    _write_series(nwc, 13, "NWC / ventas proyectado", model.pad(model.nwc_forecast or [model.nwc_pct_sales], model.nwc_pct_sales), "0.00%")
    _col_widths(nwc, {"B": 24})

    fcff = wb.create_sheet("05_FCFF")
    _header(fcff, "FCFF = NOPAT + D&A − CapEx − ΔNWC", "Flujo de caja libre para la firma (unlevered)")
    _years_header(fcff, n)
    _write_series(fcff, 5, "NOPAT", result.nopat, "#,##0.0")
    _write_series(fcff, 6, "+ D&A", result.da, "#,##0.0")
    _write_series(fcff, 7, "− CapEx", result.capex, "#,##0.0")
    _write_series(fcff, 8, "− ΔNWC", result.delta_nwc, "#,##0.0")
    _write_series(fcff, 9, "FCFF", result.fcff, "#,##0.0")
    _write_series(fcff, 10, "Intereses (saldo medio)", result.interest, "#,##0.0")
    _write_series(fcff, 11, "Deuda fin de año", result.debt, "#,##0.0")
    fcff["B13"] = "Intereses_t = Kd × (Deuda_{t-1}+Deuda_t)/2  (rompe la referencia circular)"
    _col_widths(fcff, {"B": 28})

    wacc_s = wb.create_sheet("06_WACC")
    _header(wacc_s, "WACC, CAPM y Hamada", "Ke = Rf + β×ERP + prima país   |   βu = βL / [1+(1-T)D/E]   |   Fisher: (1+WACCn)=(1+WACCr)×(1+π)")
    items = [
        ("Rf", model.rf, "0.00%"),
        ("Beta levered observada", model.beta_levered, "0.00"),
        ("Prima riesgo país adicional", model.country_risk_premium, "0.00%"),
        ("D/E actual", model.debt_value_market / max(model.equity_value_market, 1e-9), "0.00"),
        ("Beta unlevered", result.beta_u, "0.00"),
        ("Beta relevered objetivo", result.beta_l_target, "0.00"),
        ("Ke", result.ke, "0.00%"),
        ("Ke unlevered", result.ke_u, "0.00%"),
        ("Kd", result.kd, "0.00%"),
        ("E/V objetivo", 1.0 / (1.0 + (model.target_d_e if model.target_d_e is not None else model.debt_value_market/model.equity_value_market)), "0.00%"),
        ("D/V objetivo", 1.0 - 1.0 / (1.0 + (model.target_d_e if model.target_d_e is not None else model.debt_value_market/model.equity_value_market)), "0.00%"),
        ("WACC nominal", result.wacc, "0.00%"),
        ("WACC real (Fisher)", result.wacc_real, "0.00%"),
        ("Inflación", model.inflation, "0.00%"),
    ]
    wacc_s["B5"] = "Componente"
    wacc_s["C5"] = "Valor"
    wacc_s["B5"].fill = PatternFill("solid", fgColor=NAVY)
    wacc_s["C5"].fill = PatternFill("solid", fgColor=NAVY)
    wacc_s["B5"].font = Font(color=WHITE, bold=True)
    wacc_s["C5"].font = Font(color=WHITE, bold=True)
    for i, (label, value, fmt) in enumerate(items, start=6):
        wacc_s.cell(i, 2, label).border = THIN
        cell = wacc_s.cell(i, 3, value)
        cell.number_format = fmt
        cell.border = THIN
    _col_widths(wacc_s, {"B": 32, "C": 16})

    dcf = wb.create_sheet("07_DCF")
    _header(
        dcf,
        "Enterprise Value",
        "Year-end: 1/(1+WACC)^t   |   Mid-year: 1/(1+WACC)^{t-0.5}   |   Stub: 1/(1+WACC)^f",
    )
    _years_header(dcf, n)
    _write_series(dcf, 5, "FCFF", result.fcff, "#,##0.0")
    _write_series(dcf, 6, "Exponente", result.discount_exponents, "0.00")
    _write_series(dcf, 7, "Factor descuento", 1.0 / ((1.0 + result.wacc) ** result.discount_exponents), "0.0000")
    _write_series(dcf, 8, "PV FCFF", result.pv_fcff, "#,##0.0")
    dcf["B10"] = "TV Gordon"
    dcf["C10"] = result.tv
    dcf["C10"].number_format = "#,##0.0"
    dcf["B11"] = "PV TV"
    dcf["C11"] = result.pv_tv
    dcf["C11"].number_format = "#,##0.0"
    dcf["B12"] = "EV (convención seleccionada)"
    dcf["C12"] = result.ev
    dcf["C12"].number_format = "#,##0.0"
    dcf["C12"].fill = PatternFill("solid", fgColor=GOLD)
    dcf["B13"] = "EV year-end"
    dcf["C13"] = result.ev_year_end
    dcf["C13"].number_format = "#,##0.0"
    dcf["B14"] = "EV mid-year"
    dcf["C14"] = result.ev_mid_year
    dcf["C14"].number_format = "#,##0.0"
    dcf["B16"] = "TV_n = FCFF_(n+1) normalizado / (WACC − g)"
    dcf["B17"] = "FCFF_(n+1) = (NOPAT_n + D&A_n − Capex_n) × (1+g) − NWC_n × g"
    dcf["B18"] = "FCFF terminal normalizado"
    dcf["C18"] = result.terminal_fcff
    dcf["C18"].number_format = "#,##0.0"
    _col_widths(dcf, {"B": 36})

    term = wb.create_sheet("08_Terminal_ROIC")
    _header(term, "Valor terminal y diagnóstico ROIC vs g", "g = ROIC × reinversión requiere capital/rentabilidad estables. g > ROIC exige reinversión >100%; destruir valor depende de ROIC < WACC.")
    _years_header(term, n)
    _write_series(term, 5, "ROIC", result.roic, "0.00%")
    _write_series(term, 6, "Tasa de reinversión", result.reinvestment_rate, "0.00%")
    _write_series(term, 7, "g implícito", result.implied_g, "0.00%")
    term["B9"] = "g terminal asumido"
    term["C9"] = model.g_terminal
    term["C9"].number_format = "0.00%"
    term["B10"] = "g ≤ ROIC máximo proyectado (cribado parcial)"
    term["C10"] = "SÍ" if result.g_consistent else "NO"
    term["C10"].fill = PatternFill("solid", fgColor=GREEN if result.g_consistent else RED)
    _col_widths(term, {"B": 28})

    sens = wb.create_sheet("09_Sensibilidad")
    _header(sens, "Matriz de precio objetivo", "Precio objetivo_i,j = f(WACC_i, g_j)")
    sens["B5"] = "WACC \\ g"
    sens["B5"].fill = PatternFill("solid", fgColor=NAVY)
    sens["B5"].font = Font(color=WHITE, bold=True)
    for j, g in enumerate(result.sensitivity_g):
        cell = sens.cell(5, 3 + j, g)
        cell.number_format = "0.00%"
        cell.fill = PatternFill("solid", fgColor=NAVY)
        cell.font = Font(color=WHITE, bold=True)
    for i, w in enumerate(result.sensitivity_wacc):
        cell = sens.cell(6 + i, 2, w)
        cell.number_format = "0.00%"
        cell.fill = PatternFill("solid", fgColor=NAVY)
        cell.font = Font(color=WHITE, bold=True)
        for j, price in enumerate(result.sensitivity_price[i]):
            c = sens.cell(6 + i, 3 + j, None if price != price else price)
            c.number_format = "#,##0.00"
            c.border = THIN
    _col_widths(sens, {"B": 14})

    bridge = wb.create_sheet("10_Puente")
    _header(bridge, "Puente EV → Equity → precio", "Equity = EV − deuda neta ajustada − minoritarios + asociadas + activos no operativos + PV NOLs")
    lines = [
        ("Enterprise Value", result.ev),
        ("(+) Caja (ya neta en deuda ajustada = 0 extra si se usa deuda neta)", 0.0),
        ("(−) Deuda neta ajustada (deuda + leases + pensiones − caja)", result.net_debt_adjusted),
        ("(−) Intereses minoritarios", model.minorities),
        ("(+) Inversiones en asociadas", model.associates),
        ("(+) Activos financieros no operativos adicionales", model.non_operating_assets),
        ("(+) PV escudos NOL", result.nol_pv),
        ("Equity Value", result.equity_value),
        ("Acciones diluidas (TSM)", result.diluted_shares),
        ("Precio objetivo", result.target_price),
    ]
    bridge["B5"] = "Concepto"
    bridge["C5"] = "Importe"
    bridge["B5"].fill = PatternFill("solid", fgColor=NAVY)
    bridge["C5"].fill = PatternFill("solid", fgColor=NAVY)
    bridge["B5"].font = Font(color=WHITE, bold=True)
    bridge["C5"].font = Font(color=WHITE, bold=True)
    for i, (label, value) in enumerate(lines, start=6):
        bridge.cell(i, 2, label).border = THIN
        cell = bridge.cell(i, 3, value)
        cell.number_format = "#,##0.00"
        cell.border = THIN
        if "Equity" in label or "Precio" in label:
            cell.fill = PatternFill("solid", fgColor=GOLD)
    bridge["B16"] = "Acciones diluidas = básicas + opciones − (SBC recaudación / precio)"
    bridge["B17"] = "Deuda neta ajustada = deuda tradicional + PV leases − caja + max(0, PBO − activos del plan)"
    _col_widths(bridge, {"B": 78, "C": 18})

    apv_s = wb.create_sheet("11_APV")
    _header(apv_s, "APV diagnóstico parcial", "Escudos explícitos @ Kd año 1 y Ke_u después. No incluye escudo terminal de deuda ni constituye método alternativo de precio completo.")
    apv_s["B5"] = "PV operaciones desapalancadas"
    apv_s["C5"] = result.pv_unlevered
    apv_s["B6"] = "PV escudos Miles-Ezzell"
    apv_s["C6"] = result.pv_tax_shield_miles_ezzell
    apv_s["B7"] = "PV NOLs"
    apv_s["C7"] = result.nol_pv
    apv_s["B8"] = "APV"
    apv_s["C8"] = result.apv
    apv_s["C8"].fill = PatternFill("solid", fgColor=GOLD)
    for r in range(5, 9):
        apv_s.cell(r, 3).number_format = "#,##0.0"
        apv_s.cell(r, 2).border = THIN
        apv_s.cell(r, 3).border = THIN
    _years_header(apv_s, n)
    _write_series(apv_s, 12, "Escudo intereses", result.interest * model.tax_rate, "#,##0.0")
    _write_series(apv_s, 13, "Escudo NOL", result.nol_shields, "#,##0.0")
    _col_widths(apv_s, {"B": 40})

    eva_s = wb.create_sheet("12_EVA")
    _header(eva_s, "EVA / beneficio económico", "EVA_t = (ROIC_t − WACC) × IC_{t-1}   |   EV = IC_0 + Σ PV(EVA) + PV(TV EVA)")
    _years_header(eva_s, n)
    _write_series(eva_s, 5, "Capital invertido", result.invested_capital, "#,##0.0")
    _write_series(eva_s, 6, "ROIC", result.roic, "0.00%")
    _write_series(eva_s, 7, "EVA", result.eva, "#,##0.0")
    eva_s["B9"] = "IC_0"
    eva_s["C9"] = model.invested_capital0
    eva_s["B10"] = "EV vía EVA"
    eva_s["C10"] = result.ev_eva
    eva_s["C10"].fill = PatternFill("solid", fgColor=GOLD)
    eva_s["B11"] = "EV vía DCF"
    eva_s["C11"] = result.ev
    eva_s["B12"] = "Gap EVA vs DCF"
    eva_s["C12"] = result.ev_eva - result.ev
    for r in range(9, 13):
        eva_s.cell(r, 3).number_format = "#,##0.0"
    _col_widths(eva_s, {"B": 24})

    data_s = wb.create_sheet("13_Extraccion")
    _header(data_s, "Log de extracción / n8n", "Conexiones gratuitas: Yahoo Finance, webhook n8n local, CSV del analista")
    data_s["B5"] = "Notas"
    data_s["C5"] = model.notes
    data_s["B6"] = "Fuente"
    data_s["C6"] = model.source.value
    r = 8
    for key, value in (model.extract_log or {}).items():
        data_s.cell(r, 2, str(key))
        data_s.cell(r, 3, str(value)[:32000])
        r += 1
    _col_widths(data_s, {"B": 28, "C": 80})

    formulas = wb.create_sheet("14_Formulas")
    _header(formulas, "Biblioteca de fórmulas del modelo", "Referencia para el analista")
    catalog = [
        "Revenue_t = Revenue_{t-1} × (1+g_t)  o  unidades × ASP",
        "MRR_t = MRR_{t-1} + Nuevos − Churn + Expansion",
        "NOPAT = EBIT − max(EBIT,0) × T; sin devolución fiscal inmediata en pérdidas",
        "FCFF = NOPAT + D&A − CapEx − ΔNWC",
        "WACC = E/V×Ke + D/V×Kd×(1−T)",
        "Ke = Rf + β × ERP + prima país",
        "FCFF_(n+1) = (NOPAT_n+D&A_n−Capex_n)×(1+g) − NWC_n×g",
        "TV = FCFF_(n+1) / (WACC−g)",
        "EV = Σ FCFF_t/(1+WACC)^t + TV/(1+WACC)^n   [o t−0.5 mid-year]",
        "Equity = EV − Deuda neta ajustada − Minoritarios + Asociadas + Activos no operativos + PV NOL",
        "Precio = Equity / acciones diluidas TSM",
        "g = ROIC × tasa de reinversión",
        "βu = βL / [1+(1−T)D/E]",
        "APV = PV(FCFF @ Ke_u) + PV(Intereses×T)  [Miles-Ezzell: Kd luego Ke_u]",
        "EVA_t = (ROIC−WACC)×IC_{t-1}",
        "(1+WACC_nom) = (1+WACC_real)×(1+inflación)",
        "Intereses_t = Kd × (Deuda_{t-1}+Deuda_t)/2",
        "PV NOL = Σ min(EBIT,NOL)×T / (1+WACC)^t",
    ]
    for i, line in enumerate(catalog, start=5):
        formulas.cell(i, 2, line)
    _col_widths(formulas, {"B": 100})

    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
