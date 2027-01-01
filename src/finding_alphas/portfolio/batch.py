"""Joint integer purchase sizing around risk-optimised targets, with exact verification."""
from decimal import Decimal

import numpy as np
from scipy.optimize import Bounds,LinearConstraint,milp

from .adaptive_risk import MAX_DAILY_CVAR, TARGET_ANNUAL_VOLATILITY
from .allocation import BETA_BAND, ENTRY_LIMIT,INDIVIDUAL_LIMIT,MAX_EQUITY_WEIGHT,REBALANCE_GAP,SECTOR_LIMIT,tail_risk
from .capital import affordable_buy_units,trade_amount
from .capital_decision import assess_order
from .ledger import MIN_PURCHASE_CENTS,MAX_ORDER_UNITS,whole_shares
from .mandate import minimum_cash_cents
from .policy import REGION_LIMITS,STYLE_LIMITS
from .policy import entry_price_proof


BATCH_VERSION = "joint-whole-shares-1"
MAX_ENTRY_ROUNDING_WEIGHT = .004


def purchase_size(unit, units):
    _, amount, fee = trade_amount(unit, units, is_buy=True)
    return dict(units=units,gross_cents=amount,fees_cents=fee,total_cents=amount+fee,
                market_cents=int((unit*units*100).quantize(Decimal(1))))


def ticket_risk(symbol, order, exposure, risk_context, equity_cap, target_weight):
    assets, returns = risk_context
    symbols = [asset.symbol for asset in assets]
    if not exposure or symbol not in symbols or set(exposure["symbols"])-set(symbols):
        return None
    capital = exposure["capital"] - (order["total_cents"]-order["market_cents"])
    if capital<=0:
        return None
    member = assets[symbols.index(symbol)]
    extra = order["market_cents"]/exposure["capital"]-target_weight
    if member.fixed or not 0<extra<=MAX_ENTRY_ROUNDING_WEIGHT or order["total_cents"]>min(member.limit,ENTRY_LIMIT)*capital:
        return None
    weights = np.array([(exposure["symbols"].get(name,0) + (order["market_cents"] if name==symbol else 0))/capital
                        for name in symbols])
    equity = float(weights.sum())
    cap = min(MAX_EQUITY_WEIGHT,MAX_EQUITY_WEIGHT*equity_cap)
    if equity>cap or any(weight>INDIVIDUAL_LIMIT for weight in weights):
        return None
    betas = [asset.beta for asset in assets]
    if all(beta is not None and np.isfinite(beta) for beta in betas):
        beta = float(weights@betas)/equity
        if not BETA_BAND[0]<=beta<=BETA_BAND[1]:
            return None
    recent = tail_risk(returns[-20:],weights)
    es = max(recent["es95_daily"],tail_risk(returns,weights)["es95_daily"])
    if recent["annualized_volatility"]>TARGET_ANNUAL_VOLATILITY or es>=MAX_DAILY_CVAR:
        return None
    return dict(recent_annualized_volatility=recent["annualized_volatility"],es95_daily=es,equity_weight=equity,equity_cap=cap,
                extra_weight=extra,limit=MAX_ENTRY_ROUNDING_WEIGHT,original_target_weight=target_weight)


def try_minimum_entry(plans, exposure, available, budget, clock, risk_context, equity_cap):
    """Try one near-ticket entry when the continuous target cannot fund a whole lot."""
    from .settlement import order_quote_reason

    caps = {asset.symbol:asset.limit for asset in risk_context[0] if not asset.fixed}
    for plan in sorted(plans,key=lambda row:(-row["metrics"]["score"],row["symbol"])):
        symbol = plan["symbol"]
        if plan["current_units"] or symbol not in caps or order_quote_reason(plan["mark"],clock):
            continue
        capital = exposure["capital"]
        unit = Decimal(plan["mark"]["unit_eur"])
        order = purchase_size(unit,whole_shares(MIN_PURCHASE_CENTS,unit))
        wanted = plan["desired_weight"]
        ceiling = min(caps[symbol],ENTRY_LIMIT)
        proof = ticket_risk(symbol,order,exposure,risk_context,equity_cap,wanted)
        if proof is None:
            continue
        entry = plan | dict(desired_weight=order["market_cents"]/capital,
                            allocation_limit=min(ceiling,(order["total_cents"]+1)/capital))
        batch = solve_purchases([entry],exposure,available,budget,clock=clock)
        if batch["orders"].get(symbol)==order:
            plan["ticket_rounding"] = proof
            if entry.get("capital_decision"):
                plan["capital_decision"]=entry["capital_decision"]
            return batch | dict(rounded_entry=symbol)
    return None


def smaller_economic_order(plan,unit,minimum,maximum,exposure,orders,clock):
    """Find a smaller positive lot, then keep the largest verified size found."""
    def acceptable(units):
        order = purchase_size(unit,units)
        if "entry_price_ceiling" in plan and not entry_price_proof(plan["entry_price_ceiling"],plan["mark"],
                total_cents=order["total_cents"],units=units)["allowed"]:
            return False
        return assess_order(plan,units,exposure,other_orders=orders,clock=clock,
                            research_only=bool(plan.get("research_only")))["allowed"]

    upper, probe = maximum, maximum
    while probe>=minimum:
        if acceptable(probe):
            lower = probe
            while lower<upper:
                middle = (lower+upper+1)//2
                if acceptable(middle):
                    lower = middle
                else:
                    upper = middle-1
            return purchase_size(unit,lower)
        upper = probe-1
        if upper<minimum:
            break
        probe = max(minimum,probe//2)
    return None


def solve_purchases(plans,exposure,available_cents,budget_cents,*,clock=None):
    """MIP units/buy flags/fees/deviations. Final acceptance uses ledger rounding."""
    result = dict(version=BATCH_VERSION,method="MILP de acciones enteras, tickets, gastos y límites conjuntos",
                  status="NO_PURCHASE_CAPACITY",orders={},budget_cents=max(0,int(budget_cents)),
                  interpretation="Ajuste conjunto a pesos de modelo; no rentabilidad esperada")
    if not exposure or min(exposure["capital"],available_cents,budget_cents)<=0:
        return result
    capital = exposure["capital"]
    intents = []
    blockers = result["purchase_blockers"] = {}
    for plan in sorted(plans,key=lambda p:p["symbol"]):
        desired = plan.get("desired_weight")
        if (desired is None or not plan.get("mark") or not plan.get("purchase_allowed")
                or desired<=plan.get("current_weight",0)+1e-10):
            continue
        unit = Decimal(plan["mark"]["unit_eur"])
        if not unit.is_finite() or unit<=0:
            continue
        held_value = exposure["symbols"].get(plan["symbol"],0)
        cap = min(INDIVIDUAL_LIMIT if plan["current_units"] else ENTRY_LIMIT,
                  plan.get("allocation_limit",INDIVIDUAL_LIMIT),desired+REBALANCE_GAP+float(unit*100/capital))
        headroom = max(0,min(int(cap*capital)-held_value,plan.get("liquidity_budget_cents",0),budget_cents))
        maximum = affordable_buy_units(unit,min(MAX_ORDER_UNITS,int(headroom/(unit*100))),headroom)
        minimum = whole_shares(MIN_PURCHASE_CENTS,unit)
        if maximum<minimum:
            ticket = purchase_size(unit,minimum)["total_cents"]
            blockers[plan["symbol"]] = ("TICKET_EXCEEDS_TARGET" if ticket>int(cap*capital)-held_value else
                "TICKET_EXCEEDS_LIQUIDITY" if ticket>plan.get("liquidity_budget_cents",0) else "TICKET_EXCEEDS_BUDGET")
            continue
        intents.append((plan,unit,minimum,maximum))
    n = len(intents)
    if not n:
        return result
    # Normalise all monetary constraints by current NAV. Variables: n units,
    # n binary trade flags, n fees/NAV, n absolute tracking deviations/NAV.
    market = np.array([float(unit*100)/capital for _,unit,_,_ in intents])
    gross = market*1.001
    drag = gross-market
    current = np.array([exposure["symbols"].get(p["symbol"],0)/capital for p,_,_,_ in intents])
    target = np.array([p["desired_weight"] for p,_,_,_ in intents])
    eye = np.eye(n)
    rows,rhs = [],[]
    def constraint(units=None,flags=None,fees=None,deviations=None,bound=0):
        rows.append(np.r_[np.zeros(n) if units is None else units,np.zeros(n) if flags is None else flags,
                          np.zeros(n) if fees is None else fees,np.zeros(n) if deviations is None else deviations])
        rhs.append(bound)
    for i,(plan,unit,minimum,maximum) in enumerate(intents):
        e = eye[i]
        constraint(e,-maximum*e,bound=0)
        constraint(-e,minimum*e,bound=0)
        # Two cents cover the ledger's final gross and fee rounding, not per-share rounding.
        constraint(flags=(52/capital)*e,fees=-e)
        constraint(units=(gross[i]*.001)*e,flags=(2/capital)*e,fees=-e)
        constraint(market[i]*e,deviations=-e,bound=target[i]-current[i])
        constraint(-market[i]*e,deviations=-e,bound=current[i]-target[i])
        constraint(gross[i]*e,fees=e,bound=plan.get("liquidity_budget_cents",0)/capital)
    constraint(gross,fees=np.ones(n),bound=budget_cents/capital)
    constraint(gross-(1-MAX_EQUITY_WEIGHT)*drag,fees=np.full(n,MAX_EQUITY_WEIGHT),
               bound=available_cents/capital-(1-MAX_EQUITY_WEIGHT))
    caps = [(np.ones(n),MAX_EQUITY_WEIGHT,exposure["total"])]
    caps += [(np.array([p["region"]==key for p,_,_,_ in intents]),limit,exposure["regions"].get(key,0))
             for key,limit in REGION_LIMITS.items()]
    caps += [(np.array([p["style"]==key for p,_,_,_ in intents]),limit,exposure["styles"].get(key,0))
             for key,limit in STYLE_LIMITS.items()]
    sectors = exposure.get("sectors", {})
    caps += [(np.array([p.get("sector")==key for p,_,_,_ in intents]),SECTOR_LIMIT,sectors.get(key,0))
             for key in sorted({p["sector"] for p,_,_,_ in intents if p.get("sector")} | set(sectors))]
    for symbol,value in exposure["symbols"].items():
        mask = np.array([p["symbol"]==symbol for p,_,_,_ in intents])
        caps.append((mask,INDIVIDUAL_LIMIT,value))
    for i,(p,_,_,_) in enumerate(intents):
        if p["symbol"] not in exposure["symbols"]:
            caps.append((eye[i],ENTRY_LIMIT,0))
    for mask,limit,used in caps:
        # Costs enter both used capacity and the post-cost NAV denominator.
        constraint(mask*gross+limit*drag,fees=mask+limit,bound=limit-used/capital)
    wanted = np.array([max(0,p["metrics"]["score"]) for p,_,_,_ in intents])
    objective = np.r_[-.1*wanted*market,np.full(n,1e-9),np.full(n,.1),np.ones(n)]
    upper = np.r_[[row[3] for row in intents],np.ones(n),np.full(2*n,np.inf)]
    solution = milp(objective,integrality=np.r_[np.ones(2*n),np.zeros(2*n)],
        bounds=Bounds(np.zeros(4*n),upper),constraints=LinearConstraint(np.asarray(rows),-np.inf,np.asarray(rhs)),
        options={"time_limit":3.0,"mip_rel_gap":.001})
    result |= dict(status="NO_FEASIBLE_BATCH",candidates=n,solver_status=int(solution.status))
    if solution.x is None:
        return result
    orders = {}
    for i,(p,unit,minimum,maximum) in enumerate(intents):
        units = int(round(solution.x[i]))
        if not units:
            continue
        if not minimum<=units<=maximum:
            return result | {"status":"ROUNDING_VERIFICATION_FAILED"}
        order = purchase_size(unit,units)
        if "entry_price_ceiling" in p:
            price = entry_price_proof(p["entry_price_ceiling"],p["mark"],
                                      total_cents=order["total_cents"],units=units)
            p["entry_price"] = price
            if not price["allowed"]:
                blockers[p["symbol"]] = price["reason"]
                continue
        orders[p["symbol"]] = order
    # Minimum tickets and integer rounding can turn a positive continuous edge
    # into a negative purchase. Recheck the actual batch, including correlations.
    economics={}
    rejected=set()
    resized=set()
    intent_by_symbol = {p["symbol"]:(p,unit,minimum) for p,unit,minimum,_ in intents}
    while orders:
        failures=set()
        for p,_,_,_ in intents:
            order=orders.get(p["symbol"])
            if not order:continue
            proof=assess_order(p,order["units"],exposure,other_orders=orders,clock=clock,
                               research_only=bool(p.get("research_only")))
            economics[p["symbol"]]=proof
            p["capital_decision"]=proof
            if not proof["allowed"]:failures.add(p["symbol"])
        if not failures:break
        # Reassess other orders after removing or reducing the weakest one.
        # Several correlated orders can fail together even though a subset works.
        symbol = min(failures,key=lambda s:(economics[s].get("certainty_equivalent_eur")
                    if economics[s].get("certainty_equivalent_eur") is not None else float("-inf"),s))
        plan,unit,minimum = intent_by_symbol[symbol]
        smaller = (smaller_economic_order(plan,unit,minimum,orders[symbol]["units"]-1,exposure,orders,clock)
                   if symbol not in resized and economics[symbol]["status"]=="NONPOSITIVE_MARGINAL_UTILITY" else None)
        if smaller:
            orders[symbol] = smaller
            if "entry_price_ceiling" in plan:
                plan["entry_price"] = entry_price_proof(plan["entry_price_ceiling"],plan["mark"],
                    total_cents=smaller["total_cents"],units=smaller["units"])
            resized.add(symbol)
        else:
            del orders[symbol]
            rejected.add(symbol)
    result["capital_decisions"]=economics
    result["economic_rejections"]=sorted(rejected)
    result["economic_size_reductions"]=sorted(resized & orders.keys())
    spend = sum(o["total_cents"] for o in orders.values())
    friction = sum(o["total_cents"]-o["market_cents"] for o in orders.values())
    post_nav = capital-friction
    if spend>min(budget_cents,available_cents) or available_cents-spend<minimum_cash_cents(post_nav):
        return result | {"status":"CASH_VERIFICATION_FAILED"}
    for mask,limit,used in caps:
        increase = sum(orders.get(p["symbol"],{}).get("total_cents",0) for selected,(p,_,_,_) in zip(mask,intents) if selected)
        if used+increase>limit*post_nav+1e-6:
            return result | {"status":"CONCENTRATION_VERIFICATION_FAILED"}
    return result | dict(status="ALLOCATED" if orders else "HOLD",orders=orders,spend_cents=spend,
        unused_budget_cents=budget_cents-spend,friction_cents=friction,
        solver_gap=float(solution.mip_gap) if getattr(solution,"mip_gap",None) is not None else None)


def apply_purchases(plans,batch,capital):
    for plan in plans:
        if plan.get("desired_weight") is None or not plan.get("purchase_allowed"):
            continue
        order = batch["orders"].get(plan["symbol"])
        plan.pop("purchase_preview",None)
        plan.pop("execution_schedule",None)
        prior_blocker = plan.pop("purchase_blocker",None)
        plan["reasons"] = [r for r in plan["reasons"] if r not in {"JOINT_INTEGER_ALLOCATION","LIMITED_TICKET_ROUNDING",prior_blocker}]
        if order:
            plan.update(action="OVERWEIGHT" if plan["current_units"] else "BUY",
                target_units=plan["current_units"]+order["units"],purchase_preview=order,
                target_weight=float(Decimal(plan["mark"]["unit_eur"])*100*(plan["current_units"]+order["units"])/capital))
            plan["reasons"].append("JOINT_INTEGER_ALLOCATION")
            if plan.get("ticket_rounding"):
                plan["reasons"].append("LIMITED_TICKET_ROUNDING")
            from finding_alphas.research.quant_execution import almgren_chriss
            plan["execution_schedule"]=almgren_chriss(order["units"],unit_eur=float(plan["mark"]["unit_eur"]))
        else:
            plan.update(action="HOLD" if plan["current_units"] else "WAIT",target_units=plan["current_units"],
                        target_weight=plan.get("current_weight",0))
            blocker = batch.get("purchase_blockers",{}).get(plan["symbol"],"JOINT_BUDGET_OR_TICKET")
            if plan["symbol"] in batch.get("economic_rejections",[]):
                blocker = "MARGINAL_CAPITAL_NOT_JUSTIFIED"
            plan["purchase_blocker"] = blocker
            plan["reasons"].append(blocker)
