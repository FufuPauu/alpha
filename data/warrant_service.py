"""Reproducible warrant envelope shared by the UI, API and reports."""
from dataclasses import asdict
from datetime import datetime, timezone
import math

from financial_core.conventions import DiscountCurve
from financial_core.warrants import WarrantContract


def analyze_warrant(contract: WarrantContract, *, spot, volatility, zero_rate=.03,
                    dividend_yield=0., bid=None, ask=None, quantity=1,
                    underlying_ticker="", underlying_observation=None):
    numbers = [spot, volatility, zero_rate, dividend_yield, quantity]
    numbers += [v for v in (bid, ask) if v is not None]
    if not all(math.isfinite(v) for v in numbers):
        raise ValueError("Los inputs deben ser finitos")
    if spot <= 0 or volatility <= 0 or zero_rate <= -1 or dividend_yield < 0 or quantity < 1 or int(quantity) != quantity:
        raise ValueError("Spot/volatilidad positivos, tasa > −100%, dividendos no negativos y cantidad entera positiva requeridos")
    curve = DiscountCurve.flat(zero_rate, contract.underlying_currency)
    inputs = dict(spot=spot, volatility=volatility, zero_rate=zero_rate,
                  dividend_yield=dividend_yield, bid=bid, ask=ask, quantity=int(quantity))
    result=contract.value(spot, volatility, curve, dividend_yield, bid, ask, quantity)
    from validation.math_cascade import warrant_checks
    checks=warrant_checks(contract,inputs,result,curve)
    if any(c["status"]=="FAIL" for c in checks):
        raise ValueError("El warrant no supera los controles matemáticos: "+"; ".join(c["check"] for c in checks if c["status"]=="FAIL"))
    return dict(schema_version="warrant-1.0",pricing_model_version="vanilla-v2-controlled-american", observed_at=datetime.now(timezone.utc).isoformat(),
                underlying_ticker=underlying_ticker.strip().upper(),
                underlying_observation=underlying_observation or {},
                contract=asdict(contract), inputs=inputs,
                result=result,checks=checks,validation_status="REVIEW_REQUIRED" if any(c["status"]=="WARNING" for c in checks) else "CHECKED")
