"""Explain stored research outcomes without rewriting them or exposing raw captures."""

from .hub_transfer import report

RULES = (
    (
        ("caducada", "cierre reciente", "precio reciente"),
        "Cotización",
        "Esperar un cierre reciente y verificar la hora del proveedor.",
    ),
    (("sesiones", "discontinuo", "barras"), "Histórico", "Completar la serie diaria sin interpolar precios."),
    (
        ("primaria", "ticker", "isin", "identidad"),
        "Identidad",
        "Conciliar mercado, ISIN y cotización principal.",
    ),
    (("moneda", "divisa"), "Divisa", "Conciliar moneda de cotización, estados y tipo de cambio."),
    (
        ("publicación", "periodos", "fiscal", "ventana"),
        "Calendario",
        "Contrastar los cuatro cierres y sus fechas de publicación.",
    ),
    (
        ("truncad", "demasiado_grande"),
        "Cobertura",
        "Repetir la petición con menos ejercicios y verificar las filas.",
    ),
    (
        ("capital regulatorio", "inmobiliarios", "clasificación financiera"),
        "Sector",
        "Revisar el modelo específico antes de valorar.",
    ),
    (
        ("gross_profit", "balance_sheet", "free_cash_flow"),
        "Conciliación",
        "Contrastar la identidad indicada con el informe original.",
    ),
    (("deuda", "debt"), "Deuda", "Verificar deuda total, corriente y a largo plazo."),
    (
        ("shares_outstanding", "acciones en circulación"),
        "Capital",
        "Obtener acciones al cierre. Las acciones medias no equivalen al saldo final.",
    ),
    (
        ("códigos", "campos insuficientes", "faltan"),
        "Contabilidad",
        "Contrastar las partidas ausentes sin imputar ceros.",
    ),
    (("valoración", "fcff"), "Valoración", "Revisar hipótesis y campos del método aplicable."),
    (("financial hub",), "Proveedor", "Comprobar el servicio y el estado del siguiente intento."),
)


def classify(reason):
    for terms, stage, action in RULES:
        if any(word in reason.lower() for word in terms):
            return stage, action
    return "Ejecución", "Consultar el registro del trabajo por su identificador. Causa sin confirmar."


def failures(db, query, offset, limit):
    rows = db.all(
        """WITH attempts AS (
        SELECT id::text id,payload->>'symbol' symbol,created_at,state,attempts,
          coalesce(result->>'status',state) status,coalesce(error,result->>'reason','Sin detalle registrado') reason,
          first_value(id::text) OVER w latest_id,
          first_value(coalesce(result->>'status',state)) OVER w latest
        FROM job WHERE kind='research' AND strpos(upper(coalesce(payload->>'symbol','')),upper(%s))>0
        WINDOW w AS (PARTITION BY payload->>'symbol' ORDER BY created_at DESC,id DESC))
        SELECT *,count(*) OVER() total FROM attempts
        WHERE state IN ('FAILED','RETRY') OR (state='DONE' AND status NOT IN ('COMPLETE','PAUSED'))
        ORDER BY created_at DESC,id DESC LIMIT %s OFFSET %s""",
        (query, limit, offset),
    )
    shared = report(db) or {}
    by_id = {r["source"]: r for r in shared.get("outputs", [])}
    for row in rows:
        item = by_id.get(row["id"])
        detail = row["reason"]
        if item and item["partial"]:
            view = item["review"]
            if view.get("block") or view.get("error"):
                detail = view["block"] or view["error"]
            elif item["recovered"]:
                row.update(
                    stage="Lectura recuperada",
                    action="Solicitar una captura nueva antes de validar la valoración.",
                )
        if "stage" not in row:
            row["stage"], row["action"] = classify(detail)
        row["detail"] = detail
        row["current"] = row["latest_id"] == row["id"]
    return {"total": rows[0]["total"] if rows else 0, "rows": rows}
