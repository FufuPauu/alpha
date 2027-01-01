"""Explicit entry, re-entry and bounded averaging decisions; never bypass thesis gates."""
from datetime import datetime

import numpy as np


OPPORTUNITY_VERSION = "entry-reentry-dip-1"
DIP_TRANCHE = .025


def purchase_opportunity(snapshot, signal, *, held, eligible, funded=False,
                         last_trade=None, last_purchase_unit_eur=None, unit_eur=None):
    mode = "ADD" if held else "ENTRY"
    if not held and last_trade and last_trade["kind"] == "SELL":
        mode = "REENTRY"
    result = dict(version=OPPORTUNITY_VERSION, mode=mode, allowed=False,
                  max_additional_weight=None, reasons=[])
    if not eligible or funded or signal["score"] <= 0:
        result["reasons"] = ["PURCHASE_THESIS_OR_SIGNAL_INSUFFICIENT"]
        return result
    fresh = not last_trade or datetime.fromisoformat(snapshot["as_of"]) > last_trade["at"]
    if mode == "REENTRY" and not fresh:
        return result | dict(reasons=["REENTRY_REQUIRES_NEW_RESEARCH"])
    if not held:
        return result | dict(allowed=True, reasons=["REENTRY_THESIS_REVALIDATED" if mode == "REENTRY" else "ENTRY_THESIS_VALIDATED"])
    # A low positive score can still justify a dip tranche, but only after a new
    # analysis and another material decline from the latest split-adjusted lot.
    drop = None
    if last_purchase_unit_eur and unit_eur:
        drop = 1-float(unit_eur)/float(last_purchase_unit_eur)
    signals = snapshot.get("signals") or {}
    return20 = signals.get("return_20")
    p10 = signal.get("p10_upside")
    fcf = (snapshot.get("metrics") or {}).get("free_cash_flow")
    evidence = [drop, return20, p10, fcf, signal.get("annual_vol"), signal.get("model_dispersion")]
    complete = all(v is not None and np.isfinite(v) for v in evidence)
    dip = bool(complete and .08 <= drop <= .40 and return20 > -.20 and p10 > -.35
               and fcf > 0 and signal["upside"] >= .20 and signal["annual_vol"] <= .65
               and signal["model_dispersion"] <= .80 and fresh)
    result["decline_from_last_purchase"] = drop
    if dip:
        return result | dict(mode="DIP_ADD", allowed=True, max_additional_weight=DIP_TRANCHE,
                             reasons=["DIP_REPURCHASE_THESIS_REVALIDATED"])
    if drop is not None and drop >= .08:
        return result | dict(mode="DIP_ADD", reasons=["DIP_EVIDENCE_INSUFFICIENT"])
    return result | dict(allowed=signal["score"] > .10,
                         reasons=["ADD_SIGNAL_VALIDATED" if signal["score"] > .10 else "ADD_REQUIRES_STRONGER_EVIDENCE"])
