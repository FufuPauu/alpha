"""Identify the traded claim before attaching issuer-wide financial statements.

Provider EQUITY is not synonymous with common stock. Negative evidence wins;
these guards do not certify ADR ratios or the issuer's entire capital structure.
"""
import re


SECURITY_VERSION = "security-1"
NON_COMMON_NAME = re.compile(
    r"\b(preferred|preference|preferentes?|depositary shares?|depositary shs|"
    r"depository shares?|warrants?|subscription rights?|debentures?|units?|convertible notes?|senior notes?)\b", re.I)
PREFERRED_SYMBOL = re.compile(r"(?:-P[A-Z]+|-PR[A-Z]*|\^?[A-Z]+\^)[A-Z]*$", re.I)
CONTRACT_SYMBOL = re.compile(r"-(?:WT|WS|W|RT|R|U)$", re.I)
DEPOSITARY_NAME = re.compile(r"\b(ADR|ADS|GDR|american depositary|global depositary)\b", re.I)


def security_identity(symbol, profile=None, listing=None):
    profile, listing = profile or {}, listing or {}
    symbol = str(symbol or profile.get("symbol") or listing.get("symbol") or "").upper()
    names = [str(value) for value in (profile.get("shortName"), profile.get("longName"),
             profile.get("displayName"), listing.get("security_name"),listing.get("name")) if value]
    declared = str(profile.get("quoteType") or "").upper()
    reasons = []
    ticker = re.sub(r"\.X[A-Z0-9]{3}$","",symbol)
    claims = (ticker,str(listing.get("symbol") or ""))
    if any(PREFERRED_SYMBOL.search(x) for x in claims) or any(NON_COMMON_NAME.search(name) for name in names):
        kind = "NON_COMMON"
        reasons.append("NON_COMMON_SECURITY")
    elif any(CONTRACT_SYMBOL.search(x) for x in claims):
        kind = "CONTRACT_OR_UNIT"
        reasons.append("CONTRACTUAL_SECURITY_REQUIRES_TERMS")
    elif declared and declared != "EQUITY":
        kind = declared
        reasons.append("NOT_COMMON_EQUITY")
    elif any(DEPOSITARY_NAME.search(name) for name in names):
        kind = "DEPOSITARY_RECEIPT"
        # The ratio is not supplied by the generic profile. Do not guess it.
        reasons.append("DEPOSITARY_SHARE_RATIO_UNVERIFIED")
    else:
        kind = "COMMON_EQUITY_CANDIDATE" if declared == "EQUITY" else "UNVERIFIED"
        if kind == "UNVERIFIED":
            reasons.append("SECURITY_TYPE_UNVERIFIED")
    return dict(version=SECURITY_VERSION, symbol=symbol, claim_type=kind,
                common_equity_model_allowed=not reasons, blockers=reasons,
                names=names, provider_quote_type=declared or None,
                basis="Provider type, security names and explicit ticker conventions; no contractual terms inferred")


def snapshot_security(snapshot):
    """Recheck negative evidence even for old, otherwise eligible snapshots."""
    saved = snapshot.get("security_identity")
    evidence = security_identity(snapshot.get("symbol"),
        {"quoteType": (saved or {}).get("provider_quote_type") or
                      snapshot.get("research_scope", {}).get("asset_type") or "EQUITY",
         "longName": snapshot.get("name"),
         "shortName": (snapshot.get("company") or {}).get("security_name")})
    if saved and (not saved.get("common_equity_model_allowed") or
                  saved.get("symbol") != snapshot.get("symbol")):
        return saved | {"common_equity_model_allowed": False}
    return evidence
