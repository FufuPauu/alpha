"""Idempotent corporate actions and dividend receivables in the paper journal.

An ex-date is not a payment date. Unknown payments remain receivables, never
spendable cash. Unsupported fractional splits freeze valuation until reconciled.
"""
from datetime import datetime
from decimal import Decimal

from finding_alphas.db import Jsonb, now


def dividend_receivables(conn):
    return int(conn.execute("""
        SELECT coalesce(sum(a.amount_cents),0) AS amount FROM paper_event a
        WHERE a.kind='DIVIDEND_ACCRUAL' AND NOT EXISTS
          (SELECT 1 FROM paper_event p WHERE p.id='PAY:'||a.id)
    """).fetchone()["amount"])


def entitled_units(conn,symbol,effective):
    units = Decimal(0)
    for row in conn.execute("""
        SELECT kind,payload FROM paper_event WHERE symbol=%s AND (at<%s OR (kind='SPLIT' AND at=%s))
        AND kind IN ('BUY','SELL','SPLIT') ORDER BY at,id
    """,(symbol,effective,effective)):
        event = row["payload"]
        if row["kind"]=="SPLIT":
            units *= Decimal(event["numerator"])/Decimal(event["denominator"])
        else:
            quantity = event.get("quantity")
            if quantity is None:
                raise ValueError("El diario no permite reconstruir el derecho corporativo.")
            units += Decimal(quantity)*(1 if row["kind"]=="BUY" else -1)
    if units<0:
        raise ValueError("El diario tiene cantidades corporativas incompatibles.")
    return units


def pay_dividend(conn,accrual_id,payment_at,amount_cents,source):
    from .ledger import tax_scenario,taxable_profits
    account = conn.execute("SELECT * FROM paper_account WHERE id=1 FOR UPDATE").fetchone()
    if not account or not account["write_authority"]:
        raise ValueError("El libro está en solo lectura.")
    prior = conn.execute("SELECT payload,at FROM paper_event WHERE id=%s",("PAY:"+accrual_id,)).fetchone()
    if prior:
        if prior["payload"].get("settled_gross_cents")!=amount_cents or prior["at"]!=payment_at:
            raise ValueError("El cobro ya registrado tiene otro importe o fecha; requiere conciliación.")
        return prior["payload"]
    accrual = conn.execute("SELECT * FROM paper_event WHERE id=%s AND kind='DIVIDEND_ACCRUAL'",(accrual_id,)).fetchone()
    if not accrual or not isinstance(amount_cents,int) or amount_cents<0:
        raise ValueError("Derecho o importe de dividendo inválido.")
    if payment_at<accrual["at"] or payment_at>now():
        raise ValueError("Fecha de pago incompatible con el derecho o futura.")
    before = tax_scenario(taxable_profits(conn))
    payload = dict(accrual_id=accrual_id,settled_gross_cents=amount_cents,source=source,
                   entitlement_at=accrual["at"].isoformat(),
                   accrual_cents=accrual["amount_cents"],fx_settlement_difference_cents=amount_cents-accrual["amount_cents"])
    conn.execute("INSERT INTO paper_event VALUES(%s,%s,'DIVIDEND',%s,%s,%s)",
                 ("PAY:"+accrual_id,payment_at,accrual["symbol"],amount_cents,Jsonb(payload)))
    after = tax_scenario(taxable_profits(conn))
    payload["incremental_reserve_cents"] = accrual["payload"].get("incremental_reserve_cents",0)+after-before
    conn.execute("UPDATE paper_event SET payload=%s WHERE id=%s",(Jsonb(payload),"PAY:"+accrual_id))
    conn.execute("UPDATE paper_account SET cash_cents=cash_cents+%s,reserve_cents=%s WHERE id=1",(amount_cents,after))
    return payload


def apply_actions(conn,symbol,events,fx_records,through):
    from .ledger import TAX_TIMEZONE, cents, tax_scenario, taxable_profits
    account = conn.execute("SELECT * FROM paper_account WHERE id=1 FOR UPDATE").fetchone()
    if not account or not account["write_authority"]:
        return {"status":"READ_ONLY"}
    pending = []
    applied = 0
    for event in sorted(events,key=lambda e:(e["effective_at"],e["kind"]!="SPLIT",e["id"])):
        effective = datetime.fromisoformat(event["effective_at"])
        if effective>through:
            continue
        key = "ACTION:"+event["id"]
        prior = conn.execute("SELECT * FROM paper_event WHERE id=%s",(key,)).fetchone()
        if prior:
            fields = ("numerator","denominator") if event["kind"]=="SPLIT" else ("amount",)
            changed = prior["payload"].get("currency")!=event.get("currency")
            for field in fields:
                left,right = Decimal(str(prior["payload"].get(field,"NaN"))),Decimal(str(event.get(field,"NaN")))
                changed |= (not left.is_finite() or not right.is_finite() or
                            abs(left-right)>max(abs(left),abs(right),Decimal(1))*Decimal("0.00000001"))
            if changed:
                pending.append(event | {"reason":"SOURCE_EVENT_REVISION_REQUIRES_RECONCILIATION"})
                break
        if prior is None and event["kind"]=="SPLIT":
            numerator,denominator = Decimal(event["numerator"]),Decimal(event["denominator"])
            if not numerator.is_finite() or not denominator.is_finite() or min(numerator,denominator)<=0:
                raise ValueError("Ratio de split fuera de dominio.")
            ratio = numerator/denominator
            if conn.execute("SELECT 1 FROM paper_event WHERE symbol=%s AND kind='SELL' AND at>=%s LIMIT 1",
                            (symbol,effective)).fetchone():
                pending.append(event | {"reason":"POST_SPLIT_SALES_REQUIRE_RECONCILIATION"})
                break
            affected = conn.execute("""
                SELECT l.*,e.at FROM paper_lot l LEFT JOIN paper_event e ON e.id=l.id
                WHERE l.symbol=%s AND (e.at IS NULL OR e.at<%s) ORDER BY e.at,l.id
            """,(symbol,effective)).fetchall()
            # Imported holdings lack a reliable pre/post-split share basis.
            if any(lot["at"] is None or (lot["units"]*ratio)%1 or lot["units"]*ratio>2_000_000_000 for lot in affected):
                pending.append(event | {"reason":"FRACTIONAL_OR_IMPORTED_SPLIT_REQUIRES_RECONCILIATION"})
                break  # Later rights depend on this share basis.
            for lot in affected:
                conn.execute("UPDATE paper_lot SET units=%s WHERE id=%s",(int(lot["units"]*ratio),lot["id"]))
            # Journal even when no units remain: past dividends need this share basis.
            conn.execute("INSERT INTO paper_event VALUES(%s,%s,'SPLIT',%s,0,%s)",
                         (key,effective,symbol,Jsonb(event | {"quantity_basis":"UNCHANGED_TOTAL_COST"})))
            # Never value transformed units using a pre-split mark.
            conn.execute("DELETE FROM paper_mark WHERE symbol=%s",(symbol,))
            applied+=1
        elif prior is None and event["kind"]=="DIVIDEND":
            if conn.execute("""SELECT 1 FROM paper_lot l LEFT JOIN paper_event e ON e.id=l.id
                               WHERE l.symbol=%s AND e.id IS NULL LIMIT 1""",(symbol,)).fetchone():
                pending.append(event | {"reason":"IMPORTED_DIVIDEND_ENTITLEMENT_REQUIRES_RECONCILIATION"})
                break
            units = entitled_units(conn,symbol,effective)
            if not units:
                continue
            rate,record = fx_records[event["id"]]
            amount = Decimal(event["amount"])
            if not amount.is_finite() or amount<0:
                raise ValueError("Dividendo fuera de dominio.")
            gross = cents(amount*units*rate)
            profits = taxable_profits(conn)
            before = tax_scenario(profits)
            year = effective.astimezone(TAX_TIMEZONE).year
            profits[year] += gross
            reserve = tax_scenario(profits)
            payload = event | {"quantity":int(units) if units%1==0 else str(units),
                               "gross_cents":gross,"fx":record,
                               "incremental_reserve_cents":reserve-before,
                               "recognition":"EX_DATE_RECEIVABLE; CASH_REQUIRES_VERIFIED_PAYMENT"}
            conn.execute("INSERT INTO paper_event VALUES(%s,%s,'DIVIDEND_ACCRUAL',%s,%s,%s)",
                         (key,effective,symbol,gross,Jsonb(payload)))
            conn.execute("UPDATE paper_account SET reserve_cents=%s WHERE id=1",(tax_scenario(taxable_profits(conn)),))
            prior = {"amount_cents":gross,"payload":payload}
            applied+=1
        if event["kind"]=="DIVIDEND" and prior and event.get("payment_at"):
            payment = datetime.fromisoformat(event["payment_at"])
            if payment<effective:
                raise ValueError("El pago no puede preceder al derecho.")
            if payment<=through:
                pay_dividend(conn,key,payment,prior["amount_cents"],event["source"])
    status = "PENDING_RECONCILIATION" if pending else "COMPLETE"
    document = dict(status=status,through=through.isoformat(),pending=pending,applied=applied,
                    dividend_receivables_cents=dividend_receivables(conn))
    conn.execute("""INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key)
                    DO UPDATE SET value=excluded.value,updated_at=now()""",("actions:"+symbol,Jsonb(document)))
    if pending:
        conn.execute("""UPDATE paper_mark SET document=jsonb_set(document,'{status}','"CORPORATE_ACTION_PENDING"')
                        WHERE symbol=%s""",(symbol,))
    return document
