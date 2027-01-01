import {useState} from "react";
import {api,date,follow,type Job} from "./api";
import {Empty,ErrorBox,Panel,useQuery} from "./components";

type Engine={source_present:boolean;inference_assets_ready:boolean;code_license:string;repository:string;
  weights:Record<string,{ready:boolean;license:string}>;pending?:string|null};
type Result={status:string;available_at?:string;elapsed_seconds?:number;outer_mse?:number;zero_active_baseline_mse?:number;
  improved_over_baseline?:boolean;error?:string;interpretation?:string};
type State={capabilities:{engines:Record<string,Engine>};latest_by_engine?:Record<string,Result>;report:null|{as_of:string;observations:number;
  results:Record<string,Result>;limitations:string[]}};
const labels:Record<string,string>={qlib:"Microsoft Qlib",kronos:"Kronos",tsfm:"TSFM Finance · Chronos y TimesFM",
  finbert:"FinBERT",fingpt:"FinGPT",finer:"FiNER · SEC-BERT"};
const tasks:Record<string,string>={qlib:"Modelos quant y evaluación temporal",kronos:"Trayectorias OHLCV",
  tsfm:"Predicciones de retornos",finbert:"Tono financiero",fingpt:"Tono financiero con comprobación de RAM",finer:"Representación de cifras y documentos"};
const statuses:Record<string,string>={QLIB_RESEARCH_EVALUATED:"Qlib entrenado y evaluado",
  FINANCIAL_SENTIMENT_COMPUTED:"Sentimiento calculado",KRONOS_FORECAST_COMPUTED:"Trayectorias generadas",
  TSFM_FORECAST_COMPUTED:"Chronos y TimesFM calculados",SEC_BERT_ENCODED_NO_XBRL_HEAD:"Encoder activo; clasificación XBRL pendiente",
  FINGPT_INFERENCE_COMPUTED:"FinGPT ejecutado",FINGPT_MEMORY_BUDGET:"RAM disponible insuficiente para FinGPT",
  NO_DATED_TEXT:"Falta texto corporativo fechado",MODEL_ASSETS_NOT_INSTALLED:"Faltan pesos o entorno",MODEL_INPUT_UNAVAILABLE:"Faltan datos fechados suficientes",
  MODEL_TIME_BUDGET:"Se alcanzó el tiempo máximo",MODEL_WORKER_BUSY:"Otro modelo está calculando",
  OHLCV_HISTORY_REQUIRED:"Falta histórico OHLCV",INSUFFICIENT_QLIB_HISTORY:"Falta histórico para Qlib",
  MODEL_EXECUTION_UNAVAILABLE:"Fallo de ejecución; ver detalle",MODEL_PROCESS_FAILED:"Proceso no disponible"};

export function FinancialModels(){
  const query=useQuery<State>("/portfolio/financial-models",60);
  const [selected,setSelected]=useState<string[]>(Object.keys(labels)),[symbols,setSymbols]=useState("");
  const [busy,setBusy]=useState(false),[error,setError]=useState("");
  async function run(){
    setBusy(true);setError("");
    try{
      const names=symbols.split(/[\s,;]+/).filter(Boolean).map(s=>s.toUpperCase());
      const job=await api<Job>("/portfolio/financial-models",{engines:selected,symbols:names.length?names:null});
      await follow(job.id,()=>{},AbortSignal.timeout(900000));query.reload();
    }catch(e){setError(String(e));}finally{setBusy(false);}
  }
  return <Panel title="Modelos financieros y Qlib">
    <p>Los seis proyectos tienen tareas distintas. Las salidas se archivan como investigación y se contrastan con resultados posteriores antes de proponer cambios de cartera.</p>
    {(query.error||error)&&<ErrorBox error={query.error||error}/>}
    <div className="toolbar"><label>Símbolos · máximo ocho<input value={symbols} onChange={e=>setSymbols(e.target.value)} placeholder="AAPL, MSFT"/></label>
      <button className="button" disabled={busy||!selected.length} onClick={run}>{busy?"Evaluando modelos…":"Evaluar selección"}</button></div>
    {query.data?<div className="table-scroll"><table><thead><tr><th>Evaluar</th><th>Proyecto y tarea</th><th>Instalación</th><th>Último resultado</th></tr></thead><tbody>
      {Object.entries(query.data.capabilities.engines).map(([key,engine])=>{
        const result=query.data?.latest_by_engine?.[key]??query.data?.report?.results[key];
        return <tr key={key}>
        <td><input aria-label={"Evaluar "+labels[key]} type="checkbox" checked={selected.includes(key)} onChange={()=>setSelected(old=>old.includes(key)?old.filter(v=>v!==key):[...old,key])}/></td>
        <td><a className="text-link" href={engine.repository} target="_blank" rel="noreferrer">{labels[key]}</a><small className="cell-sub">{tasks[key]}</small></td>
        <td>{engine.source_present?"Código completo":"Código pendiente"} · {engine.inference_assets_ready?"Recursos de inferencia presentes":"Recursos pendientes"}
          {engine.pending&&<small className="cell-sub">{engine.pending}</small>}</td>
        <td>{result ? statuses[result.status]??result.status : "Sin evaluar"}
          {result?.available_at && <small className="cell-sub">{date(result.available_at)}</small>}
          {result?.elapsed_seconds!=null&&<small className="cell-sub">{result.elapsed_seconds.toFixed(1)} s</small>}</td>
      </tr>;})}
    </tbody></table></div>:<Empty>Cargando los recursos instalados…</Empty>}
    <p className="muted">La revisión programada solicita los seis motores. Se carga un modelo cada vez. FinGPT comprueba la memoria disponible y FiNER indica cuándo solo está disponible el encoder SEC-BERT.</p>
    {query.data?.report&&<details><summary>Validación y alcance · {date(query.data.report.as_of)}</summary>
      <p>{query.data.report.observations} cierres comunes observados. La prueba Qlib utiliza segmentos cronológicos y purga las etiquetas antes de validación y test.</p>
      {Object.entries(query.data.report.results).map(([key,result])=><p key={key}><strong>{labels[key]}</strong>: {result.interpretation??statuses[result.status]??result.status}
        {result.error&&<small className="cell-sub">{result.error}</small>}</p>)}
      {query.data.report.limitations.map((text,i)=><p className="muted" key={i}>{text}</p>)}
      <p className="muted">Las licencias de pesos y datos pueden diferir de las del código. Los pesos FinBERT seleccionados declaran CC-BY-NC-SA-4.0.</p>
    </details>}
  </Panel>;
}
