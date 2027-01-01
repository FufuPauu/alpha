import {useState} from "react";
import {api,date,follow,integer,pc,type Job} from "./api";
import {Badge,Empty,ErrorBox,Panel,useQuery} from "./components";

type ResearchReport={status:string;as_of:string;archived_eligible_dossiers:number;outcome_captures:number;
  approved_models:number;total_trials_counted:number;universe_verified:boolean;
  results:{cohort:string;horizon_sessions:number;status:string;observations:number;train_observations:number;
    validation_observations:number;test_observations:number;outer_baseline_mse?:number;outer_model_mse?:number;
    multiple_testing_qvalue:number;rejection_reasons?:string[]}[];
  feedback:{status:string;observations:number;positive_incremental_outcomes:number;negative_incremental_outcomes:number;
    forecast_rmse?:number;interpretation:string};
  replay?:{status:string;total_return:number;execution_inputs_verified:boolean;events:unknown[];
    curve:{date:string;net_nav_cents:number}[];blocked:Record<string,number>;assumptions:string[]};
  capabilities:{hypotheses:string[];families:string[];horizons:number[]}};
type Calibration={status:string;threshold:number;horizon_sessions:number;observations:number;
  outer_test_observations?:number;brier?:number;brier_baseline?:number;rank_ic?:number;
  pbo?:{probability:number|null};deflated_sharpe?:{deflated_sharpe_probability:number|null};
  reliability?:{lower:number;upper:number;count:number;mean_probability:number;observed_frequency:number}[]};
type ResearchState={report:ResearchReport|null;cross_section?:Calibration|null;
  neural_refresh?:{status:string;checked_at:string;trained_at?:string;last_training_session?:string;observations:number;
    validation?:{training_last_label?:string;test_first_feature?:string;baseline_kind?:string;preferred_on_validation?:string;
      models?:{family:string;state?:string;test_pinball?:number;baseline_test_pinball?:number}[]}};
  trials:{id:string;hypothesis:string;state:string;status:string;observations:number;horizon_sessions:number}[]};
const states:Record<string,string>={INSUFFICIENT_PURGED_HISTORY:"Histórico independiente insuficiente",
  SHADOW_VALIDATED:"En evaluación paralela",APPROVED:"Aprobado",REGISTERED:"Registrado",EVALUATED:"Evaluado",
  DESCRIPTIVE_UNVERIFIED_INPUTS:"Reproducción descriptiva; datos sin certificar",NO_REPLAYABLE_SESSIONS:"Sin cierres de ejecución suficientes",
  COMPLETE_VERIFIED_INPUTS:"Reproducción con entradas verificadas"};
const neuralStates:Record<string,string>={RESEARCH_ONLY:"Validación paralela",
  WAITING_FOR_NEW_COMPLETED_SESSION:"A la espera del siguiente cierre",
  INSUFFICIENT_COMPLETED_HISTORY:"Histórico común insuficiente",PYTORCH_REQUIRED:"PyTorch no disponible",
  NONFINITE_NEURAL_FIT:"Ajuste neuronal inválido",NONFINITE_NEURAL_TEST:"Evaluación neuronal inválida"};
const hypotheses:Record<string,string>={VALUE:"Valoración",QUALITY:"Calidad",MOMENTUM:"Tendencia relativa",
  QUALITY_DIP:"Calidad en caídas",DEFENSIVE_CASH:"Caja y estabilidad",LINEAR:"Modelo lineal regularizado",INTERACTIONS:"Modelo con interacciones",
  RESIDUAL_MLP:"Red financiera con grafo MCMCneuro"};

export function QuantResearch(){
  const query=useQuery<ResearchState>("/portfolio/quant-research",60);
  const [job,setJob]=useState<Job>();
  const [pending,setPending]=useState(false),[error,setError]=useState("");
  const report=query.data?.report;
  const calibration=query.data?.cross_section;
  const neural=query.data?.neural_refresh;
  async function investigate(){
    setPending(true);setError("");
    try{
      const queued=await api<Job>("/portfolio/quant-research",{});setJob(queued);
      await follow(queued.id,setJob,AbortSignal.timeout(300000));query.reload();
    }catch(e){setError((e as Error).message);}finally{setPending(false);}
  }
  return <Panel title="Investigación autónoma de señales" meta={<button className="button secondary small" disabled={pending} onClick={investigate}>{pending?"Investigando…":"Evaluar señales y gestor"}</button>}>
    <div className="panel-body">
      {(query.error||error)&&<ErrorBox error={query.error||error}/>}
      {pending&&job&&<p role="status"><Badge state={job.state}/>{job.error||"Evaluación histórica en curso"}</p>}
      {neural&&<details open><summary>Entrenamiento periódico de redes temporales</summary>
        <p>{neuralStates[neural.status]??neural.status} · Última comprobación {date(neural.checked_at)}</p>
        {neural.last_training_session&&<p>{neural.observations} sesiones en el panel · Último cierre disponible para el experimento {neural.last_training_session}</p>}
        {neural.validation?.training_last_label&&<p>Último resultado del bloque de entrenamiento {neural.validation.training_last_label} · Inicio del test {neural.validation.test_first_feature}</p>}
        {neural.validation?.preferred_on_validation==="TRAINING_EMPIRICAL_QUANTILES_PER_ASSET"&&<p>La comparación en validación favoreció la referencia histórica por activo.</p>}
        {neural.validation?.models?.map(model=><p key={model.family}>{model.family} · {model.test_pinball==null
          ? neuralStates[model.state??""]??model.state
          : `Pérdida cuantílica en test ${model.test_pinball.toFixed(5)} · Referencia ${neural.validation?.baseline_kind==="TRAINING_EMPIRICAL_QUANTILES_PER_ASSET"?"histórica por activo ":""}${model.baseline_test_pinball?.toFixed(5)??"—"}`}</p>)}
      </details>}
      {calibration&&<details open><summary>Probabilidad calibrada y ranking sectorial</summary>
        <p>{calibration.status==="APPROVED"?"Aprobado para el gestor simulado":calibration.status==="SHADOW"?"Evaluación paralela":"Histórico sectorial insuficiente"}
          {` · superar ${pc(calibration.threshold)} en ${calibration.horizon_sessions} sesiones`}</p>
        <dl className="metrics"><div><dt>Observaciones fuera de muestra</dt><dd>{calibration.outer_test_observations??"—"}</dd></div>
          <div><dt>Brier / referencia</dt><dd>{calibration.brier?.toFixed(4)??"—"} / {calibration.brier_baseline?.toFixed(4)??"—"}</dd></div>
          <div><dt>IC sectorial</dt><dd>{calibration.rank_ic?.toFixed(3)??"—"}</dd></div>
          <div><dt>DSR</dt><dd>{pc(calibration.deflated_sharpe?.deflated_sharpe_probability)}</dd></div>
          <div><dt>PBO</dt><dd>{pc(calibration.pbo?.probability)}</dd></div></dl>
        {!!calibration.reliability?.length&&<div className="table-scroll"><table><thead><tr><th>Intervalo</th><th>Casos</th><th>Probabilidad media</th><th>Frecuencia observada</th></tr></thead><tbody>
          {calibration.reliability.map(bin=><tr key={bin.lower}><td>{pc(bin.lower)}–{pc(bin.upper)}</td><td>{bin.count}</td><td>{pc(bin.mean_probability)}</td><td>{pc(bin.observed_frequency)}</td></tr>)}
        </tbody></table></div>}
      </details>}
      <p className="muted">Contrasta hipótesis económicas y modelos a 21, 63 y 252 sesiones. Los experimentos se registran antes de evaluar sus resultados. Un modelo nuevo compite en simulación antes de poder intervenir en las órdenes.</p>
      <p className="muted">La familia neuronal combina tres redes entrenadas con resultados maduros y relaciones entre señales financieras estimadas con una adaptación de <a className="text-link" href="https://github.com/brandimarte/MCMCneuro" target="_blank" rel="noreferrer">MCMCneuro</a>. El grafo se aprende solo en entrenamiento. Es un modelo estadístico financiero; no reproduce una mente humana ni demuestra capacidad predictiva por estar instalado.</p>
      {!report?<Empty>La primera evaluación de investigación todavía no ha terminado.</Empty>:<>
        <dl className="metrics"><div><dt>Análisis elegibles conservados</dt><dd>{integer.format(report.archived_eligible_dossiers)}</dd></div>
          <div><dt>Experimentos registrados</dt><dd>{integer.format(report.total_trials_counted)}</dd></div>
          <div><dt>Modelos autorizados</dt><dd>{report.approved_models}</dd></div></dl>
        {!report.approved_models&&<p>El gestor conserva su política base mientras faltan pruebas suficientes para aprobar las predicciones nuevas.</p>}
        {!report.universe_verified&&<p className="muted">Falta un universo histórico que incluya valores deslistados. El catálogo actual no permite certificar ausencia de sesgo de supervivencia.</p>}
        <div className="table-scroll"><table><thead><tr><th>Horizonte</th><th>Resultados maduros</th><th>Entrenamiento / validación / test</th><th>Estado</th></tr></thead><tbody>
          {report.results.map(row=><tr key={row.cohort+row.horizon_sessions}><td>{row.horizon_sessions} sesiones</td><td>{row.observations}</td>
            <td>{row.train_observations} / {row.validation_observations} / {row.test_observations}</td>
            <td>{states[row.status]??row.status}</td></tr>)}
        </tbody></table></div>
        <details><summary>Hipótesis y control de selección</summary>
          <p>{report.capabilities.hypotheses.map(h=>hypotheses[h]??h).join(" · ")}</p>
          <p>{report.capabilities.families.map(h=>hypotheses[h]??h).join(" · ")}</p>
          <p className="muted">La familia del modelo se elige en validación; el test posterior queda separado. Se purgan etiquetas solapadas, se aplica embargo temporal y se cuenta la búsqueda de alternativas para ajustar las estadísticas de selección. Estos diagnósticos no son probabilidades de rentabilidad futura.</p>
          <div className="table-scroll"><table><thead><tr><th>Hipótesis</th><th>Horizonte</th><th>Observaciones</th><th>Resultado</th></tr></thead><tbody>
            {(query.data?.trials??[]).slice(0,30).map(t=><tr key={t.id}><td>{hypotheses[t.hypothesis]??t.hypothesis}</td><td>{t.horizon_sessions}</td><td>{t.observations}</td><td>{states[t.status]??states[t.state]??t.state}</td></tr>)}
          </tbody></table></div>
        </details>
        <details><summary>Aprendizaje sobre las decisiones del gestor</summary>
          <dl className="metrics"><div><dt>Decisiones maduras sin solapamiento</dt><dd>{report.feedback.observations}</dd></div>
            <div><dt>Efecto incremental favorable</dt><dd>{report.feedback.positive_incremental_outcomes}</dd></div>
            <div><dt>Efecto incremental desfavorable</dt><dd>{report.feedback.negative_incremental_outcomes}</dd></div></dl>
          <p className="muted">{report.feedback.interpretation}. Separa movimiento de mercado, selección, tamaño y comisiones conocidas. Una ganancia no demuestra un buen proceso, ni una pérdida aislada demuestra un error.</p>
        </details>
        {report.replay&&<details><summary>Simulación del gestor con libro separado</summary>
          <p>{states[report.replay.status]??report.replay.status} · {report.replay.curve.length} cierres · {report.replay.events.length} movimientos.</p>
          {report.replay.curve.length>1&&<p>Variación neta simulada: {pc(report.replay.total_return)}.</p>}
          {report.replay.assumptions.map((text,i)=><p className="muted" key={i}>{text}</p>)}
        </details>}
        <p className="muted">Evaluación: {date(report.as_of)} · <a className="text-link" href="/api/portfolio/quant-research/download">Descargar evidencia y experimentos</a></p>
      </>}
    </div>
  </Panel>;
}
