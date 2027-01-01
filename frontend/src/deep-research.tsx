import {useState} from "react";
import {api,date,follow,num,pc,type Job} from "./api";
import {Empty,ErrorBox,Panel,useQuery} from "./components";

type Audit={requested_start:string;requested_end:string;benchmark_sessions:number;first_frozen_decision:string|null;blockers:string[]};
type Value={status:string;downside_es95?:number;model_ruin_frequency?:number;value_per_share?:Record<string,number>;valuation_currency?:string;macro_used?:boolean;
  evidence_review?:{thesis_support:number;thesis_challenges:number;arguments:{id:string;topic:string;observed:number;direction:string;implication:string}[]}};
type Report={as_of:string;macro:{status:string;measures:Record<string,number>;missing:string[];historical_vintage_verified:boolean};
  long_values:Record<string,Value>;historical_validation:{status:string;audit:Audit;manager_wins:boolean|null}};
const blockers:Record<string,string>={BENCHMARK_15_YEAR_COVERAGE_MISSING:"No hay 15 años completos de referencia",
  OFFICIAL_MSCI_WORLD_SERIES_MISSING_PROXY_ONLY:"Referencia ETF disponible; falta la serie oficial MSCI World",
  NO_FUNDAMENTAL_DECISIONS_AT_BEGINNING_OF_WINDOW:"Faltan decisiones con fundamentales disponibles al inicio del período",
  FILING_AVAILABILITY_PROVENANCE_INCOMPLETE:"Fechas de publicación de cuentas incompletas",
  HISTORICAL_UNIVERSE_AND_DELISTINGS_MISSING:"Falta el universo histórico con empresas deslistadas",
  AS_TRADED_AND_CORPORATE_ACTION_INPUTS_UNVERIFIED:"Falta conciliar precios de ejecución y acciones corporativas históricas",
  HISTORICAL_MACRO_RELEASE_VINTAGES_MISSING:"Faltan las versiones macro publicadas en cada fecha"};
const topics:Record<string,string>={MULTIYEAR_REVENUE_GROWTH:"Crecimiento anualizado de ingresos",MULTIYEAR_CASH_EARNINGS_RECONCILIATION:"Caja operativa / beneficio agregado",
  RECEIVABLES_VS_SALES:"Cambio de cuentas a cobrar / ventas",INVENTORY_VS_SALES:"Cambio de existencias / ventas",OBSERVED_SHARE_DILUTION:"Cambio de acciones diluidas",OBSERVED_RETURN_ON_CAPITAL_SPREAD:"ROIC observado menos descuento"};
const macroLabels:Record<string,string>={US_INFLATION:"Índice de precios EE. UU.",US_INFLATION_YOY:"Inflación anual EE. UU.",US_UNEMPLOYMENT:"Desempleo EE. UU. (%)",US_UNEMPLOYMENT_CHANGE_6M:"Cambio de desempleo en seis meses (puntos)",US_NOMINAL_DURATION:"Tesoro EE. UU. a diez años (%)",US_YIELD_CURVE:"Curva diez años menos dos años (puntos)",US_CREDIT_SPREAD:"Spread de crédito high yield (puntos)",EURO_AREA_POLICY_RATE:"Facilidad de depósito BCE (%)",JAPAN_REAL_GDP:"PIB real de Japón (miles de millones JPY 2015)",JAPAN_REAL_GDP_YOY:"Crecimiento anual del PIB real de Japón"};

export function DeepResearch(){
  const query=useQuery<{report:Report|null}>("/portfolio/deep-research",60);
  const [busy,setBusy]=useState(false),[error,setError]=useState("");
  const report=query.data?.report;
  async function run(){setBusy(true);setError("");try{
    const j=await api<Job>("/portfolio/deep-research",{});await follow(j.id,()=>{},AbortSignal.timeout(600000));query.reload();
  }catch(e){setError(String(e));}finally{setBusy(false);}}
  return <Panel title="Macro, valor a 15 años y MSCI World" meta={<button className="button secondary small" disabled={busy} onClick={run}>{busy?"Investigando…":"Actualizar investigación"}</button>}>
    <div className="panel-body">
      <p>Valor a largo plazo con reinversión, erosión del ROIC, colas Student‑t, regímenes persistentes, dilución y pérdida del capital. Los shocks adversos actúan conjuntamente. Sus frecuencias dependen de supuestos pendientes de calibración.</p>
      {(error||query.error)&&<ErrorBox error={error||query.error}/>}
      {!report?<Empty>La investigación profunda todavía no se ha ejecutado.</Empty>:<>
        <p className="muted">{date(report.as_of)} · Macro: {report.macro.status}. {report.macro.historical_vintage_verified?"Versiones históricas verificadas en las entradas recibidas.":"Las descargas actuales no se usan como versiones disponibles 15 años atrás."}</p>
        <details><summary>Evidencia macro recibida</summary><dl className="metrics">{Object.entries(report.macro.measures).map(([k,v])=><div key={k}><dt>{macroLabels[k]??k}</dt><dd>{k.endsWith("YOY")?pc(v):num(v)}</dd></div>)}</dl>
          <p className="muted">Cobertura parcial de EE. UU., eurozona y Japón. Geopolítica, exposición geográfica del emisor y otros países requieren evidencia adicional.</p></details>
        <details><summary>Valor y escenarios adversos por empresa</summary><div className="table-scroll"><table><thead><tr><th>Empresa</th><th>Valor P5 / mediana</th><th>Cola adversa de valoración</th></tr></thead><tbody>
          {Object.entries(report.long_values).map(([s,v])=><tr key={s}><td>{s}{v.evidence_review&&<details><summary>Tesis y objeciones documentadas</summary><p>{v.evidence_review.thesis_support} apoyos cuantificados y {v.evidence_review.thesis_challenges} alertas.</p>{v.evidence_review.arguments.map(a=><p key={a.id}><strong>{topics[a.topic]??a.topic}: {a.topic==="MULTIYEAR_CASH_EARNINGS_RECONCILIATION"?num(a.observed)+"×":pc(a.observed)}</strong><small className="cell-sub">{a.implication}</small></p>)}<p className="muted">Siguen pendientes la lectura del contenido de los documentos y la verificación de las hipótesis competitivas.</p></details>}</td><td>{v.value_per_share?`${num(v.value_per_share['0.05'])} / ${num(v.value_per_share['0.5'])} ${v.valuation_currency??''}`:"Modelo sectorial o datos pendientes"}</td><td>{v.downside_es95==null?"—":pc(v.downside_es95)}</td></tr>)}
        </tbody></table></div><p className="muted">Son valores condicionados a supuestos; no una predicción del precio de mercado ni una probabilidad de éxito.</p></details>
        <h3>Validación de gestión frente a MSCI World</h3>
        <p>{report.historical_validation.audit.requested_start} a {report.historical_validation.audit.requested_end} · {report.historical_validation.audit.benchmark_sessions} sesiones de referencia. Primera decisión congelada: {report.historical_validation.audit.first_frozen_decision??"sin datos"}.</p>
        <p><strong>{report.historical_validation.manager_wins===null?"Todavía no se puede validar al gestor con estos datos.":report.historical_validation.manager_wins?"Superación retrospectiva observada, pendiente de validación futura.":"El gestor no supera los criterios de validación."}</strong></p>
        <ul>{report.historical_validation.audit.blockers.map(b=><li key={b}>{blockers[b]??b}</li>)}</ul>
      </>}
    </div>
  </Panel>;
}
