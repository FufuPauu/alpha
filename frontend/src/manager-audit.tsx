import { AlertTriangle, CheckCircle2 } from "lucide-react";
import { date, integer, num } from "./api";
import { Badge, Empty, ErrorBox, Loading, Panel, useQuery } from "./components";

type Cascade = {stage:string;status:string;detail:string};
type Audit = {
  as_of:string;cascade:Cascade[];
  math_benchmarks:{status:string;passed:number;total:number;coverage_percent:number;checks:{engine:string;status:string;actual?:number;expected?:number;error?:string}[]};
  calculation_engines:{status:string;ready:number;total:number;coverage_percent:number;engines:Record<string,{ready:boolean;pending?:string}>};
  mathematical_approval:{status:string;analyses_reviewed:number;failed_checks:Record<string,number>};
  manager:{enabled:boolean;open_positions:number;pending_orders:number;recent_decisions:{symbol:string;status:string;action:string;at:string}[];
    failed_jobs:{id:string;kind:string;state:string;attempts:number;error?:string;created_at:string}[]};
  learning:{tracks:{name:string;status:string;metrics:Record<string,number|null>}[];outcome_coverage:{side:string;recorded:number;at_21:number;at_63:number;at_252:number}[]};
  outcomes:{horizon:number;outcomes:number;matured:number}[];
  fresh_start:{can_start_empty_cycle:boolean;recommendation:string;open_positions:number;pending_orders:number;preserve_history:boolean};
};

const stageName:Record<string,string>={source:"Fuente y procedencia",mathematical_self_tests:"Pruebas matemáticas",external_model_assets:"Modelos externos",analysis_approval:"Aprobación de análisis",manager:"Gestor",learning:"Aprendizaje"};
export function ManagerAuditCascade(){
  const query=useQuery<Audit>("/portfolio/manager/audit",30);
  const data=query.data;
  return <Panel title="Cascada de auditoría y aprendizaje" meta={data&&<span className="quiet">Actualizado {date(data.as_of)}</span>}>
    {query.error&&<ErrorBox error={query.error}/>}{!data?<Loading/>:<div className="panel-body">
      <div className="table-scroll"><table><thead><tr><th>Etapa</th><th>Estado</th><th>Hallazgo</th></tr></thead><tbody>
        {data.cascade.map(row=><tr key={row.stage}><td>{stageName[row.stage]??row.stage}</td><td><Badge state={row.status}/></td><td>{row.detail}</td></tr>)}
      </tbody></table></div>
      <div className="dashboard-grid">
        <section><h3>Verificación de cálculos</h3><p>{data.math_benchmarks.passed}/{data.math_benchmarks.total} referencias reproducibles superadas ({num(data.math_benchmarks.coverage_percent)}%).</p>
          <div className="table-scroll"><table><thead><tr><th>Motor</th><th>Estado</th><th>Valores</th></tr></thead><tbody>
            {data.math_benchmarks.checks.map((row,index)=><tr key={`${row.engine}-${index}`}><td>{row.engine}</td><td><Badge state={row.status}/></td>
              <td>{row.actual!=null&&row.expected!=null?`${num(row.actual)} / ${num(row.expected)}`:row.error??"Referencia de identidad y simulación"}</td></tr>)}
          </tbody></table></div></section>
        <section><h3>Disponibilidad de modelos</h3><p>{data.calculation_engines.ready}/{data.calculation_engines.total} motores externos listos ({num(data.calculation_engines.coverage_percent)}%).</p>
          <div className="table-scroll"><table><thead><tr><th>Motor</th><th>Estado</th><th>Pendiente</th></tr></thead><tbody>
            {Object.entries(data.calculation_engines.engines).map(([name,engine])=><tr key={name}><td>{name}</td><td><Badge state={engine.ready?"READY":"INCOMPLETE"}/></td><td>{engine.pending??""}</td></tr>)}
          </tbody></table></div></section>
      </div>
      <h3>Aprendizaje con resultados maduros</h3>
      {!data.learning.tracks.length?<Empty>Aún no hay cohortes de aprendizaje.</Empty>:<div className="table-scroll"><table><thead><tr><th>Cohorte</th><th>Estado</th><th>Observaciones</th><th>Emisores</th><th>Meses</th><th>Error relativo</th></tr></thead><tbody>
        {data.learning.tracks.map(track=><tr key={track.name}><td>{track.name}</td><td><Badge state={track.status}/></td><td>{track.metrics.observations??"—"}</td><td>{track.metrics.issuers??"—"}</td><td>{track.metrics.entry_months??"—"}</td><td>{track.metrics.relative_mse_gain==null?"—":num(track.metrics.relative_mse_gain*100)+"%"}</td></tr>)}
      </tbody></table></div>}
      <h3>Fallos e incongruencias detectados</h3>
      {!Object.keys(data.mathematical_approval.failed_checks).length&&!data.manager.failed_jobs.length?<p>No hay fallos recientes en la muestra revisada.</p>:<div className="dashboard-grid">
        <div><h4>Controles de análisis</h4>{!Object.keys(data.mathematical_approval.failed_checks).length?<p>Sin controles fallidos.</p>:<ul className="reason-list">
          {Object.entries(data.mathematical_approval.failed_checks).sort((a,b)=>b[1]-a[1]).map(([code,count])=><li key={code}><span>{code.replaceAll("_"," ").toLowerCase()}</span><strong>{integer.format(count)}</strong></li>)}
        </ul>}</div>
        <div><h4>Trabajos con error o reintento</h4>{!data.manager.failed_jobs.length?<p>Sin trabajos fallidos.</p>:<ul className="reason-list">
          {data.manager.failed_jobs.slice(0,12).map(job=><li key={job.id}><span>{job.kind} · {job.state} · {job.attempts} intentos</span><small>{job.error??date(job.created_at)}</small></li>)}
        </ul>}</div>
      </div>}
      {!!data.outcomes.length&&<p className="quiet">Resultados maduros por horizonte: {data.outcomes.map(item=>`${item.horizon} sesiones: ${item.matured}/${item.outcomes}`).join(" · ")}. Los errores se registran; la calibración solo cambia tras validación fuera de muestra.</p>}
      <h3>Reinicio seguro</h3>
      <p className={data.fresh_start.can_start_empty_cycle?"positive":"quiet"}>{data.fresh_start.recommendation.replaceAll("_"," ")}. {data.fresh_start.open_positions} posiciones abiertas; {data.fresh_start.pending_orders} órdenes pendientes. El historial se conserva.</p>
      {!data.fresh_start.can_start_empty_cycle&&<p className="inline-status"><AlertTriangle size={15}/> No se liquida ni se borra una cartera automáticamente. Primero hay que corregir la fuente y resolver las posiciones actuales.</p>}
      {data.fresh_start.can_start_empty_cycle&&<p><CheckCircle2 size={15}/> La cartera está lista para iniciar un ciclo vacío con las mismas trazas históricas preservadas.</p>}
    </div>}
  </Panel>;
}
