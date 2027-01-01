'''Self-financed, long-only model portfolio. No broker or paper ledger access.'''
from datetime import date
from math import isfinite, prod, sqrt
from statistics import mean

import numpy as np
from scipy.optimize import minimize

from ..research.hub_committee import COST,H
from ..research.valuation import ModelInputs
from ..research.hub_online import committee_forecast
from .hub_mandate import ALPHA, MAX_WEIGHT, adjust, compare_peers, deployment, evidence
from .hub_styles import profile, VALUE_DISCOUNT

POLICY = "fundamental-eur-3y"
YEARS = 3
MIN_ANNUAL = .10
GAMMA = 4.
SIDE = COST/2


def verified_fx(s):
    fx = s.get("fx") or {}
    try:
        rate = float(fx.get("eur_per_unit") or 0)
    except (TypeError,ValueError,OverflowError):
        return False
    dates = s["filter_trace"]["dates"]
    return bool(dates and fx.get("date")==dates[-1] and isfinite(rate) and rate>0)


def settlement_ready(s,day):
    """Do not mark or fill from future, stale, misaligned or malformed returns."""
    if not verified_fx(s):
        return False
    trace = s["filter_trace"]
    dates = trace["dates"]
    points = trace["raw_points"]
    if dates!=[p["date"] for p in points]:
        return False
    try:
        sessions = [date.fromisoformat(d) for d in dates]
    except (ValueError,TypeError):
        return False
    return (0<=(date.fromisoformat(day)-sessions[-1]).days<6
            and all(0<(b-a).days<=10 for a,b in zip(sessions,sessions[1:]))
            and all(type(p["value"]) in (int,float) and isfinite(p["value"]) and p["value"]>-1
                    for p in points))


def valid_inputs(s):
    if s.get("hub_parameters") not in (vars(ModelInputs()),vars(ModelInputs(discount_mode="AUTO"))):
        return "Escenario manual personalizado"
    if not s.get("isin") or not s["company"].get("listing_id"):
        return "Falta identidad de cotización"
    if not verified_fx(s):
        return "Falta cambio del cierre"
    if s["information_audit"]["blocking"]:
        return "Incidencias de integridad"
    if not s["security_identity"]["common_equity_model_allowed"]:
        return "Derechos de la acción sin verificar"
    if s["company"].get("book_equity_proxy"):
        return "Falta conciliar patrimonio ordinario"
    base_price = s["valuation"].get("price")
    if base_price is not None and (not isfinite(base_price) or base_price <= 0):
        return "Valor residual del caso base no positivo"
    stress = s["thesis"].get("stress_price")
    if (any(type(v) not in (int,float) or not isfinite(v) or v<=0 for v in
            (s["thesis"].get("combined"),s["thesis"].get("rate")))
            or stress is not None and (type(stress) not in (int,float) or not isfinite(stress))):
        return "Valoración o descuento inválido"
    turnover = s["metrics"].get("daily_turnover_eur")
    if type(turnover) not in (int,float) or not isfinite(turnover) or turnover<=0:
        return "Falta liquidez observable"
    return None


def signal(s,net):
    """Annualized price return if the quoted price converges to today's fair value."""
    thesis = s["thesis"]
    price = float(s["quote"]["price"])
    target = thesis["combined"]
    annual = ((target/price)*(1-SIDE)**2)**(1/YEARS)-1
    hurdle = max(MIN_ANNUAL,thesis["rate"])
    stressed = thesis.get("stress_price") or 0
    blocker = None
    if annual<hurdle:
        blocker = (f"Retorno anual {annual:.2%}, mínimo {hurdle:.2%} "
                   f"(faltan {(hurdle-annual)*10000:.2f} pb)").replace(".", ",")
    elif stressed*(1-SIDE)**2<=price:
        blocker = "Sin margen tras costes bajo estrés de tipos"
    style = profile(s)
    if not blocker and not style["styles"]:
        blocker = ("Falta flujo de caja libre positivo" if not style["positive_fcf"]
                   else "Sin descuento, crecimiento rentable ni gran capitalización con beneficios")
    vote = s["pre_delivery_audit"]["agent_synthesis"]
    short = (1-net["weight"])*committee_forecast(vote)+net["weight"]*net["estimate"]
    ceiling = min(target/(1+hurdle)**YEARS,stressed)*(1-SIDE)**2
    if style["styles"]==["VALUE"]:
        ceiling = min(ceiling,style["value_base"]*(1-VALUE_DISCOUNT))
    return dict(**style,gross_model=(target/price)**(1/YEARS)-1,model_net=annual,forecast=short,
                slow_net=((target/price)*(1-SIDE)**2)**(1/5)-1,
                annual_hurdle=hurdle,years=YEARS,price_target=target,entry_blocker=blocker,
                entry_ceiling=ceiling,
                neural_weight=net["weight"])


def euro_risk_points(snapshot,histories):
    points = snapshot["filter_trace"]["raw_points"][-505:]
    currency = snapshot["reporting_currency"]
    if currency=="EUR":
        return points[-504:]
    quotes = histories.get(currency,{}).get("quotes",{})
    result = []
    for previous,current in zip(points,points[1:]):
        start,end = previous["date"],current["date"]
        if start in quotes and end in quotes:
            if any(not isfinite(quotes[d]) or quotes[d]<=0 for d in (start,end)):
                return []
            # MCP quotes units of foreign currency per EUR.
            change = (1+current["value"])*quotes[start]/quotes[end]-1
            if not isfinite(change) or change<=-1:
                return []
            result.append(dict(date=end,value=change))
    if len(result)<max(252,.90*(len(points)-1)) or result[-1]["date"]!=points[-1]["date"]:
        return []
    return result


def risk_matrix(snapshots):
    '''PSD shrinkage covariance. Align valid sessions by date without imputing price changes.'''
    returns = [{p["date"]:p["value"] for p in s["risk_points"]} for s in snapshots]
    days = sorted(set().union(*returns))
    index = {d:i for i,d in enumerate(days)}
    z = np.zeros((len(days),len(returns)))
    for i,series in enumerate(returns):
        avg = mean(series.values())
        for d,r in series.items():
            z[index[d],i] = (r-avg)/sqrt(len(series)-1)
    sample = (z.T@z)*252
    shrink = len(returns)/(len(returns)+len(days)/H)
    return (1-shrink)*sample+shrink*np.diag(np.diag(sample))


def optimize(snapshots,signals,current,nav,available,fixed=None,pace=0.):
    '''Convex utility with trading costs, market impact and a cash alternative.'''
    if not snapshots or nav<=0:
        return {},dict(status="CASH",risk=0.)
    sigma = risk_matrix(snapshots)
    mu = np.array([s["gross_model"]-SIDE for s in signals])
    fixed = fixed or set()
    w0 = np.asarray(current,float)/nav
    capacity = min(1.,float(w0.sum())+available/nav)
    # Approximate square-root participation impact per traded euro.
    local_vol = np.array([s["risk_local"]/sqrt(252) for s in signals])
    impact = local_vol*np.sqrt(nav/100/np.array(
        [s["metrics"]["daily_turnover_eur"] for s in snapshots]))
    if not all(np.isfinite(v).all() for v in (sigma,mu,impact)):
        raise ValueError("Riesgo o señal no finitos")
    eligible = np.array([not row.get("entry_blocker") for row in signals],float)
    def objective(w):
        trade = w-w0
        distance = np.sqrt(trade**2+1e-16)
        shortfall = max(0.,pace-w@eligible-w0@(1-eligible))
        return (.5*GAMMA*w@sigma@w-mu@w+SIDE*distance.sum()+impact@(distance**1.5)+.1*shortfall**2,
                GAMMA*sigma@w-mu+SIDE*trade/distance+1.5*impact*trade/np.sqrt(distance)-.2*shortfall*eligible)
    bounds = [(w,w) if s["isin"] in fixed else (0.,min(capacity,MAX_WEIGHT)) for w,s in zip(w0,snapshots)]
    for i,metrics in enumerate(signals):
        if metrics.get("entry_blocker") and snapshots[i]["isin"] not in fixed:
            bounds[i] = (0.,min(w0[i],MAX_WEIGHT))
    result = minimize(objective,w0,jac=True,bounds=bounds,
         constraints=[dict(type="ineq",fun=lambda w:capacity-w.sum(),jac=lambda w:-np.ones(len(w)))],
         method="SLSQP",options=dict(ftol=1e-12,maxiter=300))
    success = (result.success and np.isfinite(result.x).all() and result.x.sum()<=capacity+1e-8
               and all(lo-1e-8<=x<=hi+1e-8 for x,(lo,hi) in zip(result.x,bounds))
               and objective(result.x)[0]<=objective(np.minimum(w0,[hi for _,hi in bounds]))[0]+1e-10)
    w = result.x if success else w0
    return {s["isin"]:max(0,round(float(x)*nav)) for s,x in zip(snapshots,w)},dict(
        status="OPTIMAL" if success else "HOLD_SOLVER",risk=sqrt(max(0.,float(w@sigma@w))),
        expected=float(mu@w),turnover=float(abs(w-w0).sum()),gamma=GAMMA)


def check_balance(book):
    held,pending = book["positions"],book["pending"]
    if book.get("policy")==POLICY:
        balance = book.get("opening_cash",book["initial"])
        for event in book["events"][book.get("opening_event",0):]:
            if event["action"] in ("ENTRY","ADD"):
                balance -= event["cents"]
            elif event["action"] in ("TRIM","EXIT"):
                balance += event["cents"]
            if balance<0:
                raise ValueError("Movimiento sin financiación")
        if balance!=book["cash"]:
            raise ValueError("El efectivo no coincide con los movimientos simulados")
    if (book["cash"]<0 or book["cash"]+sum(p["value"] for p in held.values())!=book["nav"]
            or sum(o["budget"] for o in pending.values())>book["cash"]
            or any(p["value"]<0 or p["cost"]<0 for p in held.values())
            or any(o["budget"]<0 for o in pending.values())):
        raise ValueError("La cartera no concilia con el efectivo disponible")


def mark(lot,s):
    view = s["filter_trace"]
    close = view["dates"][-1]
    if close<=lot["day"] or lot["day"] not in view["dates"]:
        return
    points = [p for p in view["raw_points"] if p["date"]>lot["day"]]
    fx = float(s["fx"]["eur_per_unit"])
    change = prod(1+p["value"] for p in points)*fx/lot["fx"]
    if not isfinite(change) or change<=0:
        raise ValueError("Cambio de precio no válido")
    precise = lot.get("precise_value",lot["value"])*change
    lot.update(day=close,sessions=lot["sessions"]+len(points),value=round(precise),precise_value=precise,
               mark_id=s["id"],fx=fx)


def settle(book,latest,day):
    held,pending,events = book["positions"],book["pending"],book["events"]
    latest = {isin:s for isin,s in latest.items() if isin in held or isin in pending
              if s.get("isin")==isin and settlement_ready(s,day)}
    for isin,lot in held.items():
        s = latest.get(isin)
        if s and s["company"]["listing_id"]==lot["listing"] and verified_fx(s):
            mark(lot,s)
    for isin,order in list(pending.items()):
        proof = order.get("significance") or {}
        p = proof.get("adjusted")
        if (not order.get("sell_fraction") and book.get("policy")==POLICY and
                (proof.get("passed") is not True or type(p) not in (int,float) or not 0<=p<=ALPHA
                 or type(proof.get("compounded")) not in (int,float)
                 or not isfinite(proof["compounded"]) or proof["compounded"]<=0)):
            del pending[isin]
            events.append(dict(action="CANCEL",isin=isin,symbol=order["symbol"],day=day,
                               review_day=day,id=order["id"],cents=0,
                               reason="Reserva sin contraste estadístico válido"))
            continue
        # A disconnected feed must not tie up cash or fill a stale buy on return.
        if not order.get("sell_fraction") and (date.fromisoformat(day)-date.fromisoformat(order["signal"])).days>7:
            del pending[isin]
            events.append(dict(action="CANCEL",isin=isin,symbol=order["symbol"],day=day,
                               review_day=day,id=order["id"],cents=0,
                               reason="Reserva de compra caducada tras siete días"))
            continue
        s = latest.get(isin)
        if not s or s["company"]["listing_id"]!=order["listing"] or not verified_fx(s):
            continue
        close = s["filter_trace"]["dates"][-1]
        if close<=order["signal"]:
            continue
        # The decision and its size predate this price. Do not select fills on later returns.
        lot = held.get(isin)
        if lot and lot["day"]!=close:
            continue
        event = dict(isin=isin,symbol=order["symbol"],day=close,review_day=day,id=s["id"],signal_id=order["id"])
        del pending[isin]
        if order.get("sell_fraction"):
            if not lot:
                raise ValueError("Reducción sin posición")
            sold = min(lot["value"],round(lot["value"]*order["sell_fraction"]))
            proceeds = round(sold*(1-SIDE))
            cost = round(lot["cost"]*sold/lot["value"]) if lot["value"] else 0
            book["cash"] += proceeds
            if sold==lot["value"]:
                cost = lot["cost"]
                del held[isin]
            else:
                lot["cost"] -= cost
                lot["precise_value"] = lot.get("precise_value",lot["value"])-sold
                lot["value"] -= sold
            events.append(event|dict(action="EXIT" if isin not in held else "TRIM",cents=proceeds,
                                     fee=sold-proceeds,realized=proceeds-cost))
        else:
            # Compare prices on the signal-day share basis, including subsequent splits.
            anchor = order.get("anchor_day")
            if (anchor not in s["filter_trace"]["dates"] or anchor>order["signal"]
                    or not order.get("max_close_ratio") or not isfinite(order["max_close_ratio"])):
                reason = "Falta referencia de precio de la reserva"
            else:
                growth = prod(1+p["value"] for p in s["filter_trace"]["raw_points"] if p["date"]>anchor)
                reason = ("Cambio de precio inválido" if not isfinite(growth) or growth<=0 else
                          "El cierre alcanza o supera el precio máximo de compra" if growth>=order["max_close_ratio"] else None)
            if reason:
                events.append(event|dict(action="CANCEL",reason=reason,cents=0))
                continue
            spent = order["budget"]
            if spent>book["cash"]:
                raise ValueError("Presupuesto reservado insuficiente")
            invested = round(spent*(1-SIDE))
            book["cash"] -= spent
            position = held.setdefault(isin,dict(symbol=order["symbol"],listing=order["listing"],entry=close,
                day=close,fx=float(s["fx"]["eur_per_unit"]),sessions=0,cost=0,value=0,signal_id=order["id"],mark_id=s["id"]))
            position["precise_value"] = position.get("precise_value",position["value"])+invested
            position["value"] += invested
            position["cost"] += spent
            events.append(event|dict(action="ADD" if lot else "ENTRY",cents=spent,fee=spent-invested))
    book["nav"] = book["cash"]+sum(p["value"] for p in held.values())
    check_balance(book)


def rebalance(book,snapshots,learners,stamp,fx_histories=None):
    '''Called under the account lock. No margin, cash contributions or fabricated fills.'''
    fx_histories = fx_histories or {}
    day = stamp.date().isoformat()
    ordered = sorted(snapshots,key=lambda s:(s["as_of"],s["id"]))
    latest = {s["isin"]:s for s in ordered if s.get("isin")}
    held,pending = book["positions"],book["pending"]
    check_balance(book)
    # Old fixed-horizon orders were never funded. Cancel on policy migration.
    if book.get("policy")!=POLICY:
        for isin,order in pending.items():
            book["events"].append(dict(action="CANCEL",isin=isin,symbol=order["symbol"],day=day,
                id=order["id"],cents=0,reason="Cambio de mandato"))
        pending.clear()
        # The old policy retained a truncated event tail. Start a reconciled ledger
        # at the actual cash balance when migrating an existing trading history.
        if held or book["events"]:
            book.update(opening_cash=book["cash"],opening_event=len(book["events"]))
        book["policy"] = POLICY
    settle(book,latest,day)
    book["unpriced"] = [p["symbol"] for p in held.values() if (stamp.date()-date.fromisoformat(p["day"])).days>5]
    details,assets,signals,values = {},[],[],[]
    tests = {isin:dict(p=None,blocks=0,wins=0) for isin in latest}
    for s in ordered:
        isin = s.get("isin")
        lot = held.get(isin)
        reason = valid_inputs(s)
        if not reason and not settlement_ready(s,day):
            reason = "Serie de precios inválida o caducada"
        if not reason and learners[s["id"]].get("error"):
            reason = "Aprendizaje no disponible"
        if not reason and learners[s["id"]]["through"]>s["filter_trace"]["dates"][-1]:
            reason = "Nuevo cierre pendiente de valoración completa"
        if not reason and latest[isin]["id"]!=s["id"]:
            reason = "Existe un análisis posterior del mismo ISIN"
        if not reason and lot and (lot["listing"]!=s["company"]["listing_id"] or lot["day"]!=s["filter_trace"]["dates"][-1]):
            reason = "Posición sin precio conciliado"
        d = details[s["id"]] = dict(**profile(s),action="HOLD" if lot else "WAIT",simulation_blocker=reason,
            online=learners.get(s["id"]),current_cents=lot["value"] if lot else 0)
        if reason:
            continue
        metrics = signal(s,learners[s["id"]])
        d.update(metrics)
        points = euro_risk_points(s,fx_histories)
        if not points:
            d["simulation_blocker"] = "Histórico de divisa insuficiente para estimar riesgo en EUR"
            continue
        # Do not silently bridge missing FX sessions in the sign test.
        tests[isin] = evidence(points,SIDE,s["filter_trace"]["dates"][-504:])
        d["significance"] = tests[isin]
        local = {p["date"]:p["value"] for p in s["filter_trace"]["raw_points"]}
        d.update(risk_sessions=len(points),risk_eur=float(np.std([p["value"] for p in points],ddof=1)*sqrt(252)),
                 risk_local=float(np.std([local[p["date"]] for p in points],ddof=1)*sqrt(252)),
                 fx_capture=fx_histories.get(s["reporting_currency"],{}).get("capture"))
        value = d["current_cents"]
        if isin in pending:
            order = pending[isin]
            # Reserve the risk of unsettled buys. Do not spend sales before they settle.
            value += order["budget"]
            d.update(action=order["action"],target_cents=order.get("target",value),
                     reserved_styles=order.get("styles",[]),
                     simulation_blocker="Pendiente de un cierre posterior")
        assets.append(s | dict(risk_points=points))
        signals.append(d)
        values.append(value)
    free = book["cash"]-sum(o["budget"] for o in pending.values())
    # If existing exposures cannot be modelled, unknown covariance is not zero.
    known = {s["isin"] for s in assets}
    incomplete = (set(held)|set(pending))-known
    if incomplete:
        free = 0
    adjust(tests)
    compare_peers(assets,tests,SIDE)
    for d in signals:
        if not d["significance"]["passed"] and not d.get("entry_blocker"):
            d["entry_blocker"] = ("Evidencia insuficiente en EUR" if d["significance"]["p"] is None
                                  else "p ajustado superior a 0,05")
        if not d.get("entry_blocker") and (d["significance"]["compounded"] or 0)<=0:
            d["entry_blocker"] = "Rentabilidad neta compuesta no positiva"
    schedule = deployment(book,day)
    targets,diagnostic = optimize(assets,signals,values,book["nav"],free,set(pending),
                                  schedule["pace"]/max(1,book["nav"]))
    buys = {}
    for s in assets:
        isin = s["isin"]
        d = details[s["id"]]
        if isin in pending:
            continue
        goal = targets[isin]
        d["target_cents"] = goal
        delta = goal-d["current_cents"]
        # Do not keep replenishing the entry fee with tiny orders.
        if goal and d["current_cents"] and abs(delta)<max(1,round(.0005*book["nav"])):
            d.update(target_cents=d["current_cents"],simulation_blocker=d.get("entry_blocker") or "Ajuste inferior a 5 pb")
            continue
        if delta>0 and (d.get("entry_blocker") or not d["significance"]["passed"]):
            d.update(target_cents=d["current_cents"],simulation_blocker=d["entry_blocker"])
            continue
        if delta>0:
            buys[isin] = delta
        elif delta<0:
            d["action"] = "TRIM" if goal else "EXIT"
            pending[isin] = dict(symbol=s["symbol"],listing=s["company"]["listing_id"],signal=day,
                action=d["action"],target=goal,budget=0,sell_fraction=-delta/d["current_cents"],id=s["id"])
        else:
            d["simulation_blocker"] = ("Optimización sin convergencia" if diagnostic["status"]=="HOLD_SOLVER"
                else d.get("entry_blocker") or ("Mantener posición" if isin in held else "Sin mejora estimada frente a caja o cartera"))
    total = sum(buys.values())
    for isin,amount in buys.items():
        s = latest[isin]
        d = details[s["id"]]
        budget = min(amount,amount*free//total,max(0,int(MAX_WEIGHT*book["nav"])-d["current_cents"]))
        if not budget:
            d["simulation_blocker"] = "Riesgo pendiente de actualizar" if incomplete else "Esperando efectivo liquidado"
            continue
        anchor_day = s["filter_trace"]["dates"][-1]
        marks = s.get("sparkline") or []
        if not marks or marks[-1]["date"]!=anchor_day or not marks[-1]["close"]>0:
            d.update(target_cents=d["current_cents"],simulation_blocker="Falta cierre de referencia para la entrada")
            continue
        d["target_cents"] = d["current_cents"]+budget
        d["action"] = "OVERWEIGHT" if isin in held else "BUY"
        pending[isin] = dict(symbol=s["symbol"],listing=s["company"]["listing_id"],signal=day,
                             action=d["action"],target=d["current_cents"]+budget,budget=budget,id=s["id"],
                             styles=d["styles"],strategy=d["strategy"],significance=d["significance"],
                             anchor_day=anchor_day,max_close_ratio=d["entry_ceiling"]/marks[-1]["close"])
    if not book["unpriced"]:
        if book["history"] and book["history"][-1]["day"]==day:
            book["history"].pop()
        book["history"].append(dict(day=day,nav=book["nav"]))
    book["deployment"] = deployment(book,day)
    diagnostic["currency"] = "EUR"
    diagnostic["incomplete"] = sorted(incomplete)
    book.update(updated_at=stamp.isoformat(),optimizer=diagnostic)
    check_balance(book)
    return details
