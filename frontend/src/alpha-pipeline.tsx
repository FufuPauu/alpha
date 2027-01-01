import {useState} from "react";
import {api,date,follow,num,pc,type Job} from "./api";
import {Badge,Empty,ErrorBox,Panel,useQuery} from "./components";

type Report={status:string;as_of:string;observations:number;symbols:string[];formula_budget:number;operational:boolean;
  split?:{train:number;validation:number;test:number};
  layers:{features?:{status:string;terminals:string[];hawkes_status:string};
    discovery?:{status:string;evaluated:number;methods:Record<string,number>;survivors:number;
      graph_candidate:{status:string;test_mse?:number;zero_active_return_mse?:number;positive_edges?:number;negative_edges?:number};
      meta_alpha?:{status:string;method?:string;test_mse?:number;zero_active_return_test_mse?:number}};
    allocation?:{status:string;meta_alpha?:Record<string,number>;weights?:Record<string,number>};
    execution?:{status:string;broker:string;cost_feedback:{status:string;observations:number;roundtrip_fraction:number};reinforcement_status:string}};
  qualitative_context?:Record<string,{status:string;hard_issues:string[];pending:string[];source_disclosures:number}>};
const state:Record<string,string>={RESEARCH_ONLY:"Investigación sin autorización operativa",INSUFFICIENT_CAUSAL_PANEL:"Faltan activos e histórico comunes",
  INSUFFICIENT_PURGED_PIPELINE_SPLIT:"Falta histórico tras separar y purgar periodos",NO_META_ALPHA_TO_ALLOCATE:"Sin señales supervivientes para asignar capital",
  NO_SURVIVING_SIGNALS:"No hay señales que superen los filtros",PLANNED:"Objetivo experimental calculado",FITTED_RESEARCH_META:"Ensamblaje experimental ajustado",
  META_ALPHA_REJECTED_OUTER_TEST:"Meta-alpha rechazado en el test exterior",NO_POSITIVE_META_EDGE:"Sin ventaja suficiente después de fricciones",
  PARALLEL_NON_FORMULA_RESEARCH_CANDIDATE:"GNN evaluada por separado",GRAPH_NOT_REQUESTED:"GNN desactivada",
  PYTORCH_REQUIRED:"PyTorch no disponible",NONFINITE_GRAPH_FIT:"Ajuste de la GNN inválido",NONFINITE_GRAPH_TEST:"Test de la GNN inválido"};

export function AlphaPipeline(){
  const query=useQuery<{report:Report|null}>("/portfolio/alpha-pipeline",60);
  const [budget,setBudget]=useState(128),[graph,setGraph]=useState(true),[pending,setPending]=useState(false);
  const [job,setJob]=useState<Job>(),[error,setError]=useState("");
  const report=query.data?.report;
  const graphResult=report?.layers.discovery?.graph_candidate;
  async function run(){
    setPending(true);setError("");
    try{const queued=await api<Job>("/portfolio/alpha-pipeline",{budget,graph});setJob(queued);
      await follow(queued.id,setJob,AbortSignal.timeout(600000));query.reload();}
    catch(e){setError((e as Error).message);}finally{setPending(false);}
  }
  return <Panel title="Flujo de descubrimiento de alpha" meta={<button className="button secondary small" disabled={pending} onClick={run}>{pending?"Evaluando flujo…":"Ejecutar las cuatro capas"}</button>}>
    <div className="panel-body">
      <p>Características causales → fórmulas y validación → régimen y capital → control de ejecución.</p>
      <div className="toolbar"><label>Presupuesto de fórmulas<select value={budget} disabled={pending} onChange={e=>setBudget(Number(e.target.value))}>{[32,64,128,256].map(n=><option key={n} value={n}>{n}</option>)}</select></label>
        <label className="check-label"><input type="checkbox" checked={graph} disabled={pending} onChange={e=>setGraph(e.target.checked)}/> Contrastar también un modelo de relaciones GNN</label></div>
      {(error||query.error)&&<ErrorBox error={error||query.error}/>}
      {pending&&job&&<p role="status"><Badge state={job.state}/>{job.error||"Búsqueda registrada y evaluación temporal en curso"}</p>}
      {!report?<Empty>El flujo todavía no ha terminado su primera ejecución.</Empty>:<>
        <p><strong>{state[report.status]??report.status}</strong> · {report.observations} cierres · {report.symbols.length} activos · {date(report.as_of)}</p>
        <dl className="metrics">
          <div><dt>1 · Variables terminales causales</dt><dd>{report.layers.features?.terminals.length??0}</dd></div>
          <div><dt>2 · Fórmulas contrastadas / supervivientes</dt><dd>{report.layers.discovery?.evaluated??0} / {report.layers.discovery?.survivors??0}</dd></div>
          <div><dt>3 · Asignación experimental</dt><dd>{state[report.layers.allocation?.status??""]??"Pendiente"}</dd></div>
          <div><dt>4 · Ejecución</dt><dd>Sin órdenes desde investigación</dd></div>
        </dl>
        <details><summary>Ingeniería de características y búsqueda</summary>
          <p>{report.layers.features?.terminals.join(" · ")}</p>
          <p className="muted">SVD se ajusta antes de aplicar cada observación; las ventanas temporales no miran al futuro. Los residuos no garantizan ausencia de riesgo de mercado. Hawkes permanece pendiente mientras no exista flujo de eventos fechado.</p>
          <p>Programación genética: {report.layers.discovery?.methods.GENETIC_PROGRAMMING??0} · MCTS: {report.layers.discovery?.methods.MCTS??0}.</p>
          {graphResult&&<p>{state[graphResult.status]??graphResult.status}
            {graphResult.test_mse!=null&&<> · Error cuadrático en test {graphResult.test_mse.toFixed(5)} frente a {graphResult.zero_active_return_mse?.toFixed(5)} para retorno activo cero</>}
            {graphResult.positive_edges!=null&&<> · {graphResult.positive_edges} conexiones positivas y {graphResult.negative_edges} negativas</>}.</p>}
        </details>
        <details><summary>Validación y meta-alpha</summary>
          <p className="muted">Las transformaciones se reajustan en cada partición de CPCV sobre fórmulas elegidas en desarrollo. La correlación máxima se comprueba en validación y el test cronológico queda separado. Se cuentan también las fórmulas rechazadas.</p>
          {report.layers.discovery?.meta_alpha&&<p>{state[report.layers.discovery.meta_alpha.status]??report.layers.discovery.meta_alpha.status}
            {report.layers.discovery.meta_alpha.test_mse!=null&&<> · error posterior {num(report.layers.discovery.meta_alpha.test_mse)} frente a referencia {num(report.layers.discovery.meta_alpha.zero_active_return_test_mse)}</>}.</p>}
          {report.layers.allocation?.meta_alpha&&<div className="table-scroll"><table><thead><tr><th>Activo</th><th>Retorno relativo estimado · 21 intervalos</th><th>Peso experimental</th></tr></thead><tbody>
            {Object.entries(report.layers.allocation.meta_alpha).map(([symbol,mu])=><tr key={symbol}><td>{symbol}</td><td>{pc(mu)}</td><td>{pc(report.layers.allocation?.weights?.[symbol])}</td></tr>)}
          </tbody></table></div>}
        </details>
        <details><summary>Contexto cualitativo y fricciones observadas</summary>
          <p className="muted">Las cuentas, integridad de fuentes y divulgaciones se muestran como evidencia. Las preguntas abiertas sobre competencia, catalizadores y liquidez no se convierten en certezas.</p>
          <p>{Object.values(report.qualitative_context??{}).filter(c=>c.hard_issues.length>0).length} activos con incidencias documentadas pendientes.</p>
          {report.layers.execution&&<p>{report.layers.execution.cost_feedback.observations} ejecuciones documentadas disponibles al cerrar el entrenamiento · referencia de coste de ida y vuelta {pc(report.layers.execution.cost_feedback.roundtrip_fraction)}.
            <small className="cell-sub">Los fills del simulador no certifican impacto de mercado real. PPO necesita rollouts de la propia política de ejecución; no se entrena con precios diarios presentados como órdenes.</small></p>}
        </details>
        <a className="text-link" href="/api/portfolio/alpha-pipeline/download">Descargar fórmulas, fechas, validaciones y límites</a>
      </>}
    </div>
  </Panel>;
}
