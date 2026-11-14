"""Independent accounting and numerical acceptance checkpoints."""
import math


def check(ctx):
    checks = []
    def add(name, passed, detail):
        checks.append(dict(check=name, status="PASS" if passed else "FAIL", detail=detail))
    m = ctx.assumptions
    add("Inputs", m.market_price > 0 and m.shares_basic > 0 and 0 <= m.tax_rate <= 1,
        "Precio/acciones positivos; tasa fiscal en [0,1]")
    fundamental = ctx.results.get(2)
    if fundamental and fundamental.status == "OK" and "bridge" in fundamental.metrics:
        v = fundamental.metrics
        b = v["bridge"]
        expected = b["ev"]+b["cash"]-b["debt"]-b["leases"]-b["pension"]-b["minorities"]+b["associates"]+b["nol_pv"]+b.get("non_operating_assets",0)
        add("EV→Equity", math.isclose(expected, b["equity"], rel_tol=1e-10, abs_tol=1e-8), "Caja contabilizada exactamente una vez")
        # Independently recompute PV using scalar powers rather than core discount implementation.
        scenario = v["scenarios"]["base"]
        total = 0.
        for year, flow in enumerate(scenario["fcff"], 1):
            exponent = year
            if m.discount.value == "mid_year":
                exponent = m.stub_fraction+year-1.5
            elif m.discount.value == "stub":
                exponent = m.stub_fraction+year-1
            total += flow/(1+v["wacc"])**exponent
        terminal_time = len(scenario["fcff"]) if m.discount.value != "stub" else m.stub_fraction+len(scenario["fcff"])-1
        terminal_flow=(scenario["nopat"][-1]+scenario["depreciation"][-1]-scenario["capex"][-1])*(1+m.g_terminal)-scenario["nwc"][-1]*m.g_terminal
        terminal = terminal_flow/(v["wacc"]-m.g_terminal)
        total += terminal/(1+v["wacc"])**terminal_time
        add("DCF independent PV", math.isclose(total, scenario["ev"], rel_tol=1e-10, abs_tol=1e-8),
            "Recálculo escalar independiente de descuento y terminal")
    mc = ctx.results.get(4)
    if mc and mc.status == "OK":
        last = mc.metrics["numerical_checkpoints"][-1]
        checks.append(dict(check="MC convergence", status="PASS" if last["converged"] else "WARNING",
                           detail=f"SE relativa media={last['relative_mean_se']:.6f}; objetivo={ctx.config.numerical_mc_relative_se:.4f}"))
    checks.append(dict(check="Predictive error", status="UNMEASURED", detail="El 2% no es una garantía de error de valoración; requiere validación histórica externa"))
    for comparison in ctx.data.get("source_comparisons",[]):
        providers="SEC / estado seleccionado" if "sec" in comparison else "Yahoo / Financial Hub"
        alignment=comparison.get("alignment") or comparison.get("reason") or "Cierre fiscal exacto y misma divisa"
        checks.append(dict(check=providers+" "+comparison["metric"]+" "+comparison["period"],
            status="PASS" if comparison["status"]=="PASS" else "WARNING",
            detail=f"Diferencia relativa {comparison['relative_gap']:.4%}; alineación: {alignment}"))
    from validation.math_cascade import equity_checks
    checks.extend(equity_checks(ctx))
    return checks
