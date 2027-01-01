from dataclasses import dataclass
from math import sqrt

import numpy as np

from finding_alphas.research.risk import empirical_tail

from .policy import REGION_LIMITS, STYLE_LIMITS
from .mandate import MAX_EQUITY_WEIGHT, MAX_POSITION_WEIGHT, ENTRY_WEIGHT
from .valuation_checks import MAX_DECISION_UPSIDE, anomalous_valuation


POLICY = "PAPER_ADAPTIVE_QUANT_2"
TOTAL_TURNOVER = .06
TAIL_CONFIDENCE = .95
TAIL_AVERSION = 2.0  # Utility penalty per unit of DAILY ES; no square-root annualisation of tails.
TRADE_COST = .005
MIN_DAILY_OBSERVATIONS = 80
ACCOUNT_STOP = .08
INDIVIDUAL_LIMIT = MAX_POSITION_WEIGHT
ENTRY_LIMIT = ENTRY_WEIGHT
REBALANCE_GAP = .015
SECTOR_LIMIT = .25
BETA_BAND = (.7, 1.1)


@dataclass(frozen=True)
class Candidate:
    symbol: str
    region: str
    style: str
    weight: float
    limit: float
    expected_score: float
    fixed: bool = False
    minimum: float = 0
    sector: str = ""
    beta: float | None = None


def sleeve_limit(fraction):
    """All concentration limits use total net NAV, the same basis as the mandate."""
    return fraction


def score(snapshot, current_price):
    if anomalous_valuation(snapshot):
        return None
    market = float(snapshot["quote"]["price"])
    value = snapshot["valuation"]
    volatility = snapshot["risks"].get("annualized_volatility")
    if (volatility is None or value.get("upside") is None
            or not np.isfinite([market,current_price,volatility,value["upside"]]).all()
            or min(market,current_price)<=0 or volatility<0):
        return None
    relative = current_price/market
    upside = (1+value["upside"])/relative-1
    if not -1 <= upside <= MAX_DECISION_UPSIDE:
        return None
    settings = value.get("uncertainty") or {}
    p10 = settings.get("p10")
    # Compare in reporting currency before applying the observed quotation-price change.
    comparison = value.get("assumptions", {}).get("comparison_price")
    if comparison is None and snapshot.get("reporting_currency")==snapshot["quote"]["currency"]:
        comparison = market
    downside = p10/(comparison*relative)-1 if p10 is not None and comparison and comparison>0 else None
    observed_momentum = (snapshot.get("signals") or {}).get("return_63")
    momentum = observed_momentum if observed_momentum is not None else 0
    dispersion = settings.get("relative_interval_width")
    if dispersion is None and settings.get("p90") is not None and p10 is not None and comparison:
        dispersion = (settings["p90"]-p10)/max(abs(settings.get("p50") or 0),comparison)
    # Missing economic uncertainty is penalised; numerical Monte Carlo convergence is not risk.
    missing_dispersion = dispersion is None
    dispersion = 1.0 if missing_dispersion else dispersion
    if not np.isfinite([momentum,dispersion,downside if downside is not None else 0]).all() or dispersion < 0:
        return None
    sector_adjustment = float(np.clip((snapshot.get("peer_context") or {}).get("score_adjustment",0),-.02,.02))
    contributions = dict(valuation=float(.37*np.clip(upside,-.65,.70)),
        momentum=float(.16*np.clip(momentum,-.40,.35)),
        downside=float(.09*np.clip(downside if downside is not None else 0,-.85,0)),
        volatility=-.075*min(float(volatility),1.2), dispersion=-.08*min(float(dispersion),.40),
        sector=sector_adjustment)
    raw = sum(contributions.values())
    base_score = float(np.clip(raw,-.45,.30))
    missing = [key for key,absent in (("momentum",observed_momentum is None),("downside",downside is None),
                                      ("dispersion",missing_dispersion)) if absent]
    return dict(score=base_score, upside=float(upside), momentum=float(momentum),
                annual_vol=float(volatility), p10_upside=float(downside) if downside is not None else None,
                model_dispersion=float(dispersion),signal_version=POLICY,
                sector_quality_adjustment=sector_adjustment,
                score_breakdown=dict(contributions=contributions, before_limits=raw, base_score=base_score,
                                     limit_adjustment=base_score-raw, substituted_inputs=missing),
                interpretation="Utilidad heurística; no rentabilidad esperada ni probabilidad")


def tail_risk(returns, weights):
    pnl = -(returns @ np.asarray(weights))
    quantile, shortfall = empirical_tail(pnl, TAIL_CONFIDENCE)
    return dict(var95_daily=quantile,es95_daily=shortfall,
                annualized_volatility=float(np.std(pnl,ddof=1)*sqrt(252)))


def factor_limits(assets):
    sector_caps = [(np.array([a.sector == sector for a in assets]), SECTOR_LIMIT)
                   for sector in sorted({a.sector for a in assets if a.sector})]
    beta = [a.beta for a in assets]
    if all(b is not None and np.isfinite(b) for b in beta):
        # Cash is an explicit risk override. The beta band applies to the invested sleeve.
        beta = np.asarray(beta)
        return sector_caps + [(BETA_BAND[0]-beta, 0.), (beta-BETA_BAND[1], 0.)]
    return sector_caps


def optimize(assets,returns,*,locked_weight=0,locked_region=None,locked_style=None,block_new=False,
             equity_target=None,turnover_budget=None,equity_cap=1.):
    from scipy.optimize import linprog
    from scipy import sparse
    from .adaptive_risk import conditional_scenarios

    returns = np.asarray(returns, dtype=float)
    if returns.ndim != 2:
        raise ValueError("Se necesita una matriz de retornos ordenados.")
    m,n = returns.shape
    if n!=len(assets) or not n or m<MIN_DAILY_OBSERVATIONS or not np.isfinite(returns).all():
        raise ValueError("Histórico común insuficiente para el optimizador.")
    locked_region = locked_region or {}
    locked_style = locked_style or {}
    if locked_weight > 1e-10:
        raise ValueError("Las posiciones inmóviles necesitan escenarios; no basta con reservar su peso.")
    old = np.array([row.weight for row in assets])
    wanted = np.array([row.expected_score for row in assets])
    if (not np.isfinite(old).all() or not np.isfinite(wanted).all() or (old<0).any()
            or len({row.symbol for row in assets})!=n
            or any(not np.isfinite(row.limit) or row.limit<0 for row in assets)):
        raise ValueError("Pesos o señales fuera de dominio.")
    conditional, adaptive = conditional_scenarios(returns)
    # Sparse LP: w, worst ES q, two independent VaR thresholds, two sets of
    # scenario excesses, absolute trades. Memory grows linearly in observations.
    width = n+3+2*m+n
    padding = width-2*n
    eye = sparse.eye(n, format="csr")
    distributions = (returns, conditional)
    scenario_rows = []
    for k, distribution in enumerate(distributions):
        thresholds = np.zeros((m, 2))
        thresholds[:, k] = -1
        excesses = [sparse.csr_matrix((m,m)), sparse.csr_matrix((m,m))]
        excesses[k] = -sparse.eye(m, format="csr")
        scenario_rows.append(sparse.hstack([-sparse.csr_matrix(distribution), sparse.csr_matrix((m,1)),
            sparse.csr_matrix(thresholds), *excesses, sparse.csr_matrix((m,n))], format="csr"))
    tails = np.zeros((2, width))
    for k in range(2):
        tails[k, n] = -1
        tails[k, n+1+k] = 1
        tails[k, n+3+k*m:n+3+(k+1)*m] = 1/((1-TAIL_CONFIDENCE)*m)
    trades_up = sparse.hstack([eye,sparse.csr_matrix((n,padding)),-eye], format="csr")
    trades_down = sparse.hstack([-eye,sparse.csr_matrix((n,padding)),-eye], format="csr")
    budget_rows, budgets = [], []
    for mask,budget in [
        (np.ones(n),MAX_EQUITY_WEIGHT*equity_cap-locked_weight),
        *(([row.region==key for row in assets],sleeve_limit(limit)-locked_region.get(key,0)) for key,limit in REGION_LIMITS.items()),
        *(([row.style==key for row in assets],sleeve_limit(limit)-locked_style.get(key,0)) for key,limit in STYLE_LIMITS.items()),
        *factor_limits(assets),
    ]:
        budget_rows.append(np.r_[np.array(mask,dtype=float),np.zeros(width-n)])
        # A closed market can prevent reducing an existing breach. Freeze it, forbid additions.
        fixed = sum(row.weight*component for row,component in zip(assets,mask) if row.fixed)
        budgets.append(max(0,budget,fixed))
    turnover = np.r_[np.zeros(width-n),np.ones(n)]
    upper = [row.weight if row.fixed else min(row.weight,row.limit) if block_new else row.limit for row in assets]
    bounds = [(row.weight if row.fixed else min(row.minimum,limit),limit)
              for row,limit in zip(assets,upper)]
    constraints = sparse.vstack([*scenario_rows,sparse.csr_matrix(tails),trades_up,trades_down,
                                 sparse.csr_matrix(np.asarray(budget_rows))], format="csr")
    rhs = np.r_[np.zeros(2*m+2),old,-old,budgets]
    all_bounds = [*bounds,(0,None),(None,None),(None,None),*([(0,None)]*(2*m+n))]
    # Find exact necessary turnover across intersecting caps. A largest-single-breach
    # estimate can be too small and otherwise leave an over-limit portfolio frozen.
    feasible = linprog(c=turnover,A_ub=constraints,b_ub=rhs,
                       bounds=all_bounds,method="highs")
    relaxed_holding_floors = []
    if feasible.status == 2:
        # Recent theses provide retention preferences. Hard portfolio limits can
        # require a reduction before the retention period has expired.
        relaxed_holding_floors = [a.symbol for a, (floor, _) in zip(assets,bounds) if not a.fixed and floor > 0]
        if relaxed_holding_floors:
            all_bounds[:n] = [(a.weight if a.fixed else 0.,limit) for a,limit in zip(assets,upper)]
            feasible = linprog(c=turnover,A_ub=constraints,b_ub=rhs,bounds=all_bounds,method="highs")
    if not feasible.success:
        return None
    turnover_limit = max(TOTAL_TURNOVER if turnover_budget is None else turnover_budget,float(feasible.fun)+1e-8)
    active_constraints = sparse.vstack([constraints,sparse.csr_matrix(turnover)], format="csr")
    active_rhs = np.r_[rhs,turnover_limit]
    attainable = None
    deployed_target = None
    if equity_target is not None and not block_new:
        capacity = linprog(c=np.r_[-np.ones(n),np.zeros(width-n)],A_ub=active_constraints,
                           b_ub=active_rhs,bounds=all_bounds,method="highs")
        if not capacity.success:
            return None
        attainable = float(capacity.x[:n].sum())
        deployed_target = min(max(0,equity_target),attainable)
        active_constraints = sparse.vstack([active_constraints,
            sparse.csr_matrix(np.r_[-np.ones(n),np.zeros(width-n)])], format="csr")
        active_rhs = np.r_[active_rhs,-deployed_target]
    solution = linprog(
        c=np.r_[-wanted, TAIL_AVERSION, np.zeros(2+2*m),
                np.full(n,TRADE_COST)],
        A_ub=active_constraints,b_ub=active_rhs,
        bounds=all_bounds,method="highs",
    )
    if not solution.success:
        return None
    weights = np.maximum(0,solution.x[:n])
    adaptive.update(symbols=[row.symbol for row in assets],
                    current_conditional_risk=tail_risk(conditional,old),
                    target_conditional_risk=tail_risk(conditional,weights),
                    current_worst_es95=max(tail_risk(returns,old)["es95_daily"],tail_risk(conditional,old)["es95_daily"]),
                    target_worst_es95=max(tail_risk(returns,weights)["es95_daily"],tail_risk(conditional,weights)["es95_daily"]),
                    constraint_nonzeros=int(active_constraints.nnz))
    return dict(weights={row.symbol:float(w) for row,w in zip(assets,weights)},
                current_risk=tail_risk(returns,old),target_risk=tail_risk(returns,weights),
                score_current=float(wanted@old),score_target=float(wanted@weights),
                turnover=float(np.abs(weights-old).sum()), observations=m,method="Peor CVaR 95% histórico y condicional; LP disperso",
                adaptive_risk=adaptive,
                required_turnover=float(feasible.fun),turnover_limit=turnover_limit,
                relaxed_holding_floors=relaxed_holding_floors,
                risk_scope="Todas las posiciones, incluidas las inmóviles",
                fixed_symbols=[row.symbol for row in assets if row.fixed],
                objective_basis="Utilidad heurística calibrable - 2 × peor ES por intervalo - penalización de rotación",
                limits_basis="NAV neto total; máximo por posición 15,5%",
                deployment_target=equity_target,attainable_equity_weight=attainable,
                deployment_capacity_gap=max(0,equity_target-attainable) if attainable is not None else None,
                economic_validation="UNVALIDATED_OUT_OF_SAMPLE")
