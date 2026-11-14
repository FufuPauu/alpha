"""Shared scenario P&L, loss VaR/ES and fund/portfolio accounting."""
import numpy as np


def _finite_number(value):
    """Keep Decimal precision for NAV; scenario arrays deliberately use float64."""
    if isinstance(value,(bool,np.bool_)):return False
    if hasattr(value,"is_finite"):return bool(value.is_finite())
    if isinstance(value,(int,np.integer)):return True
    try:return bool(np.isfinite(float(value)))
    except (TypeError,ValueError,OverflowError):return False


def loss_risk(pnl, confidence=.95):
    """Historical/scenario risk of losses, equally weighted observations.

    VaR is the generalized inverse empirical CDF. ES is the integrated worst
    (1-confidence) probability mass, with a fractional boundary observation.
    It is not the mean of all values tied at/above an interpolated quantile.
    Negative VaR/ES denote gains, not an unavailable or zero risk observation.
    """
    pnl = np.asarray(pnl, dtype=np.float64)
    if pnl.ndim != 1 or len(pnl) < 2 or not np.all(np.isfinite(pnl)) or not 0 < confidence < 1:
        raise ValueError("Finite scenario P&L and confidence in (0,1) required")
    loss = -pnl
    var = float(np.quantile(loss, confidence, method="inverted_cdf"))
    ordered=np.sort(loss)[::-1]
    mass=len(loss)*(1-confidence)
    nearest=round(mass)
    if nearest>=1 and abs(mass-nearest)<=8*np.finfo(np.float64).eps*len(loss):mass=float(nearest)
    whole=int(np.floor(mass));fraction=mass-whole
    selected=ordered[:whole+(fraction>0)]
    weights=np.full(len(selected),1/mass,dtype=np.float64)
    if fraction>0:weights[-1]=fraction/mass
    # A scaled convex average avoids overflow when all finite losses are large.
    scale=float(np.max(np.abs(selected)))
    normalized=selected/scale if scale>0 else selected
    average=float(np.dot(normalized,weights))
    es=float(np.clip(average,normalized.min(),normalized.max())*scale) if scale>0 else 0.
    return dict(var_loss=var, expected_shortfall_loss=es, confidence=confidence,
                observations=len(loss),tail_observations=int(np.ceil(mass)),effective_tail_mass=mass,
                definition="Empirical inverse-CDF VaR; ES integrates the worst exact tail probability, with a fractional boundary observation",
                estimation_status="LIMITED_TAIL_SAMPLE" if mass<20 else "HISTORICAL_SAMPLE",
                sample_qualification="Tail sample size is not independent information or a calibrated future loss distribution; serial dependence reduces effective information")


def portfolio_pnl(positions, prices, scenario_prices, base_currency, fx=None):
    """Fixed FX conversion; include FX scenarios separately for currency risk."""
    fx = fx or {}
    total = None
    for position in positions:
        instrument = position.instrument
        rate = 1. if instrument.currency == base_currency else fx.get(instrument.currency)
        if rate is None or not _finite_number(rate) or rate <= 0:
            raise ValueError("Explicit positive FX conversion required")
        if not _finite_number(position.quantity) or not _finite_number(position.multiplier) or position.multiplier<=0:
            raise ValueError("Finite signed quantity and positive finite multiplier required")
        reference=prices[instrument.identifier]
        if not _finite_number(reference):raise ValueError("Finite reference price required")
        try:
            quantity,multiplier,fx_rate=(float(position.quantity),float(position.multiplier),float(rate))
            if not np.isfinite([quantity,multiplier,fx_rate]).all():raise ValueError("Position or FX exceeds float64 scenario range")
        except (OverflowError,TypeError) as exc:raise ValueError("Position or FX exceeds float64 scenario range") from exc
        with np.errstate(over="ignore",invalid="ignore"):
            change = np.asarray(scenario_prices[instrument.identifier],dtype=np.float64)-float(reference)
        if not np.all(np.isfinite(change)) or change.ndim != 1:
            raise ValueError("Finite one-dimensional scenarios required")
        with np.errstate(over="ignore",invalid="ignore"):
            pnl = quantity*multiplier*change*fx_rate
        if not np.isfinite(pnl).all():raise ValueError("Scenario P&L exceeds finite numerical range")
        if total is not None and total.shape != pnl.shape:
            raise ValueError("All instruments require the same scenario count")
        with np.errstate(over="ignore",invalid="ignore"):total = pnl if total is None else total+pnl
        if not np.isfinite(total).all():raise ValueError("Portfolio P&L exceeds finite numerical range")
    if total is None:
        raise ValueError("At least one position required")
    return total


def fund_nav(assets, liabilities, units):
    """Decimal-safe NAV using common-currency assets and liabilities."""
    assets,liabilities=list(assets),list(liabilities)
    if not _finite_number(units) or units <= 0 or not all(_finite_number(v) for v in assets+liabilities):
        raise ValueError("Finite asset/liability amounts and positive finite units required")
    value=(sum(assets)-sum(liabilities))/units
    if not _finite_number(value):raise ValueError("NAV exceeds finite numerical range")
    return value
