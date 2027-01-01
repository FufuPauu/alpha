import { useState } from "react";
import { ArrowUpRight, Pause, Play, RefreshCw } from "lucide-react";
import { api, valuationGap, date, eur, follow, pc, type Job } from "./api";
import { Empty, ErrorBox, Loading, PageHead, Panel, useQuery } from "./components";
import { LineChart } from "./research";

const actions:Record<string,string>={BUY:"Comprar",OVERWEIGHT:"Ampliar",TRIM:"Reducir",EXIT:"Vender",WAIT:"Esperar",HOLD:"Mantener",ENTRY:"Entrada",ADD:"Ampliación",CANCEL:"Cancelada"};
type Learner = {error?:string;tasks?:{volatility:number;drawdown:number};task_rmse?:{volatility?:number;drawdown?:number};examples:number;blocks:number;remaining:number;estimate:number;weight:number;through:string;origin:string;
  rmse:{network?:number;committee?:number;zero?:number}};
const styleNames:Record<string,string>={VALUE:"Value",GROWTH:"Growth",LARGE_CAP:"Large Cap"};
type Decision = {significance?:{compounded?:number;relative?:{adjusted:number|null;blocks:number};adjusted:number|null;wins:number;blocks:number;family:number};styles?:string[];discount?:number;sales_cagr?:number;forward_sales?:number;roic?:number;cap_eur?:number;positive_fcf?:boolean;slow_net?:number;
  risk_eur?:number;risk_local?:number;risk_sessions?:number;entry_ceiling?:number;annual_hurdle?:number;price_target?:number;forecast?:number;fundamental?:number;uncertainty?:number;action:string;subjective_upside?:number;online?:Learner;model_net?:number;target_cents?:number;symbol:string;name:string;analysis_id:string;isin:string;upside:number;combined_net_ev:number;
  synthesis:{conservative_ev:number};net_loss_frequency:number;worst_decile_mean_net_return:number;
  joint_upside?:number;macro_status?:string;simulation_blocker?:string};
type Book = {deployment?:{deadline:string;target:number;invested:number;reserved:number;gap:number;behind:number};cash:number;nav:number;initial:number;unpriced?:string[];
  optimizer?:{currency?:string;incomplete:string[];risk:number;status:string;expected?:number;turnover?:number};
  pending:Record<string,{symbol:string;listing:number;budget:number;action:string;signal:string;sell_fraction?:number;id:string}>;
  positions:Record<string,{symbol:string;cost:number;value:number;entry:string;day:string;sessions:number;mark_id:string}>;
  history:{day:string;nav:number}[];events:{action:string;fee?:number;realized?:number;reason?:string;symbol:string;day:string;cents:number;id:string}[]};
export type Dashboard = {worker:boolean;active:boolean;writable:boolean;heartbeat?:string;next_scan:string;book:Book;
  scan?:{updated_at:string;leads:{symbol:string;sources:string[]}[];queued:string[];errors:Record<string,string>};
  next_watch?:string;watches?:Record<string,{state:string;status?:string;close?:string;created_at:string}>;
  workload?:{running:number;waiting:number;done:number};
  recovery?:{pending:number;complete:number;partial:number;failed:number};
  learning?:{models:number;examples:number;blocks:number;through?:string;contributing:number};
  monitoring?:{symbol:string;state:string;status?:string;close?:string;examples?:number}[];
  review?:{at:string};decisions:Decision[];jobs:(Omit<Job,"result">&{reason?:string;result?:string;engines?:string[];net_ev?:number})[]};

function Allocation({book}:{book:Book}) {
  const ratio=book.nav?book.cash/book.nav:0;
  const reserved=Object.values(book.pending).reduce((a,p)=>a+p.budget,0);
  return <div className="hub-allocation">
    <svg viewBox="0 0 120 120" role="img" aria-label={pc(ratio)+" en efectivo"}>
      <circle cx="60" cy="60" r="52" fill="none" stroke="#82b2ff" strokeWidth="10"/>
      <circle cx="60" cy="60" r="52" fill="none" pathLength="100" stroke="#5ce4c1" strokeWidth="10"
        strokeDasharray={100*ratio+" 100"} transform="rotate(-90 60 60)"/>
      <text x="60" y="59" fontSize="18" fontWeight="650" fill="currentColor" textAnchor="middle">{pc(ratio)}</text>
      <text x="60" y="74" fontSize="9" fill="#a4b0c2" textAnchor="middle">Efectivo</text>
    </svg>
    <dl className="list-metrics">
      <div><dt className="positive">Efectivo</dt><dd>{eur(book.cash)}</dd></div>
      <div><dt>Acciones</dt><dd>{eur(book.nav-book.cash)}</dd></div>
      <div><dt>Reservado en caja</dt><dd>{eur(reserved)}</dd></div>
      <div><dt>Disponible</dt><dd>{eur(book.cash-reserved)}</dd></div>
    </dl>
  </div>;
}
function BookView({data}:{data:Dashboard}) {
  const {book}=data;
  const held=Object.values(book.positions),pending=Object.values(book.pending);
  return <>
    {!!book.unpriced?.length&&<ErrorBox error={"Último valor conocido. Faltan cierres recientes de "+book.unpriced.join(", ")}/>}
    <div className="hub-summary">
      <div><small>PATRIMONIO SIMULADO</small><strong>{eur(book.nav)}</strong>
        <span className={book.nav>=book.initial?"positive":"negative"}>{book.initial?pc(book.nav/book.initial-1):"—"} <span className="quiet">desde el inicio · {eur(book.initial)}</span></span>
      </div>
      <Allocation book={book}/>
    </div>
    {book.history.length>1&&<Panel title="Patrimonio diario en EUR"><div className="panel-body"><LineChart
      values={book.history.map(r=>r.nav)} axisFormat={eur} labels={book.history.map(r=>r.day)} caption="Valor diario de cartera"/></div></Panel>}
    <Panel title={"Posiciones · "+held.length} meta={<a className="text-link" href="#screener">Buscar acciones ↗</a>}>
      {held.length?<div className="table-scroll"><table><thead><tr><th>Acción</th><th>Entrada</th><th>Último cierre</th><th>Sesiones</th><th>Valor</th><th>Peso</th><th>Resultado</th></tr></thead>
        <tbody>{held.map(p=><tr key={p.mark_id}><td><a className="text-link" href={"#investigacion/"+p.mark_id}>{p.symbol}</a></td><td>{date(p.entry)}</td>
          <td>{date(p.day)}</td><td>{p.sessions}</td><td>{eur(p.value)}</td><td>{book.nav?pc(p.value/book.nav):'—'}</td>
          <td className={p.value>=p.cost?"positive":"negative"}>{p.cost?pc(p.value/p.cost-1):eur(p.value)}</td></tr>)}</tbody></table></div>:
        <p className="panel-body muted">{pending.length?"Hay efectivo reservado. La cartera mostrará la posición cuando se confirme la compra simulada.":"Sin posiciones ni reservas. El gestor conserva el efectivo."}</p>}
      {pending.map(o=>{
        const w=data.watches?.[o.listing];
        const reason=!data.active?"Gestión pausada":!data.worker?"Planificador sin señal":
          !w?"Pendiente de comprobación":w.state==="FAILED"?"Falló la consulta de precios":w.state==="RETRY"?"Reintentando la consulta":
          w.status==="NO_FX"?"Falta el cambio a euros":w.status==="PAUSED"?"Seguimiento en pausa":
          !w.close?"Consultando precios":w.close<=o.signal?"Falta un cierre posterior a la señal":"Pendiente de conciliación";
        return <div key={o.id} className="panel-body">
          <strong><a className="text-link" href={"#investigacion/"+o.id}>{o.symbol}</a> · {actions[o.action]} {o.sell_fraction?pc(o.sell_fraction)+" de la posición":eur(o.budget)}</strong>
          <p>{reason}. Señal del {date(o.signal)} · Último cierre consultado {date(w?.close)}</p>
        </div>;
      })}
      {(pending.length>0||held.length>0)&&data.active&&data.worker&&data.next_watch&&<p className="panel-body quiet">Próxima comprobación de cartera · {date(data.next_watch)}. Cada hora se revisan precios y divisas. Solo se usan sesiones anteriores al día UTC actual.</p>}
    </Panel>
    {!!book.events.length&&<Panel title="Movimientos simulados"><div className="panel-body"><dl className="list-metrics">
      {book.events.slice().reverse().map(e=><div key={e.id+e.action}><dt>{date(e.day)} · {actions[e.action]} · <a className="text-link" href={"#investigacion/"+e.id}>{e.symbol}</a></dt><dd>{e.reason||eur(e.cents)}{e.fee!=null&&<small className="cell-sub">Coste {eur(e.fee)}{e.realized!=null&&" · Realizado "+eur(e.realized)}</small>}</dd></div>)}
    </dl></div></Panel>}
  </>;
}

function ReviewSummary({decisions,jobs}:Pick<Dashboard,"decisions"|"jobs">) {
  const rates=decisions.filter(d=>d.model_net!=null && d.annual_hurdle!=null);
  const passing=rates.filter(d=>d.model_net!>=d.annual_hurdle!);
  const nearest=rates.filter(d=>d.model_net!<d.annual_hurdle!)
    .sort((a,b)=>(a.annual_hurdle!-a.model_net!)-(b.annual_hurdle!-b.model_net!))[0];
  const count=(status:string)=>jobs.filter(j=>j.result===status).length;
  const failed=jobs.filter(j=>j.state==="FAILED").length;
  const complete=count("COMPLETE"), partial=count("PRICE_ONLY"), short=count("INSUFFICIENT_HISTORY");
  const positiveBase=decisions.filter(d=>d.upside>0).length;
  const positiveShort=decisions.filter(d=>d.combined_net_ev>0).length;
  const positiveStress=decisions.filter(d=>d.synthesis?.conservative_ev>0).length;
  return <Panel title="Resultado de la revisión" meta={<a className="text-link" href="#motores">Ver incidencias ↗</a>}>
    <div className="panel-body">
      <dl className="metrics">
        <div><dt>Acciones revisadas</dt><dd>{decisions.length}</dd></div>
        <div><dt>Retorno anual calculado</dt><dd>{rates.length}</dd></div>
        <div><dt>Alcanzan el mínimo anual</dt><dd>{passing.length}</dd></div>
        <div><dt>Señales de compra o ampliación</dt><dd>{decisions.filter(d=>["BUY","OVERWEIGHT"].includes(d.action)).length}</dd></div>
      </dl>
      {decisions.some(d=>d.significance)&&<p className="quiet">
        Superan el contraste {decisions.filter(d=>d.significance?.adjusted!=null&&d.significance.adjusted<=.05).length} de {decisions.filter(d=>d.significance?.adjusted!=null).length} evaluables.
        El ajuste Holm cubre esta revisión. Para comprar también se exige rentabilidad neta compuesta positiva.
        El contraste relativo compara cada valor neto con la media bruta de al menos tres instrumentos distintos en las mismas sesiones.
        Es descriptivo, depende de la muestra disponible y no mide alfa ajustado por riesgo.
      </p>}
      {!!decisions.length && <details>
        <summary>¿Por qué difieren el valor fundamental y el retorno a 63 sesiones?</summary>
        <p>En {positiveBase} de {decisions.length} casos el valor del modelo supera la cotización. El gestor usa una valoración conjunta y exige que el retorno anual a tres años cubra costes y supere el mínimo.</p>
        <p>Los modelos de precios estiman un retorno neto positivo a 63 sesiones en {positiveShort} casos. Bajo estrés quedan {positiveStress}. Ese escenario penaliza la dispersión y las pérdidas históricas. Es una prueba de riesgo independiente del filtro de compra.</p>
      </details>}
      {!!decisions.length && rates.length<decisions.length && <p>{decisions.length-rates.length} sin retorno anual. Consulta el motivo en la columna «Decisión».</p>}
      {!passing.length && nearest && <p>La más cercana al mínimo fue <a className="text-link" href={"#investigacion/"+nearest.analysis_id}>{nearest.symbol}</a>.
        {" "}El retorno neto anual estimado fue del {pc(nearest.model_net)} frente al {pc(nearest.annual_hurdle)} exigido.
        {" "}Faltaron {((nearest.annual_hurdle!-nearest.model_net!)*10000).toLocaleString("es-ES",{maximumFractionDigits:3})} puntos básicos.</p>}
      {!!jobs.length && <p className="quiet">Solicitudes recientes ({jobs.length}) · Completas {complete} · Solo precios {partial} · Historial insuficiente {short} · Fallidas {failed} · En curso u otros estados {jobs.length-complete-partial-short-failed}</p>}
    </div>
  </Panel>;
}

export default function PortfolioPage() {
  const result=useQuery<Dashboard>("/portfolio/autonomy",15);
  const [style,setStyle]=useState("");
  const [error,setError]=useState("");
  const [pending,setPending]=useState(false);
  const data=result.data;
  if(!data) return result.error?<ErrorBox error={result.error}/>:<Loading/>;
  const {active,book,decisions}=data;
  const visible=decisions.filter(d=>!style||d.styles?.includes(style)).sort((a,b)=>(b.model_net??-Infinity)-(a.model_net??-Infinity));
  const worker=data.worker&&!result.error;
  async function change(review=false) {
    setPending(true);setError("");
    try {
      if(review) {
        const job=await api<Job>("/portfolio/manager/review",{});
        await follow(job.id,()=>{},new AbortController().signal);
      } else await api("/portfolio/autonomy",{enabled:!active});
      result.reload();
    } catch(e) {setError((e as Error).message);} finally {setPending(false);}
  }
  return <>
    <PageHead title="Gestor de cartera" subtitle="Value · Growth · Large Cap · Horizonte de 3 a 5 años · Simulación en EUR sin órdenes al bróker."
      action={<div className="hub-buttons">
        <button className="button secondary" onClick={()=>change(true)} disabled={!worker||pending}><RefreshCw size={15}/> Revisar</button>
        {data.writable&&<button className="button primary" disabled={pending||!!result.error} onClick={()=>change()}>
          {active?<Pause size={15}/>:<Play size={15}/>}{active?"Pausar":"Reanudar"}</button>}
      </div>}/>
    {(error||result.error)&&<ErrorBox error={error||result.error}/>}
    <div className="hub-cadence"><span className={"status-dot "+(active&&worker&&data.writable?"ready":"")}/>
      <strong>{result.error?"Datos sin actualizar":!active?"Gestión pausada":!worker?"Planificador sin señal":data.writable?"Gestión automática":"Solo lectura"}</strong>
      <span>Última señal del planificador · {date(data.heartbeat)}</span>
      <span>Última revisión · {date(data.review?.at)}</span>
      {active&&worker&&<span>Próximo rastreo · {date(data.next_scan)}</span>}
      {data.workload&&<span>Análisis · {data.workload.running} en curso · {data.workload.waiting} en cola · {data.workload.done} completados de los iniciados en 24 h</span>}
      {data.recovery&&<span>Reintentos automáticos en 24 h · {data.recovery.pending} pendientes · {data.recovery.complete} completos · {data.recovery.partial} solo precios · {data.recovery.failed} fallidos</span>}
      <a className="text-link" href="#motores">Ver actividad <ArrowUpRight size={13}/></a>
    </div>
    <ReviewSummary decisions={decisions} jobs={data.jobs}/>
    <BookView data={{...data,worker}}/>
    {book.deployment&&<div className="hub-cadence">
      <strong>Objetivo del 95 % para el {book.deployment.deadline}</strong>
      <span>Invertido {eur(book.deployment.invested)} de {eur(book.deployment.target)}</span>
      <span>Reservado {eur(book.deployment.reserved)} · Falta invertir {eur(book.deployment.gap)}</span>
      {book.deployment.behind>0&&<span>Por debajo del ritmo previsto en {eur(book.deployment.behind)} incluidas reservas</span>}
    </div>}
    {book.optimizer&&<div className="hub-cadence">
      {book.optimizer.incomplete.length>0?<span>Riesgo incompleto. Faltan valoraciones actualizadas para {book.optimizer.incomplete.join(", ")}.</span>:
        book.optimizer.status==="HOLD_SOLVER"?<span>Sin convergencia del optimizador. Se mantienen los pesos previos.</span>:
        <><strong>Riesgo anual de la cartera objetivo</strong><span>Volatilidad {book.optimizer.currency==="EUR"?"en EUR":"local"} {pc(book.optimizer.risk)}</span>
        <span>Rotación propuesta {pc(book.optimizer.turnover)}</span></>}
    </div>}
    <Panel title="Decisiones de la última revisión" meta={<span className="quiet">Ordenadas por retorno anual estimado</span>}>
      <div className="panel-body">
        <div className="hub-buttons">{["",...Object.keys(styleNames)].map(k=><button type="button" key={k} aria-pressed={style===k} className={"button small "+(style===k?"primary":"secondary")} onClick={()=>setStyle(k)}>
          {styleNames[k]||"Todas"} · {decisions.filter(d=>!k||d.styles?.includes(k)).length}</button>)}</div>
        <p className="quiet">Las compras exigen p de Holm ≤ 0,05 en la revisión y un máximo del 10 % por ISIN al asignar. El contraste mide la frecuencia de bloques positivos de 21 sesiones en EUR tras costes. Una empresa puede cumplir varios perfiles. Cada posición cuenta una sola vez. El escenario a cinco años supone que se tarda más en alcanzar el mismo objetivo.</p>
        {data.scan&&<details><summary>Rastreo del {date(data.scan.updated_at)} · {data.scan.leads.length} candidatas · {data.scan.queued.length} nuevas solicitudes</summary>
          <p>La búsqueda inicial usa flujo de caja libre sobre capitalización desde el 5 %, crecimiento de ingresos desde el 10 % o capitalización desde 10.000 millones de euros. Después se revisan las cuentas y la valoración.</p>
          {data.scan.leads.map(l=><div key={l.symbol+l.sources.join()}>{l.symbol} · {l.sources.map(k=>styleNames[k]).join(" · ")}</div>)}
          {Object.entries(data.scan.errors).map(([k,v])=><ErrorBox key={k} error={styleNames[k]+" · "+v}/>)}
        </details>}
      </div>
      {!visible.length?<Empty>{style?"Ninguna empresa de la última revisión cumple este perfil.":"Sin análisis aprobados en las 24 horas previas a la revisión. Consulta la cobertura en Motores y datos."}</Empty>:
        <div className="table-scroll"><table className="hub-table"><thead><tr><th>Acción</th><th>Perfil</th><th>Decisión</th><th>p ajustado</th><th>Objetivo</th><th>Retorno anual a 3 años</th><th>A 5 años</th><th>Conjunta</th><th>Objetiva</th><th>Subjetiva</th><th>EV comité · 63 sesiones</th><th>Estrés</th><th>Peor decil</th></tr></thead>
          <tbody>{visible.map(d=><tr key={d.analysis_id}><td><a className="instrument" href={"#investigacion/"+d.analysis_id}><strong>{d.symbol}</strong><small>{d.name}</small></a></td>
            <td><details><summary>{d.styles?.map(k=>styleNames[k]).join(" · ")||"Sin perfil"}</summary><small className="cell-sub">Descuento prudente {pc(d.discount)} · Ventas anualizadas a 3 años {pc(d.sales_cagr)} · Previsión de ventas a un año {pc(d.forward_sales)} · ROIC {pc(d.roic)} · Capitalización {d.cap_eur==null?"—":(d.cap_eur/1e6).toLocaleString("es-ES",{maximumFractionDigits:0})+" M€"} · Flujo libre positivo {d.positive_fcf?"sí":"sin confirmar"}</small></details></td>
            <td><strong>{actions[d.action]}</strong><small className="cell-sub">{d.simulation_blocker||"Señal simulada"}</small></td>
            <td>{d.significance?.adjusted==null?"—":<>{d.significance.adjusted.toLocaleString("es-ES",{maximumSignificantDigits:4})}
              <small className="cell-sub">{d.significance.wins}/{d.significance.blocks} positivos · {d.significance.family} ISIN</small>
              <small className="cell-sub">Neto compuesto {pc(d.significance.compounded)}</small>
              <small className="cell-sub">p relativo {d.significance.relative?.adjusted?.toLocaleString("es-ES",{maximumSignificantDigits:4})??"—"} · {d.significance.relative?.blocks??0} bloques</small></>}</td>
            <td>{eur(d.target_cents)}</td><td>{d.model_net==null?"—":<details><summary>{pc(d.model_net)}</summary>
              <small className="cell-sub">Valor objetivo por acción {d.price_target?.toLocaleString("es-ES")} en moneda local · Precio máximo de entrada {d.entry_ceiling?.toLocaleString('es-ES',{maximumFractionDigits:2})??'—'} · Mínimo anual {pc(d.annual_hurdle)} · Volatilidad anual en EUR {pc(d.risk_eur)} y local {pc(d.risk_local)} ({d.risk_sessions??0} sesiones)</small>
            </details>}</td><td>{pc(d.slow_net)}</td>
            <td>{valuationGap(d.joint_upside)}<small className="cell-sub">{d.macro_status==="COMPLETE"?"Macro completa":d.macro_status==="PARTIAL"?"Macro parcial":"Sin macro"}</small></td>
            <td>{valuationGap(d.upside)}</td><td>{valuationGap(d.subjective_upside)}</td><td>{pc(d.combined_net_ev)}</td><td>{pc(d.synthesis.conservative_ev)}</td>
            <td>{pc(d.worst_decile_mean_net_return)}</td></tr>)}</tbody></table></div>}
      <details className="panel-body quiet"><summary>Cómo decide el gestor</summary>
        <p>Todos los perfiles requieren flujo de caja libre positivo. Value exige un descuento del 20 % sobre la menor valoración objetiva con y sin consenso. Growth exige ventas anualizadas al 10 % o más durante tres años, ROIC superior al descuento y crecimiento previsto positivo cuando hay consenso. Large Cap exige al menos 10.000 M€ de capitalización y beneficio positivo.</p>
        <p>El escenario supone que el precio alcanza la valoración conjunta actual en tres años. Para comprar se exige una rentabilidad anual compuesta tras costes de al menos el 10 % o la tasa de descuento del informe, si es mayor. Bajo estrés de tipos también debe quedar margen tras costes.</p>
        <p>El objetivo resulta del retorno, la covarianza entre acciones, la liquidez y los costes de mover la cartera. Puede mantener efectivo o reinvertirlo todo. El comité de precios evalúa por separado un horizonte de 63 sesiones. No hay venta programada. El peor decil resume la media del 10 % de bloques históricos más desfavorables.</p>
        <p>El retorno de la tesis se estima en moneda local. La asignación incorpora el riesgo histórico de divisa en EUR. La cartera se actualiza en EUR al último cierre verificado posterior al día de la señal, con un coste supuesto del 0,25 % por lado. Sin deuda, dividendos ni impuestos.</p>
      </details>
    </Panel>
    {data.learning&&<LearningPanel data={data} learning={data.learning}/>}
  </>;
}

function LearningPanel({data,learning}:{data:Dashboard;learning:NonNullable<Dashboard["learning"]>}) {
  const issues=data.monitoring?.filter(m=>["FAILED","RETRY"].includes(m.state)||m.status==="NO_FX")||[];
  const trained=data.decisions.filter(d=>d.online);
  return <Panel title="Aprendizaje de la red" meta={<span className="quiet">Último cierre · {date(learning.through)}</span>}>
    <div className="panel-body">
      <dl className="metrics">
        <div><dt>Redes por cotización</dt><dd>{learning.models}</dd></div>
        <div><dt>Ejemplos de entrenamiento</dt><dd>{learning.examples.toLocaleString("es-ES")}</dd></div>
        <div><dt>Bloques evaluados en vivo</dt><dd>{learning.blocks}</dd></div>
        <div><dt>Redes con peso en precio</dt><dd>{learning.contributing}</dd></div>
      </dl>
      <p className="quiet">Cada cierre añade los resultados que ya se conocen. El peso parte de cero y puede volver a cero. La red debe reducir el error frente al comité ajustado y al retorno cero en bloques nuevos de 63 sesiones sin solapamiento.</p>
      {!!issues.length&&<ErrorBox error={"Seguimiento pendiente de datos · "+issues.map(m=>m.symbol+(m.status==="NO_FX"?" (divisa)":"")).join(", ")}/>}
      {!!data.monitoring?.length&&<details><summary>Seguimiento de precios · {data.monitoring.length} cotizaciones en 48 horas</summary>
        <div className="table-scroll"><table><thead><tr><th>Acción</th><th>Cierre</th><th>Ejemplos</th><th>Uso de los datos</th></tr></thead>
          <tbody>{data.monitoring.map(m=><tr key={m.symbol}><td>{m.symbol}</td><td>{date(m.close)}</td><td>{m.examples?.toLocaleString("es-ES")??"—"}</td>
            <td>{m.status==="TRAINED_ONLY"?"Solo entrenamiento · cuentas incompletas":m.status==="MARKED"?"Precios y cambio verificados":m.status==="NO_FX"?"Solo entrenamiento · falta cambio":m.status==="PAUSED"?"Pausado":m.state==="FAILED"?"Revisión fallida":m.state==="RETRY"?"Reintentando":"Actualizando"}</td></tr>)}</tbody>
        </table></div>
      </details>}
      {!!trained.length&&<details><summary>Predicciones y error por acción en la última revisión</summary>
        <div className="table-scroll"><table className="hub-table"><thead><tr><th>Acción</th><th>Cierre</th><th>Retorno</th><th>Volatilidad anual</th><th>Caída máxima</th><th>Peso en precio</th><th>Sesiones restantes</th><th>Bloques</th><th>RMSE red</th><th>Comité</th><th>Cero</th></tr></thead>
        <tbody>{trained.map(d=>{const n=d.online!;return <tr key={d.analysis_id}><td>{d.symbol}</td><td>{date(n.through)}</td><td>{n.error?"Sin ajuste":pc(n.estimate)}</td>
          <td>{pc(n.tasks?.volatility)}<small className="cell-sub">RMSE {pc(n.task_rmse?.volatility)}</small></td>
          <td>{pc(n.tasks?.drawdown)}<small className="cell-sub">RMSE {pc(n.task_rmse?.drawdown)}</small></td>
          <td>{pc(n.weight)}</td><td>{n.remaining}</td><td>{n.blocks}</td><td>{pc(n.rmse.network)}</td><td>{pc(n.rmse.committee)}</td><td>{pc(n.rmse.zero)}</td></tr>})}</tbody></table></div>
        <p className="quiet">RMSE es la raíz del error cuadrático medio. Un valor menor indica menos error. El guion indica que aún falta el resultado.</p>
      </details>}
    </div>
  </Panel>;
}
