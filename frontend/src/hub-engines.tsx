import { MacroPanel } from "./valuation-review";
import { useQuery, Badge, Empty, ErrorBox, Loading, PageHead, Panel, ReportDownload } from "./components";
import { date, pc, num } from "./api";
import type { Dashboard } from "./portfolio-page";

const names:Record<string,string>={qlib:"Qlib",kronos:"Kronos",tsfm:"TSFM",finbert:"FinBERT",fingpt:"FinGPT",finer:"FiNER"};
const tasks:Record<string,string>={qlib:"Retorno relativo",kronos:"Precio y volumen",tsfm:"Series temporales",finbert:"Sentimiento",fingpt:"Clasificación",finer:"Codificación SEC-BERT"};
type Coverage={archived_raw_captures:number;activity_24h:{reports:number;engines:Record<string,{
  latest_status:string;latest_completed:boolean;completed:number;last_success_symbol?:string;last_success_at?:string}>}};
type Validation={error_patterns?:{estimate:number;applied:boolean;rmse:{base:number;candidate:number;published:number}};scale?:number;raw_mse?:number;estimate:number;observations:number;skill?:number;rmse:number;baseline_zero:number;baseline_mean:number;
  folds:{origin:string;through:string;predicted:number;realized:number}[]};
type Engine={status:string;elapsed_seconds?:number;interpretation?:string;latest_active_return?:Record<string,number>;
  predictions?:{label?:string;answer?:string}[];forecasts?:Record<string,{predicted_close?:number[];chronos_sample_mean?:number}>};
export type Outputs={macro?:import("./valuation-review").Macro;neural_validation?:Validation;external_engines?:{completed:string[];results:Record<string,Engine>}};

function describe(row:Engine,symbol:string){
  const prediction=row.forecasts?.[symbol];
  if(row.latest_active_return?.[symbol]!=null)return pc(row.latest_active_return[symbol])+" frente a efectivo sin interés";
  if(prediction?.predicted_close)return "Último cierre estimado · "+num(prediction.predicted_close.at(-1));
  if(prediction?.chronos_sample_mean!=null)return "Chronos · "+pc(prediction.chronos_sample_mean);
  const labels:Record<string,string>={positive:"positivo",negative:"negativo",neutral:"neutro"};
  if(row.predictions)return row.predictions.map(p=>labels[p.label||p.answer||""]||"sin clasificar").join(" · ");
  return row.interpretation??row.status;
}

export function ModelPanel({data,symbol}:{data:Outputs;symbol:string}) {
  const net=data.neural_validation,external=data.external_engines;
  return <Panel title="Modelos y validación temporal" meta={<span className="quiet">Solo investigación</span>}>
    {net&&<div className="panel-body"><dl className="metrics">
      <div><dt>Red · 63 sesiones</dt><dd>{pc(net.error_patterns?.estimate??net.estimate)}</dd></div>
      <div><dt>Bloques de prueba</dt><dd>{net.observations}</dd></div>
      <div><dt>Error cuadrático medio (raíz)</dt><dd>{pc(net.rmse)}</dd></div>
      <div><dt>Error cuadrático frente a la referencia</dt><dd className={net.skill==null?"":net.skill>0?"positive":"negative"}>
        {net.skill==null?"Sin referencia":net.skill===0?"Igual":pc(Math.abs(net.skill))+(net.skill>0?" menor":" mayor")}</dd></div>
    </dl>
    <p>En {net.observations} bloques de 63 sesiones, la raíz del error cuadrático medio fue del {pc(net.rmse)} para la red, del {pc(Math.sqrt(net.baseline_zero))} al suponer retorno cero y del {pc(Math.sqrt(net.baseline_mean))} al usar la media histórica.</p>
    <p className="quiet">El porcentaje de mejora o deterioro compara errores cuadráticos con la mejor referencia. La rentabilidad estimada aparece en «Red · 63 sesiones». Esta red de prueba no vota. El gestor mide por separado el rendimiento de la red adaptativa con cierres nuevos.</p>
    {net.error_patterns&&<p>Corrección por sesgo {net.error_patterns.applied?"aplicada":"en evaluación"}. Error histórico base {pc(net.error_patterns.rmse.base)}, candidato {pc(net.error_patterns.rmse.candidate)} y publicado {pc(net.error_patterns.rmse.published)}.</p>}
    {net.raw_mse!=null&&<p>Antes de calibrar, la raíz del error cuadrático medio era {pc(Math.sqrt(net.raw_mse))}. La estimación actual conserva el {pc(net.scale)} de la señal inicial.</p>}
    <details><summary>Predicciones fuera de muestra</summary><div className="table-scroll"><table><thead><tr><th>Origen</th><th>Vencimiento</th><th>Red</th><th>Observado</th></tr></thead>
      <tbody>{net.folds.map(f=><tr key={f.origin}><td>{date(f.origin)}</td><td>{date(f.through)}</td><td>{pc(f.predicted)}</td><td>{pc(f.realized)}</td></tr>)}</tbody></table></div></details></div>}
    {external&&<div className="table-scroll"><table><thead><tr><th>Motor</th><th>Resultado · precio a 5 pasos o texto</th><th>Tiempo</th></tr></thead>
      <tbody>{Object.entries(external.results).map(([k,row])=><tr key={k}><td>{names[k]}</td><td>{external.completed.includes(k)?describe(row,symbol):row.status==="INPUT_UNAVAILABLE"?"Sin datos aptos":row.status}</td>
      <td>{row.elapsed_seconds==null?"—":num(row.elapsed_seconds)+" s"}</td></tr>)}</tbody></table></div>}
  </Panel>;
}

export function PartialPage({id}:{id:string}){
  const job=useQuery<{result?:Outputs & {symbol:string;reason:string;status:string;synthesis:{net_ev:number;conservative_ev:number}}}>("/jobs/"+id);
  if(!job.data)return job.error?<ErrorBox error={job.error}/>:<Loading/>;
  const data=job.data.result;
  if(data?.status!=="PRICE_ONLY")return <Empty>Este trabajo no contiene un estudio parcial.</Empty>;
  return <><PageHead title={data.symbol+" · Solo precios"} subtitle="Sin valoración fundamental ni entrada en cartera." action={<ReportDownload id={id} symbol={data.symbol} partial/>}/>
    <Panel title="Retorno estimado a 63 sesiones"><div className="panel-body">
      EV neto {pc(data.synthesis.net_ev)} · Bajo estrés {pc(data.synthesis.conservative_ev)}
      <p className="muted">{data.reason}</p></div></Panel>
    {data.macro&&<MacroPanel macro={data.macro}/>}<ModelPanel data={data} symbol={data.symbol}/></>;
}

type Scores=Record<string,{rmse:number;mae:number;bias:number;skill:number|null;wins:number;contribution:number|null;vs_prior?:number;filters?:{raw:number;legacy:number;clipped:number}}>;
type Audit={at:string;blocks:number;partial:number;models:Scores;recent:Scores;full:Scores;
  live?:{tracked:number;blocks:number;models:Scores};
  series:{symbol:string;id:string;partial:boolean;flagged:number;sessions:number;quality?:{clipped:number;flat:number};blocks:{origin:string;through:string}[]}[];
  excluded:{symbol:string;reason:string}[]};
const labels:Record<string,string>={zero:"Retorno cero",historical:"Media histórica bruta",committee:"Comité",adjusted:"Comité ajustado",
  online_v2:"Adaptativa v2",shadow_v2:"Neuronal v2",heuristic_v2:"Heurístico v2",drift:"Media regularizada",
  shadow:"Red en prueba",online:"Red adaptativa",quantitative:"Cuantitativo",heuristic:"Heurístico",stochastic:"Estocástico",probabilistic:"Probabilístico"};

function ValidationPanel(){
  const query=useQuery<Audit>("/validation/prices",900);
  const d=query.data;
  if(query.error)return <ErrorBox error={query.error}/>;
  if(!d)return <Panel title="Comprobando los cierres archivados"><Loading/></Panel>;
  const n=d.series.length;
  return <Panel title="Precisión histórica a 63 sesiones" meta={<a className="text-link" href="/api/validation/prices" download="validacion-precios.json">Descargar predicciones JSON</a>}>
    <div className="panel-body">
      <p>{n} cotizaciones únicas · {n-d.partial} informes completos · {d.partial} solo precios · {d.blocks} bloques · {d.excluded.length} exclusiones</p>
      {n>0&&<>
        {d.models.online_v2&&<>
          <h3>Modelos en prueba · sin voto</h3>
          <p>Reducción del error cuadrático frente a cada versión anterior. Los valores negativos indican deterioro.</p>
          <div className="table-scroll"><table><thead><tr><th>Variante</th><th>Histórico</th><th>Últimos 4 bloques</th><th>Solo completos</th><th>Frente a media regularizada</th><th>En vivo frente a cero o media</th></tr></thead>
            <tbody>{["online_v2","shadow_v2","heuristic_v2"].map(k=><tr key={k}><td>{labels[k]}</td><td>{pc(d.models[k].vs_prior)}</td><td>{pc(d.recent[k]?.vs_prior)}</td><td>{pc(d.full[k]?.vs_prior)}</td>
              <td>{pc(d.models.drift.rmse?1-(d.models[k].rmse/d.models.drift.rmse)**2:null)}</td><td>{pc(d.live?.models[k]?.skill)}</td></tr>)}</tbody></table></div>
          <p className="quiet">Seguimiento prospectivo · {d.live?.tracked??0} series · {d.live?.blocks??0} bloques vencidos. Se fija cada previsión y se cuentan 63 sesiones desde el primer cierre de fecha posterior al registro. El histórico no cuenta como evidencia en vivo.</p>
          <details><summary>¿Ayuda filtrar los extremos?</summary>
            <p>RMSE de cada red con las mismas fechas y retornos observados. Cuanto menor, mejor. El filtro anterior reemplaza extremos por la mediana. El nuevo limita su magnitud con los 31 datos anteriores y conserva el signo.</p>
            <div className="table-scroll"><table><thead><tr><th>Red</th><th>Sin filtro</th><th>Filtro anterior</th><th>Límite robusto</th></tr></thead>
              <tbody>{["online_v2","shadow_v2"].map(k=><tr key={k}><td>{labels[k]}</td><td>{pc(d.models[k].filters?.raw)}</td><td>{pc(d.models[k].filters?.legacy)}</td><td>{pc(d.models[k].filters?.clipped)}</td></tr>)}</tbody></table></div>
          </details>
          <h3>Comparativa de todos los modelos</h3>
        </>}
        <p>El comité ajustado supera a ambas referencias en {d.models.adjusted.wins} de {n} cotizaciones por error cuadrático. Las dos redes se evalúan por separado.</p>
        <div className="table-scroll"><table><thead><tr><th>Estimación</th><th>RMSE</th><th>Error absoluto medio</th><th>Sesgo</th><th>Mejora</th><th>Últimos 4 bloques</th><th>Solo completos</th><th>Aporte al comité</th></tr></thead>
          <tbody>{Object.entries(d.models).map(([k,m])=><tr key={k}><td>{labels[k]}</td><td>{pc(m.rmse)}</td><td>{pc(m.mae)}</td><td>{pc(m.bias)}</td>
            <td>{pc(m.skill)}</td><td>{pc(d.recent[k]?.skill)}</td><td>{pc(d.full[k]?.skill)}</td>
            <td>{m.contribution==null?"—":num(m.contribution*10000)+" pb"}</td></tr>)}</tbody></table></div>
        <p className="quiet">La mejora mide cuánto baja el error cuadrático medio frente a la mejor referencia de cada muestra. Un valor negativo indica más error. El sesgo es la predicción menos el retorno observado. El aporte indica cuánto sube el RMSE al retirar ese voto del comité sin ajustar.</p>
        <p className="quiet">Cada cotización pesa igual. Se entrena con el pasado y se comparan bloques consecutivos de 63 sesiones con retornos sin suavizar, en moneda local, sin dividendos ni costes. Las empresas pueden compartir fechas y riesgos. La selección actual puede tener sesgo de supervivencia. Esta simulación histórica no mide el rendimiento de la cartera ni valida la tesis a tres años.</p>
        <details><summary>Calidad y periodo de cada serie · {date(d.at)}</summary>
          <div className="table-scroll"><table><thead><tr><th>Cotización</th><th>Primer pronóstico</th><th>Último vencimiento</th><th>Bloques</th><th>Filtro anterior / sesiones</th><th>Extremos limitados</th><th>Ventanas sin dispersión</th></tr></thead>
          <tbody>{d.series.map(s=><tr key={s.id}><td><a href={(s.partial?"#motores/":"#investigacion/")+s.id}>{s.symbol}</a></td><td>{date(s.blocks[0].origin)}</td><td>{date(s.blocks.at(-1)?.through)}</td><td>{s.blocks.length}</td><td>{s.flagged} / {s.sessions}</td><td>{s.quality?.clipped}</td><td>{s.quality?.flat}</td></tr>)}</tbody></table></div>
        </details>
      </>}
      {d.excluded.map(s=><p key={s.symbol}>{s.symbol} · {s.reason}</p>)}
      {!n&&<Empty>Sin series verificables para evaluar.</Empty>}
    </div>
  </Panel>;
}

export default function EnginesPage(){
  const mcp=useQuery<{authenticated:boolean;tools:{name:string}[]}>("/sources/financial-hub-mcp");
  const coverage=useQuery<Coverage>("/sources/financial-hub-mcp/pipeline",30);
  const state=useQuery<Dashboard>("/portfolio/autonomy",15);
  const info=coverage.data?.activity_24h;
  return <>
    <PageHead title="Motores y datos" subtitle="Las entradas proceden de Financial Hub MCP. Cada análisis conserva las capturas originales."
      action={mcp.data?.authenticated?<span className="mode">MCP autorizado</span>:<a className="button primary" href="/api/sources/financial-hub-mcp/login">Conectar Financial Hub</a>}/>
    {[mcp.error,coverage.error,state.error].filter(Boolean).map(e=><ErrorBox error={e} key={e}/>)}
    <ValidationPanel/>
    {info?<Panel title="Informes de las últimas 24 horas" meta={<span className="quiet">{info.reports} informes · {coverage.data?.archived_raw_captures} capturas acumuladas</span>}>
      <div className="table-scroll"><table><thead><tr><th>Motor</th><th>Función</th><th>Último informe</th><th>Cobertura</th><th>Último éxito</th></tr></thead>
        <tbody>{Object.entries(info.engines).map(([k,r])=><tr key={k}><td><strong>{names[k]}</strong></td><td>{tasks[k]}</td>
          <td>{r.latest_completed?<Badge state="DONE"/>:r.latest_status==="INPUT_UNAVAILABLE"?"Sin datos aptos":r.latest_status||"Sin informes"}</td>
          <td>{r.completed} / {info.reports}<progress value={r.completed} max={info.reports||1}/></td>
          <td>{r.last_success_symbol} <span className="quiet">{date(r.last_success_at)}</span></td></tr>)}</tbody></table></div>
      <p className="panel-body quiet">FiNER codifica los textos sin asignar etiquetas XBRL. Los modelos de lenguaje requieren titulares recientes en inglés. Los resultados de cinco pasos se mantienen separados del EV a 63 sesiones.</p>
    </Panel>:!coverage.error&&<Loading/>}
    <Panel title="Análisis recientes" meta={<span className="quiet">Planificador · {date(state.data?.heartbeat)}</span>}>
      {!state.data?.jobs.length?<Empty>Sin trabajos recientes</Empty>:<div className="table-scroll"><table><thead><tr><th>Acción</th><th>Solicitud</th><th>Estado</th><th>Diagnóstico</th></tr></thead>
        <tbody>{state.data.jobs.map(j=><tr key={j.id}><td><a className="text-link" href={j.result==="COMPLETE"?"#investigacion/"+j.id:j.result==="PRICE_ONLY"?"#motores/"+j.id:
          ["QUEUED","RETRY","RUNNING"].includes(j.state)?"#investigacion/trabajo/"+j.id:"#screener/"+encodeURIComponent(j.symbol||"")}>{j.symbol}</a></td><td>{date(j.created_at)}</td>
          <td><Badge state={j.result==="PRICE_ONLY"||j.result==="INSUFFICIENT_HISTORY"?"INCOMPLETE":j.state}/></td>
          <td>{(j.result==="PRICE_ONLY"||j.result==="COMPLETE")&&<><a className="text-link" download href={"/api/"+(j.result==="PRICE_ONLY"?"jobs":"research")+"/"+j.id+"/download/pdf"}>Descargar PDF ↓</a><br/></>}
            {j.result==="PRICE_ONLY"&&<strong>Solo precios · {j.engines?.length}/6 motores · EV neto {pc(j.net_ev)}<br/></strong>}{j.reason||j.error||j.result||"—"}</td></tr>)}</tbody></table></div>}
    </Panel>
  </>;
}
