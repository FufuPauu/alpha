"""Economic action labels preserve the actual BUY/SELL ledger side."""
LABELS={"BUY":"Compra","REBUY":"Recompra","DIP_ADD":"Ampliación en caída","ADD":"Ampliación",
    "SELL":"Venta","TRIM":"Reducción","FREE_CALL":"Recuperación de capital (free call)"}


def transaction_action(payload,side):
    reasons=payload.get("reason_codes") or payload.get("reasons") or []
    codes={r.get("code") if isinstance(r,dict) else r for r in reasons}
    action=payload.get("action")
    mode=(payload.get("purchase_opportunity") or {}).get("mode")
    if side=="SELL":
        code="FREE_CALL" if action=="FREE_CALL" or "RECOVER_DEPLOYED_CAPITAL" in codes else "TRIM" if action=="TRIM" else "SELL"
    else:
        code="REBUY" if mode=="REENTRY" or "REENTRY_THESIS_REVALIDATED" in codes else "DIP_ADD" if mode=="DIP_ADD" or "DIP_REPURCHASE_THESIS_REVALIDATED" in codes else "ADD" if mode=="ADD" or action=="OVERWEIGHT" else "BUY"
    return dict(code=code,label=LABELS[code],ledger_side=side)
