import {date,num,type MacroGeography} from "./api";

export function MacroContext({context}:{context:MacroGeography}) {
  const groups = [["Referencias globales",context.global_indicators],
    ["Mercado de cotización",context.market_indicators]] as const;
  const market = [context.market_country,context.exchange].filter(Boolean).join(" · ");
  const labels:Record<string,string> = {STALE:"Dato desactualizado",MISSING_YEAR_AGO:"Falta el mismo periodo del año anterior"};
  return <details><summary>Macro global y del mercado</summary>
    <p>Mercado {market || "sin verificar"}{context.issuer_country && ` · País declarado del emisor ${context.issuer_country}`}.
      <small className="cell-sub">Datos disponibles desde {date(context.available_at)}. La exposición de ventas y costes requiere un desglose del emisor.</small></p>
    {groups.map(([title,rows])=><div key={title}>
      <h3>{title}</h3>
      {rows.length ? <ul>{rows.map(row=><li key={row.series}>{row.label} · {row.value == null ? labels[row.status] ?? "Dato pendiente" : `${num(row.value)} ${row.unit}`}
        {row.observed_on && ` · ${date(row.observed_on)}`} · <a className="text-link" href={row.source} target="_blank" rel="noreferrer">Fuente</a></li>)}</ul>
        : <p className="muted">Cobertura pendiente.</p>}
    </div>)}
  </details>;
}
