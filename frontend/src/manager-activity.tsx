import { useState } from "react";
import { date,eur,pc } from "./api";
import { Badge,Empty,ErrorBox,Loading,Panel,useQuery } from "./components";

export type SourceHealth={provider:string;last_ok_at?:string;last_error_at?:string;last_error?:string;cooldown_until?:string};
const sourceNames:Record<string,string>={yahoo:"Yahoo Finance · cotizaciones",yahoo_alternate:"Yahoo Finance · servidor alternativo",
  yahoo_screener:"Yahoo Finance · universo regional",ecb:"BCE · divisas",fred_public:"FRED · macroeconomía",
  sec:"SEC · estados",sec_directory:"SEC · directorio",issuer_docs:"Documentos de emisores",openfigi:"OpenFIGI · identificación",
  nasdaq:"Nasdaq Trader",gleif:"GLEIF · identidad legal",openfda:"openFDA",clinicaltrials:"ClinicalTrials.gov",french:"Kenneth French"};

type EngineActivity = {
  latest_status:string|null; latest_completed:boolean; completed:number;
  last_success_at:string|null; last_success_symbol:string|null;
};
const engineNames:Record<string,string> = {
  qlib:"Qlib", kronos:"Kronos", tsfm:"TSFM", finbert:"FinBERT", fingpt:"FinGPT", finer:"FiNER"
};
function HubActivity(){
  const query=useQuery<{activity_24h:{reports:number; engines:Record<string,EngineActivity>;
    research_jobs:Record<string,number>}}>("/sources/financial-hub-mcp/pipeline",60);
  const data=query.data?.activity_24h;
  const jobs=data?.research_jobs;
  return <Panel title="Motores de investigación · Últimas 24 h"
    meta={<button className="text-link" onClick={query.reload}>Actualizar</button>}>
    {query.error&&<ErrorBox error={query.error}/>}
    {!data&&!query.error&&<Loading/>}
    {data&&<>
      <div className="panel-body">
        <strong>{data.reports} informes</strong> · {jobs?.RUNNING??0} en curso · {jobs?.QUEUED??0} en cola · {jobs?.RETRY??0} pendientes de reintento · {jobs?.FAILED??0} fallidos
        <p className="muted">El gestor revisa informes sin ejecutar compras. Los motores de texto requieren titulares recientes en inglés. FiNER codifica texto sin etiquetar XBRL.</p>
      </div>
      <div className="table-scroll"><table><thead><tr><th>Motor</th><th>Último informe</th>
        <th>Informes con resultado</th><th>Último resultado válido</th></tr></thead>
        <tbody>{Object.entries(data.engines).map(([name,row])=>
          <tr key={name}><td>{engineNames[name]??name}</td>
            <td className={row.latest_completed?"positive":""}>{row.latest_completed?"Completado":
              row.latest_status==="INPUT_UNAVAILABLE"?"Sin datos de entrada":row.latest_status??"Sin informe"}</td>
            <td>{row.completed} / {data.reports}</td>
            <td>{row.last_success_symbol??"—"}{row.last_success_at&&<small className="cell-sub">{date(row.last_success_at)}</small>}</td>
          </tr>)}</tbody>
      </table></div>
    </>}
  </Panel>;
}

export function SourceConnections({sources}:{sources?:SourceHealth[]}){
  const query=useQuery<SourceHealth[]>(sources?null:"/sources",30);
  const rows=sources??query.data;
  const clock=Date.now();
  return <><Panel title="Financial Hub MCP" meta={<a className="button secondary small" href="/api/sources/financial-hub-mcp/login">Conectar en el navegador</a>}>
    <div className="panel-body"><p className="muted">Autoriza Finding Alphas con tu cuenta de Financial Hub. Se abrirá su pantalla de inicio de sesión y volverás aquí al terminar. La autorización se renueva mientras la app esté activa.</p></div>
  </Panel><HubActivity/><Panel title="Conexiones de datos" meta={!sources&&<button className="text-link" onClick={query.reload}>Actualizar estado</button>}>
    {query.error&&<ErrorBox error={query.error}/>}
    {!rows&&!query.error?<Loading/>:!rows?.length?<Empty>Las fuentes se registran al consultarlas.</Empty>:
      <div className="table-scroll"><table><thead><tr><th>Proveedor</th><th>Estado observado</th><th>Última respuesta válida</th><th>Última incidencia</th></tr></thead>
      <tbody>{rows.map(row=>{
        const ok=Date.parse(row.last_ok_at??""),failure=Date.parse(row.last_error_at??"");
        const cooldown=Date.parse(row.cooldown_until??"")>clock;
        const recovered=Number.isFinite(ok)&&Number.isFinite(failure)&&ok>=failure;
        const missing=row.last_error?.endsWith("HTTP 404");
        const state=cooldown?"En espera de reintento":recovered?"Recuperada":missing?"Consulta sin datos":
          row.last_error?"Incidencia reciente":row.last_ok_at?"Respuesta recibida":"Pendiente";
        return <tr key={row.provider}><td>{sourceNames[row.provider]??row.provider}</td>
          <td><span className={cooldown||(!recovered&&row.last_error&&!missing)?"quote-stale":row.last_ok_at?"positive":""}>{state}</span>
            {cooldown&&<small className="cell-sub">Hasta {date(row.cooldown_until)}</small>}</td>
          <td>{date(row.last_ok_at)}</td><td>{row.last_error??"—"}{row.last_error_at&&<small className="cell-sub">{date(row.last_error_at)}</small>}</td></tr>;
      })}</tbody></table></div>}
  </Panel></>;
}

export type Deployment = {
  status:string;started_at?:string;deadline?:string;starting_available_cents?:number;target_cash_cents?:number;
  target_fraction?:number;net_deployed_cents?:number;deployed_fraction?:number;remaining_cents?:number;
  pace_deficit_cents?:number;due_by_now_cents?:number;cycle_buy_budget_cents?:number;equity_weight?:number;
  max_position_weight?:number;days_remaining?:number;
  batch_lookahead_hours?:number;advance_allowance_cents?:number;
};
export type ResearchPipeline = {
  jobs:{id:string;state:string;symbol:string;name?:string;reason?:string;queue_rank:number;due_at:string;attempts:number;error?:string;
    selection_lane?:string;selection_sector?:string;research_priority?:{score:number}}[];
  active?:{state:string;count:number}[];
  totals:{state:string;count:number}[];recent:{symbol:string;status:string;as_of:string;reason?:string;version:string}[];
  refill_cadence_seconds:number;model_version:string;
  shortlist?:{symbol:string;name?:string;analysis_id:string;analysis_as_of:string;upside:number|null;blockers:string[];research_state?:string}[];
};
const reason:Record<string,string> = {
  HELD_THESIS_REVIEW:"Revisar una posición de cartera",PROMISING_MODEL_REFRESH:"Actualizar una valoración prometedora",
  LIQUID_MARKET_DISCOVERY:"Buscar una oportunidad en un mercado con cobertura",COVERAGE_DISCOVERY:"Ampliar la cobertura",
  MODEL_VERSION_REQUIRES_REFRESH:"Recalcular con el modelo vigente",NEEDS_FRESH_FUNDAMENTALS:"Actualizar los fundamentales",
  PRICE_REQUIRES_RESEARCH_REFRESH:"Revisar el cambio de precio",PRICE_MATERIAL_CHANGE:"Revisar el cambio de precio",
};
const blocker:Record<string,string> = {
  MODEL_VERSION_REQUIRES_REFRESH:"Recalcular con el modelo vigente",VALUATION_INCOMPLETE:"Valoración incompleta",
  MIN_MARGIN_OF_SAFETY:"Margen de seguridad insuficiente",MAX_PRICE_EARNINGS:"PER por encima del filtro",
  MIN_FCF_CONVERSION:"Conversión de caja insuficiente o pendiente",MIN_ROIIC_5Y:"Retorno incremental insuficiente o pendiente",
  SOURCE_DISAGREEMENT:"Fuentes contables en desacuerdo",BALANCE_CONTROL:"Balance por conciliar",
  REPORT_FRESHNESS:"Cuentas demasiado antiguas",ANALYSIS_FRESHNESS:"Actualizar el análisis",
  MAX_MODEL_FRAGILITY:"Valoración demasiado frágil",MAX_MC_REJECTION:"Demasiadas simulaciones fuera de dominio",
  MONTE_CARLO_STABILITY:"Cálculo numérico pendiente de estabilizar",MIN_OBSERVED_COVERAGE:"Cobertura de datos insuficiente",
  MIN_UPSIDE:"Potencial insuficiente",MIN_DAILY_TURNOVER_EUR:"Liquidez bursátil insuficiente o pendiente",
  VALUATION_REQUIRES_RECONCILIATION:"Valoración fuera de rango",
  MIN_FREE_CASH_FLOW:"Flujo de caja insuficiente o pendiente",MIN_OPERATING_MARGIN:"Margen operativo insuficiente",
  MIN_CFO_MARGIN:"Caja operativa insuficiente",MIN_PEAK_TO_LAST:"Caída insuficiente para la estrategia",
  MAX_PEAK_TO_LAST:"Caída fuera del rango de la estrategia",MIN_CAP_EUR:"Capitalización inferior al mínimo",
  MAX_CAP_EUR:"Capitalización superior al máximo",DOCUMENTED_CRITERIA:"Faltan criterios documentados",
  CRITERIA_CONSISTENCY:"Criterios cuantitativos no suficientemente consistentes",FCFF_WORKING_CAPITAL:"Circulante pendiente de verificar",
};

export function DeploymentPlan({data}:{data?:Deployment}) {
  if (!data) return null;
  return <Panel title="Mandato y despliegue de liquidez" meta={<span className="quiet">Máximo por posición {pc(data.max_position_weight)}</span>}>
    {data.started_at ? <div className="panel-body"><dl className="metrics">
      <div><dt>Liquidez disponible al iniciar</dt><dd>{eur(data.starting_available_cents)}</dd><small>{date(data.started_at)}</small></div>
      <div><dt>Objetivo de inversión de esa liquidez</dt><dd>{pc(data.target_fraction)} · {eur(data.target_cash_cents)}</dd></div>
      <div><dt>Capital neto desplegado</dt><dd>{eur(data.net_deployed_cents)} · {pc(data.deployed_fraction)}</dd></div>
      <div><dt>Capital pendiente del objetivo</dt><dd>{eur(data.remaining_cents)}</dd></div>
      <div><dt>Fecha límite</dt><dd>{date(data.deadline)}</dd><small>13 días naturales desde el inicio</small></div>
      <div><dt>Exposición bursátil actual / patrimonio</dt><dd>{pc(data.equity_weight)}</dd></div>
      <div><dt>Capital previsto hasta ahora</dt><dd>{eur(data.due_by_now_cents)}</dd></div>
      <div><dt>Déficit respecto al ritmo previsto</dt><dd>{eur(data.pace_deficit_cents)}</dd></div>
      <div><dt>Presupuesto del lote de compras</dt><dd>{eur(data.cycle_buy_budget_cents)}</dd>
        {!!data.advance_allowance_cents && <small>Incluye {eur(data.advance_allowance_cents)} de adelanto dentro de las próximas {data.batch_lookahead_hours} h.</small>}</div>
    </dl><p className="quiet">El objetivo organiza el ritmo de investigación y el presupuesto disponible; no obliga a alcanzar un peso mínimo ni a comprar. La asignación depende de las oportunidades y del riesgo. Las plusvalías no cuentan como liquidez desplegada.</p>
    {data.status==="BEHIND_DEADLINE" && <p className="negative">Plazo vencido con capital pendiente: revisar la cobertura y los bloqueos mostrados, sin ocultar el incumplimiento.</p>}
    </div> : <Empty>El próximo ciclo registrará el inicio y la liquidez de referencia del mandato.</Empty>}
  </Panel>;
}

export type JointAllocation = {status:string;budget_cents:number;spend_cents?:number;unused_budget_cents?:number;
  rotation_rolled_back?:boolean;orders:Record<string,{units:number;total_cents:number;fees_cents:number}>};
export function JointPurchases({data}:{data?:JointAllocation}) {
  if (!data) return null;
  return <Panel title="Asignación conjunta de compras"><div className="panel-body">
    <p className="muted">Las acciones enteras, el mínimo por compra, los gastos y los límites de cartera se calculan juntos. Las ventas voluntarias por sustitución requieren una ventaja de modelo tras gastos y reserva fiscal, y se deshacen si falla la compra asociada.</p>
    <dl className="metrics"><div><dt>Presupuesto disponible</dt><dd>{eur(data.budget_cents)}</dd></div>
      <div><dt>Importe de compras calculadas</dt><dd>{eur(data.spend_cents ?? 0)}</dd></div>
      <div><dt>Presupuesto sin asignar</dt><dd>{eur(data.unused_budget_cents ?? data.budget_cents)}</dd></div></dl>
    {Object.keys(data.orders).length ? <div className="table-scroll"><table><thead><tr><th>Empresa</th><th>Acciones</th><th>Total con gastos</th><th>Comisión prevista</th></tr></thead><tbody>
      {Object.entries(data.orders).map(([symbol,order])=><tr key={symbol}><td>{symbol}</td><td>{order.units}</td><td>{eur(order.total_cents)}</td><td>{eur(order.fees_cents)}</td></tr>)}
    </tbody></table></div> : <Empty>El lote no contiene una compra compatible con los pesos, tickets y límites actuales.</Empty>}
    <p className="muted">Son órdenes calculadas; su estado de ejecución aparece en las decisiones del gestor. Los pesos y valores siguen sujetos a validación económica.</p>
    {data.rotation_rolled_back && <p>Se ha conservado una posición porque la compra que justificaba sustituirla no pudo completarse.</p>}
  </div></Panel>;
}

export function ResearchActivity({data}:{data?:ResearchPipeline}) {
  const [limit,setLimit]=useState(10);
  const [search,setSearch]=useState("");
  if (!data) return null;
  const completed = data.totals.find(r=>r.state==="DONE")?.count ?? 0;
  const active=data.active?.reduce((sum,row)=>sum+row.count,0) ?? data.jobs.length;
  const running=data.active?.find(row=>row.state==="RUNNING")?.count ?? data.jobs.filter(j=>j.state==="RUNNING").length;
  const rows=data.jobs.filter(j=>`${j.symbol} ${j.name ?? ""}`.toLocaleLowerCase().includes(search.toLocaleLowerCase()));
  return <Panel title="Investigación en curso" meta={<span className="quiet">{data.model_version}</span>}>
    <div className="panel-body"><dl className="metrics"><div><dt>Trabajos activos</dt><dd>{active}</dd></div><div><dt>En ejecución</dt><dd>{running}</dd></div>
      <div><dt>Completados en 24 horas</dt><dd>{completed}</dd></div></dl>
      <p className="muted">La búsqueda combina revisiones con descubrimiento de empresas nuevas, alterna sectores y evita cotizaciones duplicadas del mismo emisor. La prioridad ordena el trabajo; no es una señal de compra.</p>
      <label className="search-field"><input aria-label="Filtrar cola de investigación" placeholder="Filtrar empresa o símbolo" value={search} onChange={e=>{setSearch(e.target.value);setLimit(10);}}/></label>
    </div>
    {rows.length ? <div className="table-scroll"><table><thead><tr><th>Orden</th><th>Empresa</th><th>Motivo y búsqueda</th><th>Estado</th><th>Disponible desde</th></tr></thead>
      <tbody>{rows.slice(0,limit).map(job=><tr key={job.id}><td>{job.queue_rank}</td><td><strong>{job.symbol}</strong><small className="cell-sub">{job.name}</small></td>
        <td>{reason[job.reason ?? ""] ?? "Análisis programado"}
          {job.selection_lane && <small className="cell-sub">{job.selection_lane==="DISCOVERY" ? "Empresa nueva" : job.selection_lane==="HELD" ? "Posición mantenida" : "Actualización de cobertura"}{job.selection_sector && " · "+job.selection_sector.replaceAll("_"," ").toLocaleLowerCase()}</small>}
          {job.error && <details><summary>Reintento y fuente pendiente</summary>{job.error}</details>}</td>
        <td><Badge state={job.state}/></td><td>{date(job.due_at)}</td></tr>)}</tbody></table></div> :
      <Empty>{search ? "No hay empresas para este filtro." : "No hay trabajos pendientes en este instante."}</Empty>}
    {rows.length>limit && <div className="pager"><button className="button secondary small" onClick={()=>setLimit(limit+10)}>Mostrar 10 más</button><span className="muted">{Math.min(limit,rows.length)} de {rows.length} visibles</span></div>}
    <p className="panel-body muted manager-footnote">Cola consultada: {data.jobs.length} de {active} trabajos activos. Reposición cada {data.refill_cadence_seconds} s. El orden y las fechas proceden de trabajos reales; no indican una hora garantizada de finalización.</p>
    {!!data.recent.length && <details className="panel-body"><summary>Últimos resultados de investigación</summary>
      <div className="table-scroll"><table><thead><tr><th>Empresa</th><th>Resultado</th><th>Motivo pendiente</th><th>Fecha</th></tr></thead>
        <tbody>{data.recent.map(row=><tr key={row.symbol+row.as_of}><td>{row.symbol}</td><td><Badge state={row.status}/></td><td>{row.reason ?? "Análisis generado"}</td><td>{date(row.as_of)}</td></tr>)}</tbody></table></div>
    </details>}
    {!!data.shortlist?.length && <details className="panel-body"><summary>Candidatas en evaluación · todavía sin orden de compra</summary>
      <div className="table-scroll"><table><thead><tr><th>Empresa y análisis</th><th>Potencial del modelo</th><th>Condiciones pendientes</th><th>Investigación programada</th></tr></thead>
        <tbody>{data.shortlist.map(row=><tr key={row.symbol}><td><a className="text-link" href={"#investigacion/"+row.analysis_id}>{row.symbol}</a><small className="cell-sub">{row.name} · {date(row.analysis_as_of)}</small></td>
          <td>{pc(row.upside)}</td><td>{row.blockers.slice(0,3).map(code=>blocker[code] ?? "Otro criterio de elegibilidad pendiente").join(" · ")}</td>
          <td>{row.research_state ? <Badge state={row.research_state}/> : "Sin trabajo pendiente en este instante"}</td></tr>)}</tbody></table></div>
    </details>}
  </Panel>;
}
