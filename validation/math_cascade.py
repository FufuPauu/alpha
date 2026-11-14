"""Independent algebraic checks; absent prerequisites never count as PASS."""
import math
import numpy as np


def equity_checks(ctx):
    rows = []
    def add(name, state, detail):
        rows.append(dict(check=name,status=state,detail=detail))
    m = ctx.assumptions
    layer = ctx.results.get(2)
    if layer and layer.status == "OK" and layer.metrics.get("residual_income"):
        ri = layer.metrics["residual_income"]
        rows_ri = ri.get("projection",[])
        ke = ri["ke"]
        clean = all(math.isclose(r["book_end"],r["book_start"]+r["net_income"]-r["dividends"],rel_tol=1e-10,abs_tol=1e-10) for r in rows_ri)
        continuity = all(math.isclose(a["book_end"],b["book_start"],rel_tol=1e-10,abs_tol=1e-10) for a,b in zip(rows_ri,rows_ri[1:]))
        expected_ri = ri["book_value_per_share"]+sum((r["net_income"]-ke*r["book_start"])/(1+ke)**r["year"] for r in rows_ri)
        add("M-RI-01 clean surplus","PASS" if rows_ri and clean and continuity else "FAIL","Book final = book inicial + beneficio - dividendo; continuidad de todos los ejercicios")
        add("M-RI-02 PV/equity","PASS" if math.isclose(expected_ri,ri["target_price"],rel_tol=1e-10,abs_tol=1e-10) else "FAIL","Book actual más PV de beneficio residual a Ke; valores por acción")
        add("M-RI-03 terminal","PASS" if rows_ri and abs(rows_ri[-1]["residual_income"])<=1e-10*max(1.,abs(rows_ri[-1]["book_start"])) and ri["terminal_residual_income"]==0 else "FAIL","ROE terminal converge a Ke; no exceso perpetuo no justificado")
    if not layer or layer.status != "OK" or not layer.metrics.get("scenarios"):
        add("M-DCF cascade","SKIPPED","FCFF no aplicable/disponible; no se declara validado")
        return rows
    capital = ctx.results[3].metrics
    target_de = m.target_d_e if m.target_d_e is not None else m.debt_value_market/m.equity_value_market
    expected = (capital["ke"]+target_de*m.kd*(1-m.tax_rate))/(1+target_de)
    add("M-01 WACC","PASS" if math.isclose(expected,capital["wacc"],rel_tol=1e-10,abs_tol=1e-12) else "FAIL","Recálculo de pesos objetivo y escudo fiscal; no se exige incorrectamente WACC>Kd")
    base = layer.metrics
    for name, case in base["scenarios"].items():
        arrays = [np.asarray(case[k],dtype=float) for k in ("ebit","nopat","depreciation","capex","delta_nwc","fcff","pv_fcff")]
        if any(len(a)!=m.n_years or not np.isfinite(a).all() for a in arrays):
            add("M-02 "+name,"FAIL","Vectores incompletos/no finitos: se detiene este tramo")
            continue
        ebit,nopat,da,capex,nwc,flows,pv = arrays
        expected_flows = ebit-np.maximum(ebit,0)*m.tax_rate+da-capex-nwc
        add("M-03 FCFF "+name,"PASS" if np.allclose(flows,expected_flows,rtol=1e-10,atol=1e-8) else "FAIL","NOPAT sin devolución fiscal inmediata en pérdidas; D&A−Capex−ΔNWC")
        exponents = np.asarray(case["discount_exponents"],dtype=float)
        expected_pv = flows/np.power(1+base["wacc"],exponents)
        add("M-04 PV "+name,"PASS" if np.allclose(pv,expected_pv,rtol=1e-10,atol=1e-8) else "FAIL","Cada flujo descontado con su exponente y convención")
        terminal_time = m.n_years if m.discount.value!="stub" else m.stub_fraction+m.n_years-1
        scenario_g = m.g_terminal+(m.scenario_terminal_shift if name=="bull" else -m.scenario_terminal_shift if name=="bear" else 0.)
        terminal_flow=(nopat[-1]+da[-1]-capex[-1])*(1+scenario_g)-case["nwc"][-1]*scenario_g
        tv = terminal_flow/(base["wacc"]-scenario_g)
        ev = float(expected_pv.sum()+tv/(1+base["wacc"])**terminal_time)
        terminal_ok=math.isclose(terminal_flow,case["terminal_fcff"],rel_tol=1e-10,abs_tol=1e-8)
        add("M-05 terminal/EV "+name,"PASS" if terminal_ok and math.isclose(ev,case["ev"],rel_tol=1e-10,abs_tol=1e-8) else "FAIL","FCFF n+1 normalizado con ΔNWC=g×NWC_n; Gordon y terminal a cierre; suma independiente de flujos y terminal")
        expected_equity = ev+m.cash-m.gross_debt-m.lease_pv-max(m.unfunded_pension,0.)-m.minorities+m.associates+m.non_operating_assets+case["nol_pv"]
        bridge_ok = math.isclose(expected_equity,case["equity_value"],rel_tol=1e-10,abs_tol=1e-8)
        share_ok = math.isclose(case["equity_value"]/case["diluted_shares"],case["target_price"],rel_tol=1e-10,abs_tol=1e-8)
        add("M-06 equity/acción "+name,"PASS" if bridge_ok and share_ok else "FAIL","Bridge EV→equity independiente, sin duplicar activos no operativos; acciones diluidas y escala compatibles")
    for row in ctx.data.get("quote_comparisons",[]):
        add("M-07 contraste fuentes","PASS" if row["status"]=="PASS" else "WARNING",row["reason"])
    return rows


def warrant_checks(contract, inputs, result, curve):
    from financial_core.pricing import bsm
    from financial_core.warrants import american_price
    c,i,r = contract,inputs,result
    s,k,t = i["spot"],c.strike,c.time_years
    scale = c.settlement_per_underlying_fx/c.parity
    df,dq = float(curve.discount(t)),math.exp(-i["dividend_yield"]*t)
    sign = 1 if c.kind=="call" else -1
    rows = []
    def add(node, state, detail):
        rows.append(dict(check=node,status=state,detail=detail))
    price = r["theoretical_price"]
    tol = max(1e-8,max(s,k)*scale*1e-7)
    lower = max(sign*(s*dq-k*df),0)*scale
    upper = (s*dq if c.kind=="call" else k*df)*scale
    if c.exercise_style=="american":
        lower = max(sign*(s-k),0)*scale
        upper = (s if c.kind=="call" else k*float(np.max(curve.discount(np.linspace(0,t,1001)))))*scale
    add("W-01 price bounds","PASS" if math.isfinite(price) and lower-tol<=price<=upper+tol else "FAIL","Límites de no arbitraje del ejercicio y carry correspondientes")
    greeks = [r[key] for key in ("delta_per_warrant","gamma_per_warrant","vega_per_vol_point")]
    delta,gamma,vega=greeks
    delta_limit=scale*(dq if c.exercise_style=="european" else 1.)
    greek_ok=(np.isfinite(greeks).all() and -scale*1e-8<=sign*delta<=delta_limit+scale*1e-8
              and gamma>=-scale/max(s,1.)*1e-8 and vega>=-max(s,k)*scale*1e-10)
    add("W-02 finite risk","PASS" if greek_ok else "FAIL","Greeks finitos; delta dentro de límites de vanilla, gamma/vega no negativos dentro de tolerancia numérica; unidades por warrant")
    add("W-03 scaling","PASS" if math.isclose(r["underlying_units_per_warrant"],1/c.parity,rel_tol=1e-12) and math.isclose(r["hedge_underlying_units"],-i["quantity"]*r["delta_per_warrant"]/c.settlement_per_underlying_fx,rel_tol=1e-12,abs_tol=1e-10) else "FAIL","Paridad, FX y operación de cobertura reconciliados: la cobertura tiene signo opuesto a la exposición delta")
    if c.exercise_style=="european":
        opposite = bsm(s,k,t,i["volatility"],curve,i["dividend_yield"],"put" if c.kind=="call" else "call")["price"]*scale
        gap = price-opposite if c.kind=="call" else opposite-price
        add("W-04 put-call parity","PASS" if abs(gap-(s*dq-k*df)*scale)<=tol else "FAIL","C−P = S exp(−qT)−K DF(T), con FX/paridad")
    else:
        last = r["numerical_checkpoints"][-1]
        add("W-04 tree convergence","PASS" if last["converged"] else "WARNING",f"Pasos={last['steps']}; diferencia={last.get('difference')}; tolerancia={last['tolerance']}. Estabilidad numérica, no precisión predictiva")
        euro = bsm(s,k,t,i["volatility"],curve,i["dividend_yield"],c.kind)["price"]*scale
        tolerance = max(tol,2*(last.get("difference") or 0))
        add("W-05 early exercise","PASS" if price>=euro-tolerance else "FAIL","Americano no inferior al europeo dentro de tolerancia de discretización")
    values = [v["theoretical_price"] for v in r["scenarios"]]
    add("W-06 spot monotonicity","PASS" if all(sign*(b-a)>=-tol for a,b in zip(values,values[1:])) else "FAIL","Call aumenta y put disminuye con spot; plazo/vol/carry constantes")
    if i.get("ask") is not None:
        pnl_ok = all(math.isclose(v["pnl_vs_ask"],(v["theoretical_price"]-i["ask"])*i["quantity"],rel_tol=1e-10,abs_tol=1e-8) for v in r["scenarios"])
        max_loss_ok = math.isclose(r["maximum_long_loss"],i["ask"]*i["quantity"],rel_tol=1e-12,abs_tol=1e-10)
        add("W-07 position P&L","PASS" if pnl_ok and max_loss_ok else "FAIL","P&L y pérdida máxima usan ask y cantidad, sin comisiones")
        if r["implied_volatility"] is not None:
            if c.exercise_style=="european":
                check_price = bsm(s,k,t,r["implied_volatility"],curve,i["dividend_yield"],c.kind)["price"]*scale
            else:
                check_price = american_price(s,k,t,r["implied_volatility"],curve,c.kind,i["dividend_yield"],steps=r["pricing_steps"])*scale
            mid = (i["bid"]+i["ask"])/2
            add("W-08 IV roundtrip","PASS" if abs(check_price-mid)<=max(tol,abs(mid)*1e-6) else "FAIL","Repricing de IV contra mid con el mismo ejercicio")
        else:
            add("W-08 IV roundtrip","WARNING","La cotización no permite una IV interior en el rango/modelo admitido")
    else:
        add("W-07/08 market quote","SKIPPED","Sin bid/ask: no se certifican IV, spread ni P&L de entrada")
    return rows
