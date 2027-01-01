"""Immutable per-fill evidence; outcomes and delivery receipts are separate records."""
from datetime import datetime,date
from uuid import UUID
import re
from finding_alphas.db import Jsonb,now
from finding_alphas.research.alphas import digest

VERSION="trade-explanation-3"
FOLLOWUP_VERSION="trade-followup-3"
REASONS={"ENTRY_THESIS_VALIDATED":"La tesis de entrada cumple los criterios vigentes",
    "USER_SCHEDULED_PAPER_BUY":"Compra simulada programada por el usuario",
    "REENTRY_THESIS_REVALIDATED":"Se ha renovado la tesis después de la venta anterior",
    "DIP_REPURCHASE_THESIS_REVALIDATED":"La caída permite un tramo adicional con tesis renovada",
    "ADD_SIGNAL_VALIDATED":"La evidencia permite estudiar una ampliación",
    "JOINT_INTEGER_ALLOCATION":"El presupuesto, riesgo y acciones enteras permiten este lote",
    "RECOVER_DEPLOYED_CAPITAL":"Se recupera capital manteniendo una posición residual",
    "AFTER_TAX_ROTATION_ADVANTAGE":"La sustitución supera el margen exigido tras gastos y reserva fiscal",
    "POSITION_CONCENTRATION_BREACH":"La posición excede el límite de concentración",
    "THESIS_REVERSED":"Se ha deteriorado la tesis de valoración y riesgo",
    "NEGATIVE_CASH_AND_DRAWDOWN":"Coinciden caja negativa y deterioro pronunciado",
    "LOW_REMAINING_UPSIDE":"El potencial restante es insuficiente",
    "RISK_TARGET_REDUCTION":"Se reduce exposición por riesgo de cartera"}


def analysis_case(snapshot):
    """Only facts and arguments actually frozen in the source analysis."""
    memo=snapshot.get("investment_memo") or {};v=snapshot.get("valuation") or {}
    long=snapshot.get("long_horizon_value") or {};metrics=snapshot.get("metrics") or {}
    return dict(as_of=snapshot["as_of"],valuation_currency=snapshot.get("reporting_currency"),
        valuation={k:v.get(k) for k in ("status","method","price","upside")},
        metrics={k:metrics.get(k) for k in ("margin_of_safety","roic","roiic_5y","fcf_conversion","interest_coverage","net_debt_to_ebitda")},
        risk={k:(snapshot.get("risks") or {}).get(k) for k in ("annualized_volatility","max_drawdown")},
        supports=memo.get("supporting_arguments",[])[:3],challenges=memo.get("challenging_arguments",[])[:3],
        disconfirmers=memo.get("disconfirmers",[])[:3],tail_scenarios=long.get("scenario_losses",{}),
        missing_data=[r["question"] for r in memo.get("data_requests",[])[:3]],
        limitations=["El potencial de valoración es condicional, no una rentabilidad bursátil prevista."])


def record_trade(conn,event_id, *, notify=True,reconstructed=False):
    row=conn.execute("SELECT id,at,kind,symbol,amount_cents,payload FROM paper_event WHERE id=%s",(event_id,)).fetchone()
    if not row or row["kind"] not in {"BUY","SELL"}:return None
    p=row["payload"] or {};context=p.get("decision_context") or {};thesis=p.get("thesis") or {}
    codes=p.get("reasons") or ([p["reason"]] if p.get("reason") else [])
    codes=[c.get("code","UNSPECIFIED") if isinstance(c,dict) else str(c) for c in codes]
    if not codes and p.get("execution")=="MANUAL_PAPER_EXIT":codes=["MANUAL_EXIT_REQUESTED"]
    reasons=[REASONS.get(c,"Salida manual solicitada" if c=="MANUAL_EXIT_REQUESTED" else c) for c in codes]
    if not reasons:reasons=["La ejecución original no guardó una justificación completa; no se reconstruye a partir del resultado posterior"]
    reference=p.get("analysis_id");analysis=None
    try:
        identifier=UUID(str(reference))
        analysis=conn.execute("SELECT snapshot_hash,as_of,snapshot FROM analysis WHERE id=%s",(identifier,)).fetchone()
    except (ValueError,TypeError):pass
    learning=p.get("learning") or dict(status="NO_VALIDATED_ADJUSTMENT_RECORDED",adjustment=0)
    from .decision_labels import transaction_action
    document=dict(version=VERSION,event_id=event_id,at=row["at"].isoformat(),symbol=row["symbol"],side=row["kind"],
        action_type=transaction_action(p,row["kind"]),purchase_opportunity=p.get("purchase_opportunity"),
        experience_lineage=p.get("experience_lineage"),issuer_key=p.get("issuer_key"),
        capital_recovery=p.get("capital_recovery"),capital_decision=p.get("capital_decision"),
        execution_mode=p.get("execution","IMPORTED_PAPER"),quantity=p.get("quantity"),amount_cents=row["amount_cents"],
        fill_eur=p.get("fill_eur") or p.get("unit_eur"),fees_cents=p.get("fees_cents"),
        decision_market_cents=p.get("decision_market_cents"),gross_cents=p.get("gross_cents"),
        realized_pnl_cents=p.get("realized_pnl_cents"),tax_reserve_cents=p.get("incremental_reserve_cents"),
        reasons=reasons,reason_codes=codes,analysis_id=reference,analysis_sha256=analysis["snapshot_hash"] if analysis else None,
        source_event_sha256=digest(row["payload"]),thesis=thesis,decision_context=context,
        investment_case=analysis_case(analysis["snapshot"]) if analysis and analysis["as_of"]<=row["at"] else None,
        alternatives=context.get("alternatives") or dict(status="NOT_NUMERICALLY_RECORDED",available_options=["WAIT","HOLD"]),
        quote=p.get("quote"),fx=p.get("fx"),forecast=p.get("forecast"),risk_authorization=p.get("risk_authorization"),learning_at_decision=learning,
        learning_followup=dict(status="PENDING_MATURITY",horizons=[21,63,252],
            interpretation="Se evaluará retorno relativo, coste y contrafactual; una subida posterior no demuestra que la decisión fuera correcta"),
        provenance="RECONSTRUCTED_FROM_ORIGINAL_RECORDS" if reconstructed else "ATOMIC_WITH_FILL",
        limitations=["Operación simulada; la rentabilidad realizada y la calidad de la decisión son conceptos distintos."])
    inserted=conn.execute("""INSERT INTO trade_journal(event_id,at,symbol,side,document,document_sha256)
        VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(event_id) DO NOTHING RETURNING event_id""",
        (event_id,row["at"],row["symbol"],row["kind"],Jsonb(document),digest(document))).fetchone()
    if inserted and notify:
        for channel,state in [("IN_APP","READY"),("EMAIL","WAITING_CONFIG")]:
            conn.execute("INSERT INTO trade_notification(id,event_id,channel,state) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                (event_id+":"+channel,event_id,channel,state))
    return document


def backfill_journal(db):
    with db.transaction() as conn:
        rows=conn.execute("""SELECT e.id FROM paper_event e WHERE e.kind IN ('BUY','SELL')
            AND NOT EXISTS(SELECT 1 FROM trade_journal j WHERE j.event_id=e.id) ORDER BY e.at LIMIT 1000""").fetchall()
        for row in rows:record_trade(conn,row["id"],notify=False,reconstructed=True)
    return len(rows)


def report_document(db,event_id):
    """Presentation supplement from the original decision, never a journal rewrite."""
    row=db.one("SELECT j.document,e.payload FROM trade_journal j JOIN paper_event e ON e.id=j.event_id WHERE j.event_id=%s",(event_id,))
    if not row:return None
    from .decision_labels import transaction_action
    document=dict(row["document"])
    if digest(row["payload"])!=document.get("source_event_sha256"):
        document["presentation_warning"]="El movimiento de origen no coincide con su huella congelada; se conserva solo el expediente original."
        return document
    document["action_type"]=transaction_action(row["payload"],document["side"])
    match=re.fullmatch(r"MANAGED:([0-9a-fA-F-]{36}):(.+)",event_id)
    if not document.get("decision_context") and match:
        decision=db.one("SELECT document FROM manager_decision WHERE run_id=%s AND symbol=%s AND status='EXECUTED'",(UUID(match[1]),match[2]))
        if decision:
            original=decision["document"]
            if str(original.get("analysis_id"))==str(document.get("analysis_id")):
                document["decision_context"]={k:original.get(k) for k in ("current_units","target_units","current_weight","target_weight","metrics")}
                document["presentation_supplement"]="ORIGINAL_EXECUTED_MANAGER_DECISION"
    if not document.get("investment_case") and document.get("analysis_id"):
        try:
            source=db.one("SELECT snapshot,snapshot_hash,as_of FROM analysis WHERE id=%s",(UUID(str(document["analysis_id"])),))
            if source and source["snapshot_hash"]==document.get("analysis_sha256") and source["as_of"]<=datetime.fromisoformat(document["at"]):
                document["investment_case"]=analysis_case(source["snapshot"])
                document["case_supplement"]="ORIGINAL_IMMUTABLE_ANALYSIS"
        except (ValueError,TypeError):pass
    return document


def compare_execution(trade, gross_return, *, reinvestment=None):
    """Value the recorded shares and cash at the same horizon using adjusted prices."""
    paid = trade.get("amount_cents")
    mark = trade.get("decision_market_cents")
    basis = "DECISION_MARK"
    if not mark:
        mark = trade.get("gross_cents")
        basis = "EXECUTION_GROSS_PROXY"
    if not paid or not mark:
        return None
    held_value = round(mark*(1+gross_return))
    if trade["side"] == "BUY":
        chosen,alternative = held_value,paid
        comparison = "BUY_VS_KEEP_CASH"
    else:
        tax = trade.get("tax_reserve_cents")
        if tax is None:
            return None
        chosen,alternative = paid-tax,held_value
        comparison = "SELL_TO_CASH_VS_HOLD"
        if reinvestment:
            chosen += reinvestment["terminal_cents"]-reinvestment["cost_cents"]
            comparison = "LINKED_ROTATION_VS_HOLD"
    difference = chosen-alternative
    return dict(comparison=comparison,basis=basis,chosen_cents=chosen,alternative_cents=alternative,
                advantage_cents=difference,advantage_fraction=difference/mark,
                reinvestment=reinvestment,cash_return_assumption=0,
                interpretation="Comparación observada por lote con dividendos de la serie ajustada y costes de entrada. "
                               "Los valores finales se marcan a mercado y el efectivo sin sustitución vinculada se supone inmóvil.")


def linked_reinvestment(trade, buys, histories, entry, exit):
    rotation = (trade["document"].get("decision_context") or {}).get("rotation") or {}
    if "AFTER_TAX_ROTATION_ADVANTAGE" not in (trade["document"].get("reason_codes") or []):
        return None
    match = re.fullmatch(r"MANAGED:([0-9a-fA-F-]{36}):(.+)",trade["event_id"])
    buyer = rotation.get("buyer_symbol")
    units = rotation.get("buyer_units_required")
    fill = buys.get(f"MANAGED:{match[1]}:{buyer}") if match else None
    prices = histories.get(buyer,{})
    if not fill or not units or not 0 < units <= (fill.get("quantity") or 0) or not (
            prices.get(entry,0)>0 and prices.get(exit,0)>0):
        return False
    paid = fill.get("amount_cents")
    mark = fill.get("decision_market_cents") or fill.get("gross_cents")
    if not paid or not mark:
        return False
    fraction = units/fill["quantity"]
    return dict(symbol=buyer,units=units,cost_cents=round(paid*fraction),
                terminal_cents=round(mark*fraction*prices[exit]/prices[entry]))


def evaluate_trade_outcomes(db, *, as_of=None):
    cutoff=as_of or now();completed=0
    trades=db.all("""SELECT j.event_id,j.at,j.symbol,j.side,j.document FROM trade_journal j
        WHERE j.at<=%s AND NOT EXISTS(SELECT 1 FROM trade_outcome o WHERE o.event_id=j.event_id
            AND o.horizon=252 AND o.version=%s) ORDER BY j.at DESC,j.event_id LIMIT 2000""",(cutoff,FOLLOWUP_VERSION))
    buys={row["event_id"]:row["document"] for row in trades if row["side"]=="BUY"}
    linked_buy_ids=set()
    for trade in trades:
        rotation = (trade["document"].get("decision_context") or {}).get("rotation") or {}
        match = re.fullmatch(r"MANAGED:([0-9a-fA-F-]{36}):(.+)",trade["event_id"])
        if match and rotation.get("buyer_symbol"):
            linked_buy_ids.add(f"MANAGED:{match[1]}:{rotation['buyer_symbol']}")
    if linked_buy_ids:
        buys.update({row["event_id"]:row["document"] for row in db.all(
            "SELECT event_id,document FROM trade_journal WHERE event_id=ANY(%s) AND side='BUY' AND at<=%s",
            (list(linked_buy_ids),cutoff))})
    captures=db.all("SELECT DISTINCT ON(symbol) symbol,document FROM evaluation_capture WHERE at<=%s ORDER BY symbol,at DESC",(cutoff,))
    histories={r["symbol"]:r["document"].get("prices",{}) for r in captures if r["document"].get("base_currency")=="EUR"}
    saved=db.one("SELECT value FROM app_config WHERE key LIKE 'world_benchmark:daily-v2:%%' AND updated_at<=%s ORDER BY updated_at DESC LIMIT 1",(cutoff,))
    benchmark=(saved["value"].get("prices") or {}) if saved and saved["value"].get("metadata",{}).get("currency")=="EUR" else {}
    for t in trades:
        prices=histories.get(t["symbol"],{})
        days=sorted(d for d,v in prices.items() if str(t["at"].date())<=d<str(cutoff.date()) and v>0 and benchmark.get(d,0)>0)
        if not days or (date.fromisoformat(days[0])-t["at"].date()).days>7:continue
        for horizon in (21,63,252):
            if len(days)<=horizon:continue
            entry,exit=days[0],days[horizon]
            if any((date.fromisoformat(b)-date.fromisoformat(a)).days>10 for a,b in zip(days[:horizon],days[1:horizon+1])):continue
            gross=prices[exit]/prices[entry]-1;relative=(1+gross)/(benchmark[exit]/benchmark[entry])-1
            linked = linked_reinvestment(t,buys,histories,entry,exit)
            if linked is False:
                continue
            comparison = compare_execution(t["document"],gross,reinvestment=linked)
            doc=dict(version=FOLLOWUP_VERSION,horizon=horizon,entry=entry,exit=exit,gross_total_return=gross,
                active_return=relative,benchmark_return=benchmark[exit]/benchmark[entry]-1,side=t["side"],status="DESCRIPTIVE_MATURE_OUTCOME",
                sale_cash_vs_hold=-gross if t["side"]=="SELL" else None,
                decision_comparison=comparison,
                feeds_calibration_directly=False,
                interpretation="Retorno ajustado EUR sobre cierres comunes y proxy World; no es PnL exacto del lote, ni prueba causal. La calibración conserva sus gates de cohorte.")
            completed+=db.execute("INSERT INTO trade_outcome(event_id,horizon,version,document) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                                 (t["event_id"],horizon,FOLLOWUP_VERSION,Jsonb(doc)))
    return dict(status="OUTCOMES_EVALUATED",new_outcomes=completed,trades=len(trades))
