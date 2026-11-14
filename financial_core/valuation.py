"""Cash-flow, terminal value and EV/equity accounting shared by all engines."""
import numpy as np
from financial_core.conventions import discount_factors


def treasury_stock_diluted(basic: float, options: float, proceeds: float, price: float) -> float:
    """Treasury-stock method; out-of-money options cannot reduce basic shares."""
    if not np.all(np.isfinite((basic, options, proceeds, price))) or basic <= 0 or min(options, proceeds) < 0 or price <= 0:
        raise ValueError("Positive basic shares/price and nonnegative options/proceeds required")
    return basic+max(options-proceeds/price, 0.)


def fcff(ebit, tax_rate, depreciation, capex, delta_nwc):
    # A loss does not automatically produce an immediately usable tax refund.
    operating = np.asarray(ebit)
    return operating-np.maximum(operating, 0)*tax_rate + np.asarray(depreciation)-np.asarray(capex)-np.asarray(delta_nwc)


def gordon(last_cashflow, growth, discount_rate):
    if np.any(np.asarray(discount_rate) <= np.asarray(growth)) or np.any(np.asarray(growth) <= -1):
        raise ValueError("Gordon requires discount rate > growth > -1")
    return np.asarray(last_cashflow)*(1+np.asarray(growth))/(np.asarray(discount_rate)-growth)


def normalized_terminal_fcff(nopat,depreciation,capex,nwc,growth):
    """First perpetuity FCFF, with final operating ratios and balances stable.

The last explicit change in NWC can reflect a different growth rate or a ratio
transition. It must not be perpetuated as if it were the terminal-year change.
In the first stable year, NWC_(n+1)-NWC_n = g*NWC_n.
"""
    g=np.asarray(growth)
    if np.any(g<=-1):raise ValueError("Terminal growth must exceed -100%")
    return ((np.asarray(nopat)+np.asarray(depreciation)-np.asarray(capex))*(1+g)-np.asarray(nwc)*g)


def equity_bridge(ev, gross_debt=0., cash=0., leases=0., pension=0., minorities=0., associates=0., tax_assets=0.,non_operating_assets=0.):
    """EV of operating assets → equity; cash is added exactly once."""
    return np.asarray(ev)-gross_debt-leases-pension+cash-minorities+associates+tax_assets+non_operating_assets


def dcf_present_value(cashflows, rate, growth, exponents, terminal_time):
    values = np.asarray(cashflows)*discount_factors(rate, exponents)
    tv = gordon(np.asarray(cashflows)[..., -1], growth, np.asarray(rate).squeeze())
    return values.sum(axis=-1)+tv*discount_factors(np.asarray(rate).squeeze(), terminal_time)
