import { Fragment,lazy,Suspense,useEffect,useRef,useState,type ReactNode } from "react";
import { ArrowDownToLine,RefreshCw } from "lucide-react";
import { api,date,eur,follow,integer,num,pc,type Account,type Job } from "./api";
import { Badge,Empty,ErrorBox,Loading,Panel,SearchField,useQuery } from "./components";
import { availablePosition,OpenPositions,PortfolioBalances,PositionDialog,positionsFromNav,
  type Movement,type PortfolioNav,type Position,type PositionLot } from "./positions";
import { DecisionThesis,NextPurchases,ScheduledPurchases,REASONS,THESIS,engineLabels,type ManagerDecision } from "./manager-decisions";
import { DeploymentPlan,JointPurchases,ResearchActivity,SourceConnections,type Deployment,type JointAllocation,type ResearchPipeline } from "./manager-activity";
import { ManagerEvidence,type ShadowPortfolio } from "./manager-evidence";
import { CorporateActions } from "./corporate-actions";
import {TradeInbox,TradeJournal,EmailAlerts} from "./trade-journal";
import {QuantSuite} from "./quant-suite";
import {MarkovSelection,type MarkovReport} from "./markov-selection";
import {CashReadout,ManagerLearning,type CashAnalysis} from "./manager-understanding";

type Section="resumen"|"decisiones"|"investigacion"|"riesgo"|"resultados"|"aprendizaje"|"actividad"|"conexiones"|"politica";
const sections:[Section,string][]=[["resumen","Resumen"],["decisiones","Decisiones"],["riesgo","Riesgo"],["resultados","Resultados"],
  ["aprendizaje","Aprendizaje"],["investigacion","Investigación"],["actividad","Actividad"],["conexiones","Conexiones"],["politica","Mandato y reglas"]];
const actions:Record<string,string>={BUY:"Comprar",OVERWEIGHT:"Ampliar",TRIM:"Reducir",EXIT:"Cerrar",HOLD:"Mantener",WAIT:"Esperar",FREE_CALL:"Recuperar capital"};
const riskPc=(value?:number)=>value==null ? "—" : (value*100).toLocaleString("es-ES",{minimumFractionDigits:2,maximumFractionDigits:3})+" %";
const ruleLabels:Record<string,[string,string]>={min_cap_eur:["Capitalización mínima","EUR"],min_observed_coverage:["Cobertura mínima de datos","%"],
  min_roiic_5y:["ROIIC mínimo a cinco años","%"],min_fcf_conversion:["Conversión mínima a caja libre","×"],
  min_cfo_margin:["Margen mínimo de caja operativa","%"],min_operating_margin:["Margen operativo mínimo","%"],
  max_price_earnings:["PER máximo","×"],min_passed_criteria:["Criterios documentados mínimos",""],
  max_model_fragility:["Máxima fracción del modelo bajo precio","%"],max_mc_rejection:["Simulaciones fuera de dominio máximas","%"],
  min_business_coverage:["Cobertura mínima del negocio","%"],value_min_margin_of_safety:["Margen de seguridad mínimo value","%"],
  min_daily_turnover_eur:["Negociación diaria mínima","EUR"],countries:["Mercados admitidos",""],sectors:["Sectores admitidos",""]};
type Tail={es95_daily:number;var95_daily?:number;annualized_volatility?:number};
type AdaptiveRisk={symbols:string[];volatility_scale:number[];covariance_shrinkage:number;
  current_worst_es95:number;target_worst_es95:number;half_life_intervals:number};
type PriceRefresh={total:number;fresh:number;marks?:{symbol:string;status:string}[]};
type Diagnostics={status:string;observations:number;tail_observations:number;effective_positions:number;
  contributions:{symbol:string;weight:number;es_contribution:number}[];
  sampling_interval:{low:number;high:number;draws:number;block_length:number}};
type View={at:string;nav:PortfolioNav|null;positions?:Position[];scheduler_active?:boolean;cash_analysis?:CashAnalysis|null;
  heartbeat?:{updated_at:string;value?:{launch_authority?:boolean}}|null;
  deferred_count?:number;deferred_reason?:string|null;
  deployment?:Deployment;research_pipeline?:ResearchPipeline;purchase_plans?:ManagerDecision[];previous_purchases?:ManagerDecision[];
  review_job?:Job&{due_at:string;attempts:number};
  decisions:ManagerDecision[];jobs:(Job&{symbol?:string;kind:string;due_at:string})[];sales:Movement[];
  history:{at:string;nav_cents:number}[];minimum_purchase_cents:number;
  current?:{id:string;at:string;summary:{candidate_reviews:number;eligible_candidates:number;
    research_engines?:Record<string,number>;
    markov_selection?:MarkovReport;
    joint_allocation?:JointAllocation;shadow_analysis?:ShadowPortfolio;risk_diagnostics?:Diagnostics;
    opportunity_flow?:{eligible_candidates:number;fixed_thesis_pending:number;purchase_intents:number;sized_purchases:number;
      executed_purchases:number;deferred_purchases:number;hard_risk_block:boolean};
    regime?:{status:string;state?:string;change_probability:number;volatility_ratio:number};
    factor_risk?:{status:string;correlation_one_three_sigma_loss:number;concentration:Record<string,Record<string,number>>};
    economic_plan?:{status:string;stages:number;stage_sessions:number;sequence:Record<string,number>[];
      alternatives:{action:string;status:string;utility_gap:number|null}[]};
    risk_controls?:{volatility_buy_guard?:boolean;recent_current_volatility?:number;target_annual_volatility?:number};
    current_book_risk?:Tail&{status:string;observations?:number};
    executed_risk?:Tail&{status?:string;es95_change?:number};portfolio_guard?:{risk_stop:boolean;missing_risk_symbols?:string[];buy_blocker?:string|null;
      allocation_blocker?:string|null;
      isolated_evidence?:{symbol:string;reasons:string[]}[]};
    optimizer?:{current_risk:Tail;target_risk:Tail;observations:number;turnover:number;adaptive_risk?:AdaptiveRisk}}}};
const ValueChart=lazy(()=>import("./research").then(module=>({default:module.LineChart})));
const Performance=lazy(()=>import("./manager-performance").then(module=>({default:module.ManagerPerformance})));
const EquityOverview=lazy(()=>import("./manager-performance").then(module=>({default:module.EquityOverview})));
const ExternalConnections=lazy(()=>import("./quant-integrations").then(module=>({default:module.QuantIntegrations})));
const researchPanels = {
  dossier:["Investigación y validación",lazy(()=>import("./deep-research").then(m=>({default:m.DeepResearch})))],
  signals:["Modelos y calibración",lazy(()=>import("./quant-research").then(m=>({default:m.QuantResearch})))],
  models:["Modelos financieros",lazy(()=>import("./financial-models").then(m=>({default:m.FinancialModels})))],
  methods:["Métodos cuantitativos",lazy(()=>import("./quant-mode").then(m=>({default:m.QuantMode})))],
  pipeline:["Pipeline de señales",lazy(()=>import("./alpha-pipeline").then(m=>({default:m.AlphaPipeline})))],
  integrations:["Integraciones",lazy(()=>import("./quant-integrations").then(m=>({default:m.QuantIntegrations})))],
} as const;
const explanation=(row:ManagerDecision)=>REASONS[row.document.settlement_reason ?? row.document.purchase_blocker ?? row.document.reasons[0]] ?? "Consultar la evidencia de esta decisión";

function DecisionHistory({data,save}:{data:View;save:(row:ManagerDecision)=>ReactNode}) {
  const [search,setSearch]=useState("");
  const [history,setHistory]=useState(false);
  const [status,setStatus]=useState("ALL");
  const [limit,setLimit]=useState(10);
  const [page,setPage]=useState(0);
  const [expanded,setExpanded]=useState<string>();
  const params=new URLSearchParams({q:search,before:data.current?.id??"",limit:"25",offset:String(page*25)});
  if(status!=="ALL")params.set("status",status);
  const archived=useQuery<{rows:ManagerDecision[];has_more:boolean}>(history&&data.current ? "/portfolio/manager/decisions?"+params : null);
  const rows=data.decisions.filter(row=>(status==="ALL" || row.status===status)
    && `${row.symbol} ${row.document.name ?? ""}`.toLocaleLowerCase().includes(search.toLocaleLowerCase()))
    .sort((a,b)=>Number(b.status==="DEFERRED")-Number(a.status==="DEFERRED") || a.symbol.localeCompare(b.symbol));
  const displayed=history ? archived.data?.rows : rows.slice(0,limit);
  return <Panel title={history ? "Historial reciente de decisiones" : "Decisiones de la última revisión"}>
    <div className="toolbar manager-filters"><SearchField value={search} onChange={v=>{setSearch(v.slice(0,100));setLimit(10);setPage(0);}}/>
      <label>Estado<select value={status} onChange={e=>{setStatus(e.target.value);setLimit(10);setPage(0);}}>
        <option value="ALL">Todos</option><option value="DEFERRED">Aplazadas</option><option value="EXECUTED">Ejecutadas</option><option value="OBSERVED">Sin operación</option>
      </select></label><label className="check-label"><input type="checkbox" checked={history} onChange={e=>{setHistory(e.target.checked);setPage(0);}}/> Ver revisiones anteriores</label></div>
    {archived.error && <ErrorBox error={archived.error}/>}
    {displayed?.length ? <div className="table-scroll"><table><thead><tr><th>Empresa</th><th>Decisión y estado</th><th>Acciones · peso</th><th>Motivo y evidencia</th></tr></thead><tbody>
      {displayed.map(row=>{
        const key=row.id+"-"+row.symbol, open=expanded===key, detailId="decision-detail-"+key;
        return <Fragment key={key}><tr>
        <td>{row.analysis_id ? <a className="text-link" href={"#investigacion/"+row.analysis_id}>{row.symbol}</a> : row.symbol}
          <small className="cell-sub">{row.document.name}</small>{history && <small className="cell-sub">{date(row.at)}</small>}</td>
        <td>{actions[row.action] ?? row.action}<small className="cell-sub">{row.status==="EXECUTED" ? "Ejecutada" : row.status==="DEFERRED" ? "Aplazada" : "Sin operación"}</small>
          <small className="cell-sub">{THESIS[row.document.thesis?.status ?? ""] ?? "Tesis pendiente"}</small></td>
        <td>{integer.format(row.document.current_units)} → {integer.format(row.document.target_units)}
          <small className="cell-sub">{pc(row.document.current_weight)} → {pc(row.document.target_weight)}</small></td>
        <td>{explanation(row)} <div className="manager-decision-actions">
          <button type="button" className="text-link" aria-expanded={open} aria-controls={open?detailId:undefined}
            onClick={()=>setExpanded(open?undefined:key)}>{open?"Ocultar cálculo":"Ver tesis y cálculo"}</button>
          {save(row)}</div></td></tr>
        {open&&<tr><td colSpan={4} className="manager-decision-detail" id={detailId}>
          <DecisionThesis document={row.document}/>
          {row.analysis_id && <p><a className="text-link" href={`/api/research/${row.analysis_id}/download/pdf`}>Informe PDF</a> · <a className="text-link" href={`/api/research/${row.analysis_id}/download/xlsx`}>Excel</a></p>}
        </td></tr>}</Fragment>;
      })}
    </tbody></table></div> : displayed || !data.current ? <Empty>No hay decisiones para estos filtros.</Empty> : !archived.error && <Loading/>}
    {history && (page>0 || archived.data?.has_more) && <div className="pager">
      <button className="button secondary small" disabled={!page} onClick={()=>setPage(page-1)}>Anterior</button>
      <span className="muted">Página {page+1}</span>
      <button className="button secondary small" disabled={!archived.data?.has_more} onClick={()=>setPage(page+1)}>Siguiente</button>
    </div>}
    {!history && rows.length>limit && <div className="pager"><button className="button secondary small" onClick={()=>setLimit(limit+10)}>Mostrar 10 más</button><span className="muted">{limit} de {rows.length}</span></div>}
  </Panel>;
}

function RiskReadout({data}:{data:View}) {
  const summary=data.current?.summary,risk=summary?.optimizer,executed=summary?.executed_risk,d=summary?.risk_diagnostics;
  const current=summary?.current_book_risk;
  const adaptive=risk?.adaptive_risk;
  return <Panel title="Riesgo del libro y del objetivo"><div className="panel-body">
    <p className="muted">ES 95 %: pérdida media en la cola histórica del 5 % de intervalos más desfavorables. Una orden aplazada no cambia el riesgo del libro.</p>
    <dl className="metrics"><div><dt>ES antes de las órdenes</dt><dd>{current?.status==="INCOMPLETE" ? "Sin cobertura" : riskPc(current?.es95_daily ?? risk?.current_risk.es95_daily)}</dd></div>
      <div><dt>ES del objetivo calculado</dt><dd>{riskPc(risk?.target_risk.es95_daily)}</dd></div>
      <div><dt>ES tras las órdenes ejecutadas</dt><dd>{executed?.status==="INCOMPLETE" ? "Sin cobertura" : riskPc(executed?.es95_daily)}</dd></div>
      <div><dt>Intervalos comunes en EUR</dt><dd>{current?.observations ?? risk?.observations ?? "—"}</dd></div>
      {executed?.es95_change!=null && <div><dt>Cambio de ES del libro</dt>
        <dd>{(executed.es95_change*100).toLocaleString("es-ES",{signDisplay:"exceptZero",maximumFractionDigits:3})} p. p.</dd></div>}</dl>
    {adaptive && <details><summary>Riesgo condicionado por volatilidad reciente</summary>
      <dl className="metrics"><div><dt>Peor ES antes de operar</dt><dd>{riskPc(adaptive.current_worst_es95)}</dd></div>
        <div><dt>Peor ES del objetivo</dt><dd>{riskPc(adaptive.target_worst_es95)}</dd></div></dl>
      <p className="muted">El gestor penaliza el mayor ES entre la muestra histórica y los escenarios escalados por la volatilidad reciente. Usa una semivida de {adaptive.half_life_intervals} intervalos y conserva la cola original.</p>
      <p>{adaptive.symbols.map((symbol,i)=>`${symbol} ×${adaptive.volatility_scale[i].toLocaleString("es-ES",{maximumFractionDigits:2})}`).join(" · ")}</p>
      <p className="muted">Regularización de covarianza OAS: {pc(adaptive.covariance_shrinkage)}. Es un diagnóstico de estabilidad, separado de las colas que deciden los pesos.</p>
    </details>}
    {summary?.regime?.status==="AVAILABLE"&&<p>Estado del filtro de mercado: {({STABLE:"estable",TRANSITION:"transición",VOLATILE:"volátil"} as Record<string,string>)[summary.regime.state??""]??summary.regime.state}.
      <small className="cell-sub">Probabilidad de cambio reciente según el modelo: {pc(summary.regime.change_probability)}. Describe la cesta analizada; no es una probabilidad de caída futura.</small></p>}
    {summary?.factor_risk?.status==="AVAILABLE"&&<p>Estrés de dependencia: {riskPc(summary.factor_risk.correlation_one_three_sigma_loss)} del NAV con correlación uno y movimiento adverso de tres sigmas.
      <small className="cell-sub">Escenario sin probabilidad asignada; permite detectar diversificación que desaparece al aumentar la dependencia.</small></p>}
    {summary?.economic_plan&&<details><summary>Plan de compras y alternativas temporales</summary>
      {summary.economic_plan.status==="PLANNED"?<>
        <p>Plan a {summary.economic_plan.stages} etapas de {summary.economic_plan.stage_sessions} intervalos. Solo se ejecuta la primera etapa y se vuelve a calcular con datos nuevos.</p>
        <div className="table-scroll"><table><thead><tr><th>Empresa</th>{summary.economic_plan.sequence.map((_,i)=><th key={i}>Etapa {i+1}</th>)}</tr></thead><tbody>
          {Object.keys(summary.economic_plan.sequence[0]??{}).map(s=><tr key={s}><td>{s}</td>{summary.economic_plan!.sequence.map((stage,i)=><td key={i}>{pc(stage[s])}</td>)}</tr>)}
        </tbody></table></div>
      </>:<p className="muted">El plan económico requiere predicciones aprobadas para todas las posiciones incluidas. Mientras tanto, se usa la política base de riesgo y despliegue.</p>}
    </details>}
    {d?.status==="AVAILABLE" ? <>
      <dl className="metrics"><div><dt>Estabilidad del ES · intervalo del 90 %</dt><dd>{riskPc(d.sampling_interval.low)} – {riskPc(d.sampling_interval.high)}</dd></div>
        <div><dt>Posiciones efectivas por concentración</dt><dd>{d.effective_positions.toLocaleString("es-ES",{maximumFractionDigits:1})}</dd></div></dl>
      <p className="muted">{d.sampling_interval.draws} remuestreos en bloques de {d.sampling_interval.block_length} intervalos. Mide sensibilidad a la muestra; no es un intervalo de pérdidas futuras.</p>
      <div className="table-scroll"><table><thead><tr><th>Posición</th><th>Peso del NAV</th><th>Contribución al ES del NAV</th></tr></thead><tbody>
        {[...d.contributions].filter(r=>r.weight>0).sort((a,b)=>b.es_contribution-a.es_contribution).map(r=><tr key={r.symbol}><td>{r.symbol}</td><td>{pc(r.weight)}</td><td>{riskPc(r.es_contribution)}</td></tr>)}
      </tbody></table></div><p className="muted">Las contribuciones suman el ES del libro. Un valor negativo amortigua la cola observada.</p>
    </> : <p className="muted">La descomposición necesita una revisión nueva con series comunes completas.</p>}
    {data.current && <a className="text-link" href={`/api/portfolio/manager/runs/${data.current.id}/download`}>Descargar el cálculo completo</a>}
  </div></Panel>;
}

export function ManagerTerminal({book,accountLoading,onChanged,page,requestedSection}:{
  book:{account?:Account;lots:PositionLot[];events:Movement[]};accountLoading:boolean;onChanged:()=>void;
  page:"gestor"|"cartera";requestedSection:string;
}) {
  const [preferred]=useState(()=>sessionStorage.getItem("manager-section"));
  const section=sections.find(([id])=>id===(requestedSection||preferred))?.[0]??"resumen";
  const tabs=useRef<HTMLElement>(null);
  useEffect(()=>{
    const nav=tabs.current, button=nav?.querySelector<HTMLElement>(".selected");
    if (!nav||!button) return;
    const position=button.getBoundingClientRect(), viewport=nav.getBoundingClientRect();
    if(position.right>viewport.right) nav.scrollLeft+=position.right-viewport.right;
    if(position.left<viewport.left) nav.scrollLeft+=position.left-viewport.left;
  },[section]);
  function selectSection(section:Section) {
    sessionStorage.setItem("manager-section",section);
    window.location.hash=`${page}/${section}`;
  }
  const [researchPanel,setResearchPanel]=useState<keyof typeof researchPanels>("signals");
  const ResearchPanel=researchPanels[researchPanel][1];
  const view=useQuery<View>("/portfolio/manager?compact=true",10);
  const summary=view.data;
  const needsDetails=["decisiones","investigacion","riesgo","actividad"].includes(section);
  const details=useQuery<View>(section==="decisiones" ? "/portfolio/manager?decisions_only=true" : needsDetails ? "/portfolio/manager" : null,
    section==="decisiones" ? 0 : 30,summary?.current?.id);
  const saved=useQuery<ManagerDecision[]>(section==="decisiones" ? "/portfolio/manager/saved" : null);
  const [selected,setSelected]=useState<string>();
  const [pending,setPending]=useState(false),[error,setError]=useState("");
  const [bookRevision,setBookRevision]=useState(0);
  const [saving,setSaving]=useState<string>();
  const [refreshingPrices,setRefreshingPrices]=useState(false),[priceStatus,setPriceStatus]=useState("");
  const policy=useQuery<Record<string,number|string[]|null>>(section==="politica" ? "/portfolio/policy" : null);
  const adaptive=useQuery<{enabled:boolean;bands:Record<string,Record<string,[number,number]>>}>(section==="politica" ? "/portfolio/adaptive-policy" : null);
  const data=needsDetails?details.data:summary,nav=summary?.nav,account=book.account,current=data?.current;
  const job=summary?.review_job;
  const reviewing=!!job && ["QUEUED","RUNNING","RETRY"].includes(job.state);
  const positions=summary?.positions ?? positionsFromNav(nav);
  const chosen=positions.find(p=>p.symbol===selected || p.listings?.some(row=>row.symbol===selected));
  const heartbeat=summary?.heartbeat;
  const heartbeatAge=heartbeat && summary ? Date.parse(summary.at)-Date.parse(heartbeat.updated_at) : NaN;
  const alive=!view.error && (summary?.scheduler_active ?? (heartbeatAge>=0 && heartbeatAge<120000));
  const legacyDeferred=summary?.deferred_count===undefined ? (summary?.decisions??[]).filter(r=>r.id===summary?.current?.id&&r.status==="DEFERRED") : [];
  const deferredCount=summary?.deferred_count??legacyDeferred.length;
  const deferredReason=summary?.deferred_reason ? REASONS[summary.deferred_reason]??summary.deferred_reason :
    legacyDeferred[0] ? explanation(legacyDeferred[0]) : deferredCount ? "Consultar la evidencia de esta decisión" : "Sin órdenes aplazadas";
  const canWrite=!!account?.effective_authority;
  const workerCanWrite=account?.write_authority!==false && (heartbeat?.value?.launch_authority ?? canWrite);
  const guard=summary?.current?.summary.portfolio_guard;
  const riskControls=summary?.current?.summary.risk_controls;
  const waitReasons=new Map<string,number>();
  if(section==="decisiones")for(const row of data?.decisions??[]){
    if(row.action!=="WAIT" && row.status!=="DEFERRED")continue;
    const code=row.document.settlement_reason??row.document.reasons.at(-1);
    if(code && REASONS[code])waitReasons.set(code,(waitReasons.get(code)??0)+1);
  }
  const frequentWaits=[...waitReasons.entries()].sort((a,b)=>b[1]-a[1]).slice(0,3);
  const referenceSymbols=Object.keys(nav?.reference_buffers??{});
  const schedulerState=view.error ? "Estado del planificador no disponible" : !summary ? "Conectando con el gestor…" :
    alive ? "Planificador activo" : heartbeat ? "Planificador sin actividad reciente" : "Planificador sin actividad registrada";
  const executionState=!account ? "Cartera simulada sin configurar" : !workerCanWrite ? "Cartera simulada en solo lectura" :
    !account.enabled ? "Operaciones automáticas en pausa" : !alive ? "Operaciones automáticas a la espera del planificador" :
    account.managed===false ? "Compras simuladas por análisis habilitadas" : guard?.risk_stop ? "Compras bloqueadas por riesgo" :
    (nav?.allocation_ready??nav?.complete)===false ? "Compras en espera de cotizaciones de cartera" :
    riskControls?.volatility_buy_guard ? `Compras en espera por volatilidad del ${pc(riskControls.recent_current_volatility)} (objetivo ${pc(riskControls.target_annual_volatility)})` :
    guard?.buy_blocker ? REASONS[guard.buy_blocker]??guard.buy_blocker : "Gestión automática de cartera simulada habilitada";
  function refresh() {view.reload();setBookRevision(value=>value+1);if(needsDetails)details.reload();if(section==="decisiones")saved.reload();onChanged();}
  async function refreshPrices() {
    setRefreshingPrices(true);setError("");setPriceStatus("Consultando las cotizaciones de cada mercado…");
    try {
      const queued=await api<Job>("/portfolio/marks/refresh",{},AbortSignal.timeout(15000));
      const result=await follow(queued.id,()=>{},AbortSignal.timeout(120000)) as PriceRefresh;
      const stale = result.marks?.filter(mark=>mark.status==="STALE").map(mark=>mark.symbol) ?? [];
      const unavailable = result.marks?.filter(mark=>mark.status==="UNAVAILABLE").map(mark=>mark.symbol) ?? [];
      setPriceStatus([`Cotizaciones vigentes en ${result.fresh} de ${result.total} mercados consultados.`,
        stale.length ? `Precio caducado en ${stale.join(", ")}.` : "",
        unavailable.length ? `Consulta fallida en ${unavailable.join(", ")}.` : ""].filter(Boolean).join(" "));
      refresh();
    } catch(e){setError((e as Error).message);setPriceStatus("");}
    finally{setRefreshingPrices(false);}
  }
  async function review() {
    setPending(true);setError("");
    try {await api<Job>("/portfolio/manager/review",{},AbortSignal.timeout(15000));view.reload();}
    catch(e){setError((e as Error).message);} finally{setPending(false);}
  }
  function saveButton(row:ManagerDecision) {
    const key=row.id+row.symbol;
    const marked=saved.data?.some(item=>item.id===row.id&&item.symbol===row.symbol);
    return <button className="text-link" disabled={!saved.data || !!saving} aria-pressed={!!marked} onClick={async()=>{
      setSaving(key);setError("");
      try {await api(`/portfolio/manager/saved/${row.id}/${encodeURIComponent(row.symbol)}?saved=${!marked}`,{},AbortSignal.timeout(15000));saved.reload();}
      catch(e){setError((e as Error).message);} finally{setSaving(undefined);}
    }}>{saving===key ? "Guardando…" : marked ? "Quitar de guardadas" : "Guardar decisión"}</button>;
  }
  return <>
    {(view.error || details.error || saved.error || error) && <ErrorBox error={view.error || details.error || saved.error || error}/>}
    <div className="manager-command"><div role="status"><span className={alive ? "status-dot ready" : "status-dot"}/><strong>{schedulerState}</strong>
      {summary && !accountLoading && (section!=="resumen"||!summary.cash_analysis?.blocker||!alive||!account?.enabled||!workerCanWrite)
        && <small>{executionState}</small>}
      {summary && <small>Última actividad {date(heartbeat?.updated_at)} · última revisión {date(summary.current?.at)}</small>}</div>
      <div className="portfolio-page-actions"><button className="button secondary small" onClick={refresh}><RefreshCw size={14}/> Actualizar pantalla</button>
        <button className="button secondary small" disabled={refreshingPrices || !positions.length} onClick={refreshPrices}><RefreshCw size={14} className={refreshingPrices ? "spin" : ""}/> Actualizar precios</button>
        <button className="button secondary small" disabled={pending || reviewing || !account} onClick={review}><RefreshCw size={14} className={pending || reviewing ? "spin" : ""}/>{reviewing ? "Revisión en curso" : pending ? "Solicitando…" : "Revisar cartera"}</button></div>
    </div>
    {priceStatus && <div className="inline-status" role="status">{priceStatus}</div>}
    {job && (reviewing || (job.state==="FAILED" && Date.parse(job.created_at??"")>Date.parse(summary?.current?.at??"1970-01-01"))) &&
      <div className="inline-status" role="status"><Badge state={job.state}/>{job.error || (job.state==="RUNNING" ? "Evaluando cartera y candidatas" : "Revisión en cola")}
        {job.state==="RETRY" && <small> · Reintento a partir de {date(job.due_at)}</small>}</div>}
    <nav ref={tabs} className="manager-tabs" aria-label="Vistas del gestor">{sections.map(([id,label])=><button id={"vista-"+id} key={id} className={section===id ? "selected" : ""} aria-pressed={section===id} aria-controls="gestor-vista" onClick={()=>selectSection(id)}>
      {label}{id==="decisiones" && deferredCount>0 && <span className="manager-count" title={deferredReason}>{deferredCount}</span>}</button>)}</nav>
    <div id="gestor-vista" role="region" aria-labelledby={"vista-"+section}>
      {!data && !(needsDetails?details.error:view.error) && <Loading/>}
      {section==="resumen" && <>
        {summary?.cash_analysis&&<CashReadout cash={summary.cash_analysis} onRisk={()=>selectSection("riesgo")} onDecisions={()=>selectSection("decisiones")}/>}
        <Suspense fallback={<Loading/>}><EquityOverview onResults={()=>selectSection("resultados")} revision={String(bookRevision)}/></Suspense>
        {summary && <OpenPositions positions={positions} onSelect={setSelected} revision={String(bookRevision)}/>}
        {nav && <details className="manager-details"><summary>Desglose y conciliación del libro</summary>
          <PortfolioBalances nav={nav} initialCents={account?.initial_cents}/></details>}
        <details className="manager-details"><summary>Compras solicitadas y estado de ejecución</summary>
          <ScheduledPurchases canBuy={canWrite&&!!account?.enabled} onFilled={refresh}/></details>
        {!!referenceSymbols.length&&nav?.allocation_ready&&<p className="muted">Posiciones inmóviles con margen de riesgo: {referenceSymbols.join(", ")}.</p>}
        <p className="muted manager-footnote">Simulación en EUR. La hora del precio se muestra en cada posición. El resumen se actualiza cada 10 segundos.</p>
      </>}
      {section==="decisiones" && data && <>
        {current?.summary.opportunity_flow&&<Panel title="Proceso de compra"><div className="panel-body"><dl className="metrics">
          <div><dt>Candidatas elegibles</dt><dd>{current.summary.opportunity_flow.eligible_candidates}</dd></div>
          <div><dt>Intenciones con asignación</dt><dd>{current.summary.opportunity_flow.purchase_intents}</dd></div>
          <div><dt>Compras con acciones y presupuesto</dt><dd>{current.summary.opportunity_flow.sized_purchases}</dd></div>
          <div><dt>Compras ejecutadas / aplazadas</dt><dd>{current.summary.opportunity_flow.executed_purchases} / {current.summary.opportunity_flow.deferred_purchases}</dd></div>
        </dl><p className="muted">El ritmo de despliegue organiza trabajo y presupuesto; no impone un mínimo de compras. Una tesis pendiente queda inmóvil y sigue entrando en el riesgo de cartera cuando su precio y sus series están verificados.</p>
          {!!frequentWaits.length && <ul>{frequentWaits.map(([code,count])=><li key={code}>{REASONS[code]} · {count}</li>)}</ul>}
          {!!current.summary.portfolio_guard?.isolated_evidence?.length&&<p>Posiciones pendientes de nueva evidencia: {current.summary.portfolio_guard.isolated_evidence.map(p=>p.symbol).join(", ")}.</p>}
        </div></Panel>}
        <NextPurchases decisions={data.purchase_plans ?? []} runAt={current?.at} save={saveButton}/>
        <DecisionHistory data={data} save={saveButton}/>
        <Panel title="Decisiones guardadas">{saved.data?.length ? <div className="manager-watch-list">{saved.data.map(row=><article key={row.id+row.symbol}>
          <strong>{row.symbol} · {actions[row.action]??row.action}</strong><small className="cell-sub">{date(row.at)}</small>
          <p>{explanation(row)}</p><details><summary>Ver tesis guardada</summary><DecisionThesis document={row.document} analysis={row.analysis_id}/></details>{saveButton(row)}
        </article>)}</div> : saved.data ? <Empty>Guarda una decisión para volver a consultarla.</Empty> : !saved.error && <Loading/>}</Panel>
        <NextPurchases decisions={data.previous_purchases ?? []} previous save={saveButton}/>
        <details className="manager-details"><summary>Compras solicitadas</summary>
          <ScheduledPurchases canBuy={canWrite&&!!account?.enabled} onFilled={refresh}/></details>
        <MarkovSelection report={current?.summary.markov_selection}/>
        <details className="manager-details"><summary>Asignación conjunta</summary><JointPurchases data={current?.summary.joint_allocation}/></details>
        {current?.summary.research_engines && <Panel title="Cobertura de modelos financieros"><div className="panel-body"><dl className="metrics">
          {Object.entries(current.summary.research_engines).map(([name,count])=><div key={name}><dt>{engineLabels[name]??name}</dt><dd>{count} con salida</dd></div>)}
        </dl><small>Empresas de esta revisión con evidencia fechada disponible.</small></div></Panel>}
      </>}
      {(section==="resumen"||section==="actividad")&&<TradeInbox/>}
      {section==="investigacion" && <>
        <QuantSuite/>
        {data && <ResearchActivity data={data.research_pipeline}/>}
        <div className="toolbar"><label>Área de investigación <select value={researchPanel} onChange={e=>setResearchPanel(e.target.value as keyof typeof researchPanels)}>
          {Object.entries(researchPanels).map(([key,[title]])=><option key={key} value={key}>{title}</option>)}
        </select></label></div>
        <Suspense fallback={<Loading/>}><ResearchPanel/></Suspense>
      </>}
      {section==="riesgo" && data && <><RiskReadout data={data}/><ManagerEvidence shadow={current?.summary.shadow_analysis} reviewedAt={current?.at}/></>}
      {section==="aprendizaje" && <ManagerLearning/>}
      {section==="resultados" && <Suspense fallback={<Loading/>}><Performance deployment={summary?.deployment}/></Suspense>}
      {section==="conexiones" && <><SourceConnections/><Suspense fallback={<Loading/>}><ExternalConnections/></Suspense></>}
      {section==="actividad" && data && <>
        <TradeJournal/><EmailAlerts/>
        <Panel title="Evolución del valor neto" meta={<a className="text-link" href="/api/portfolio/nav/download"><ArrowDownToLine size={14}/> CSV</a>}>
          <div className="panel-body"><Suspense fallback={<Loading/>}><ValueChart values={data.history.map(r=>r.nav_cents/100)} labels={data.history.map(r=>r.at)} caption="Valor neto histórico en EUR"/></Suspense></div></Panel>
        <Panel title="Últimos 50 movimientos">{book.events.length ? <div className="table-scroll"><table><thead><tr><th>Movimiento</th><th>Empresa</th><th>Acciones</th><th>Importe</th><th>Fecha</th></tr></thead><tbody>
          {book.events.map(e=><tr key={e.id}><td>{e.kind==="BUY" ? "Compra" : e.kind==="SELL" ? "Venta" : e.kind}</td><td>{e.symbol}</td><td>{e.payload.quantity ?? "—"}</td><td>{eur(e.cash_amount_cents ?? e.amount_cents)}</td><td>{date(e.at)}</td></tr>)}</tbody></table></div> : <Empty>Sin movimientos registrados.</Empty>}</Panel>
        <details className="manager-details"><summary>Detalle de las ventas ejecutadas · últimas 50</summary><Panel title="Ventas">{data.sales.length ? <div className="table-scroll"><table><thead><tr><th>Empresa</th><th>Acciones</th><th>Importe neto</th><th>Comisión</th><th>Resultado realizado</th><th>Fecha</th></tr></thead><tbody>
          {data.sales.map(e=><tr key={e.id}><td>{e.symbol}</td><td>{e.payload.quantity ?? "—"}</td><td>{eur(e.cash_amount_cents ?? e.amount_cents)}</td><td>{eur(e.payload.fees_cents)}</td><td>{eur(e.payload.realized_pnl_cents)}</td><td>{date(e.at)}</td></tr>)}</tbody></table></div> : <Empty>Sin ventas ejecutadas.</Empty>}</Panel></details>
        <CorporateActions canWrite={canWrite} onChanged={refresh}/>
      </>}
      {section==="politica" && <><DeploymentPlan data={data?.deployment}/><Panel title="Reglas de ejecución"><div className="panel-body"><dl className="metrics">
        <div><dt>Compra automática mínima</dt><dd>{eur(data?.minimum_purchase_cents)}</dd><small>Las órdenes por acciones enteras tienen su propio presupuesto</small></div>
        <div><dt>Máximo por posición</dt><dd>{pc(data?.deployment?.max_position_weight)}</dd><small>Sobre el patrimonio neto total</small></div></dl>
        <p>Las ventas para rebalancear o sustituir posiciones esperan 30 días desde la compra de los lotes afectados. El gestor puede vender antes si una tesis posterior a la compra se deteriora o se activa una salida por riesgo.</p>
        <p>Las compras requieren datos vigentes, liquidez y sesión regular abierta. Las órdenes por importe objetivo pueden superar los cupos de asignación automática por estilo y régimen. Siguen sujetas al efectivo, los límites por posición, región y sector y el volumen negociado.</p>
        {adaptive.data&&<details open><summary>{adaptive.data.enabled?"Horquillas de selección activas":"Selección fija solicitada"}</summary>
          <p>La política ajusta cada umbral por calidad, incertidumbre, sector y macro disponible. El detalle de cada decisión muestra el valor aplicado. El número de compras no modifica los umbrales.</p>
          {Object.entries(adaptive.data.bands).map(([strategy,bands])=><details key={strategy}><summary>{strategy}</summary><dl className="metrics">{Object.entries(bands).map(([key,band])=><div key={key}><dt>{ruleLabels[key]?.[0]??key.replaceAll("_"," ")}</dt><dd>{key.includes("price_earnings")||key.includes("fcf_conversion")?`${num(band[0])} a ${num(band[1])}×`:`${pc(band[0])} a ${pc(band[1])}`}</dd></div>)}</dl></details>)}
          <p className="muted">Se mantienen los controles de integridad, liquidez y concentración. Las bandas expertas todavía requieren la validación histórica completa.</p>
        </details>}
        {policy.error && <ErrorBox error={policy.error}/>}<details><summary>Consultar referencias guardadas antes del ajuste contextual</summary><p>Los criterios elásticos usan las horquillas activas; estas cifras guardadas son referencias, no el umbral aplicado a todas las empresas.</p><dl className="metrics">{Object.entries(policy.data ?? {}).map(([key,value])=>{
          const [label,unit]=ruleLabels[key] ?? ["Filtro adicional",""];
          return <div key={key}><dt>{label}</dt><dd>{Array.isArray(value) ? value.join(", ") : value==null ? "Sin restricción" : unit==="%" ? pc(value) : value.toLocaleString("es-ES")+" "+unit}</dd></div>;
        })}</dl></details>
      </div></Panel></>}
    </div>
    {selected && <PositionDialog key={selected} symbol={selected} listings={chosen?.listings} onMarketSelect={setSelected} canSell={canWrite} close={()=>setSelected(undefined)}
      revision={String(bookRevision)} fallback={!summary?.positions && chosen ? availablePosition(chosen,book.lots,book.events,data?.decisions ?? []) : undefined} onSold={refresh}/>}
  </>;
}
