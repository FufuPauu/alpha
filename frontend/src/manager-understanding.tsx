import { useState } from "react";
import { ArrowRight, ShieldAlert, Wallet } from "lucide-react";
import { date, eur, integer, num, pc } from "./api";
import { Empty, ErrorBox, Loading, Panel, useQuery } from "./components";
import { REASONS } from "./manager-decisions";

export type CashAnalysis = {
  captured_at:string; reviewed_at?:string|null; available_cents:number; total_cash_cents:number;
  tax_reserve_cents:number; available_weight?:number|null; minimum_cash_cents?:number|null;
  funded_minimum_cash_cents?:number|null; cash_for_remaining_target_cents?:number|null;
  cash_above_mandate_cents?:number|null; remaining_target_cents?:number|null; mandate_status?:string;
  review_budget_cents?:number|null; review_planned_cents?:number|null; blocker?:string|null;
  current_volatility?:number|null; target_volatility?:number|null;
  reviews?:number|null; eligible?:number|null; sized?:number|null; executed?:number|null; deferred?:number|null;
};

export function CashReadout({cash,onRisk,onDecisions}:{cash:CashAnalysis;onRisk:()=>void;onDecisions:()=>void}) {
  const segments = [
    {label:"Mínimo de efectivo",value:cash.funded_minimum_cash_cents,tone:"floor"},
    {label:"Para el objetivo pendiente",value:cash.cash_for_remaining_target_cents,tone:"target"},
    {label:"Por encima del objetivo",value:cash.cash_above_mandate_cents,tone:"remaining"},
  ];
  const splitAvailable = segments.every(segment=>segment.value!=null);
  const volatilityBlocked = cash.blocker === "VOLATILITY_BUY_GUARD";
  const actual = cash.current_volatility, limit = cash.target_volatility;
  const counts = [
    ["Análisis revisados",cash.reviews], ["Pasaron los filtros",cash.eligible],
    ["Compras dimensionadas",cash.sized], ["Compras ejecutadas",cash.executed],
  ] as const;
  return <Panel title="Liquidez y decisiones" meta={<span className="quiet">{date(cash.captured_at)}</span>}>
    <div className="manager-explain-layout">
      <div className="manager-cash">
        <p className="manager-section-label"><Wallet size={17}/> Efectivo disponible</p>
        <p className="manager-cash-amount">{eur(cash.available_cents)}</p>
        <p className="muted">{cash.available_weight!=null&&<>{pc(cash.available_weight)} del patrimonio neto · </>}Tras reservar {eur(cash.tax_reserve_cents)} para impuestos simulados.</p>
        {splitAvailable&&<>
          {cash.available_cents>0&&<div className="manager-cash-bar" aria-hidden="true">
            {segments.map(segment=><span key={segment.tone} className={segment.tone} style={{width:`${(segment.value??0)/cash.available_cents*100}%`}}/>)}
          </div>}
          <dl className="manager-cash-legend">{segments.map(segment=><div key={segment.tone}>
            <dt><span className={segment.tone} aria-hidden="true"/>{segment.label}</dt><dd>{eur(segment.value)}</dd>
          </div>)}</dl>
        </>}
        <details className="manager-explain-details"><summary>Cómo se calcula</summary>
          <p>Saldo de efectivo {eur(cash.total_cash_cents)} menos reserva fiscal {eur(cash.tax_reserve_cents)}. El mínimo para nuevas compras es {eur(cash.minimum_cash_cents)}, el 5 % del patrimonio usado para medir riesgo.</p>
          {cash.remaining_target_cents!=null&&<p>Al mandato le quedan {eur(cash.remaining_target_cents)} por desplegar{cash.mandate_status==="BEHIND_DEADLINE"&&", con el plazo vencido"}. El presupuesto sigue sujeto a las reglas de ejecución.</p>}
        </details>
      </div>
      <div className={"manager-review"+(cash.blocker?" blocked":"")}>
        <p className="manager-section-label">{cash.blocker&&<ShieldAlert size={17}/>} Última revisión</p>
        <h3>{volatilityBlocked ? "Compras pausadas por volatilidad" : cash.blocker ? REASONS[cash.blocker]??cash.blocker :
          cash.executed ? "Compras simuladas ejecutadas" : cash.deferred ? "Compras aplazadas" :
          cash.reviewed_at ? "Sin compras ejecutadas en esta revisión" : "Esperando la primera revisión"}</h3>
        {volatilityBlocked&&actual!=null&&limit!=null&&<p>Volatilidad anualizada reciente <strong>{pc(actual)}</strong> frente al {pc(limit)} objetivo. Exceso de {num((actual-limit)*100)} p. p.</p>}
        {cash.reviewed_at&&<p className="quiet">Revisión del {date(cash.reviewed_at)}
          {cash.review_budget_cents!=null&&<> · presupuesto del ciclo {eur(cash.review_budget_cents)}</>}
          {cash.review_planned_cents!=null&&<> · asignado en órdenes {eur(cash.review_planned_cents)}</>}</p>}
        {counts.some(([,value])=>value!=null)&&<dl className="manager-review-counts">{counts.map(([label,value])=>
          <div key={label}><dt>{label}</dt><dd>{value==null?"—":integer.format(value)}</dd></div>)}</dl>}
        <div className="manager-explain-actions">
          <button className="text-link" onClick={onRisk}>Ver riesgo <ArrowRight size={14}/></button>
          <button className="text-link" onClick={onDecisions}>Ver decisiones <ArrowRight size={14}/></button>
        </div>
      </div>
    </div>
  </Panel>;
}

type TrackName = "SELECTION"|"BUY"|"CASH"|"ROTATE";
type SampleKey = "observations"|"issuers"|"entry_months"|"training"|"validation";
type Evidence = Partial<Record<SampleKey,number|null>>&{
  validation_baseline_mse?:number|null;validation_model_mse?:number|null;relative_mse_gain?:number|null;
  month_gain_floor?:number|null;validation_start?:string|null;purged_observations?:number|null;
  validation_entry_months?:number|null;validation_hac_lags?:number|null;
};
type LearningReport = {
  as_of:string;horizon_sessions:number;max_score_adjustment:number;
  requirements:Record<SampleKey,number>&{minimum_relative_mse_gain:number};
  tracks:{name:TrackName;status:string;fitted_at?:string|null;previous_cohorts:number;metrics:Evidence}[];
  outcome_coverage:{side:string;recorded:number;at_21:number;at_63:number;at_252:number}[];
};
const tracks = {
  SELECTION:["Selección","Compara el retorno neto simulado de una señal guardada con ACWI en euros."],
  BUY:["Compras","Contrasta las compras simuladas ejecutadas con ACWI en euros, usando el coste registrado y un coste estimado de salida."],
  CASH:["Salidas a efectivo","Compara el efectivo neto de la venta con lo que habría valido mantener las acciones."],
  ROTATE:["Sustituciones","Compara el valor de la posición sustituta y del efectivo restante con mantener la posición vendida."],
} satisfies Record<TrackName,[string,string]>;
const states:Record<string,string> = {
  ACTIVE:"Calibración en uso", AWAITING_EVALUATION:"Pendiente de evaluación",
  AWAITING_REEVALUATION:"Pendiente de recalcular con el método vigente",
  CALIBRATION_EXPIRED_OR_FUTURE:"La calibración está fuera de vigencia",
  NO_COMPATIBLE_OUTCOMES:"Evidencia compatible pendiente",
  INSUFFICIENT_MATURE_EVIDENCE:"Muestra madura insuficiente",
  INSUFFICIENT_PURGED_VALIDATION:"Muestra insuficiente tras separar fechas",
  NO_CHRONOLOGICAL_IMPROVEMENT:"La evidencia posterior no alcanza la mejora exigida",
};
const sampleLabels:Record<SampleKey,string> = {
  observations:"Resultados maduros",issuers:"Emisores distintos",entry_months:"Meses de entrada",
  training:"Casos de entrenamiento",validation:"Casos de validación",
};

export function ManagerLearning() {
  const report=useQuery<LearningReport>("/portfolio/learning",60);
  const [selected,setSelected]=useState<TrackName>("SELECTION");
  if (!report.data) return <Panel title="Cómo aprende el gestor">{report.error?<ErrorBox error={report.error}/>:<Loading/>}</Panel>;
  const data=report.data;
  const track=data.tracks.find(row=>row.name===selected);
  const metrics=track?.metrics;
  const hasValidation=metrics?.validation_baseline_mse!=null&&metrics.validation_model_mse!=null;
  return <Panel title="Cómo aprende el gestor" meta={<span className="quiet">{data.horizon_sessions} sesiones para calibrar</span>}>
    <div className="panel-body manager-learning">
      {report.error&&<ErrorBox error={report.error}/>}
      <div className="manager-learning-steps">
        <div><strong>Guarda la decisión</strong><p>Conserva la señal, fecha, filtros y costes conocidos en ese momento.</p></div>
        <div><strong>Espera el resultado</strong><p>Mide la evolución con precios en EUR y evita contar ventanas solapadas del mismo emisor.</p></div>
        <div><strong>Comprueba el ajuste</strong><p>Entrena con datos anteriores y exige una mejora en fechas posteriores para usar el ajuste.</p></div>
      </div>
      <div className="manager-learning-tabs" role="group" aria-label="Tipo de aprendizaje">
        {(Object.keys(tracks) as TrackName[]).map(name=><button key={name}
          className={"button small "+(selected===name?"primary":"secondary")} aria-pressed={selected===name}
          onClick={()=>setSelected(name)}>{tracks[name][0]}</button>)}
      </div>
      {track&&metrics&&<section className="manager-learning-track" aria-live="polite">
        <h3>{states[track.status]??track.status}</h3>
        <p>{tracks[selected][1]}</p>
        <p className="quiet">Última evaluación {date(track.fitted_at??undefined)}{track.previous_cohorts>0&&
          <> · {integer.format(track.previous_cohorts)} grupos con otra versión o configuración</>}.</p>
        <dl className="manager-learning-sample">{(Object.keys(sampleLabels) as SampleKey[]).map(key=>{
          const value=metrics[key], required=data.requirements[key];
          return <div key={key}><dt>{sampleLabels[key]}</dt><dd>
            <strong>{value==null?"—":integer.format(value)} / {integer.format(required)}</strong>
            {value!=null&&<meter min={0} max={required} value={Math.min(value,required)} aria-label={sampleLabels[key]}/>}
          </dd></div>;
        })}</dl>
        {hasValidation&&<dl className="metrics">
          <div><dt>Error de referencia</dt><dd>{pc(Math.sqrt(metrics.validation_baseline_mse!))}</dd></div>
          <div><dt>Error del modelo</dt><dd>{pc(Math.sqrt(metrics.validation_model_mse!))}</dd></div>
          <div><dt>Mejora del error cuadrático</dt><dd>{pc(metrics.relative_mse_gain)}</dd></div>
          <div><dt>Meses de validación</dt><dd>{metrics.validation_entry_months??"—"}</dd></div>
        </dl>}
        <details className="manager-explain-details"><summary>Qué puede cambiar en las decisiones</summary>
          <p>El modelo debe reducir al menos un {pc(data.requirements.minimum_relative_mse_gain)} el error cuadrático frente a una predicción de diferencia cero. Todos los meses pesan igual y el margen de mejora tiene en cuenta que varios meses pueden compartir el mismo movimiento de mercado.</p>
          {metrics.purged_observations!=null&&<p>Se apartaron {integer.format(metrics.purged_observations)} casos entre entrenamiento y validación porque su resultado aún no se conocía al comenzar la validación.</p>}
          <p>Selección y compras pueden ajustar la puntuación hasta ±{data.max_score_adjustment.toLocaleString("es-ES")}. Las salidas pueden exigir más ventaja antes de vender. Un ajuste activo caduca a los siete días.</p>
        </details>
      </section>}
      <h3>Resultados de operaciones simuladas</h3>
      {data.outcome_coverage.length ? <div className="table-scroll"><table>
        <thead><tr><th>Tipo</th><th>Registradas</th><th>Con resultado a 21 sesiones</th><th>A 63 sesiones</th><th>A 252 sesiones</th></tr></thead>
        <tbody>{data.outcome_coverage.map(row=><tr key={row.side}><td>{row.side==="BUY"?"Compras":"Ventas"}</td>
          {[row.recorded,row.at_21,row.at_63,row.at_252].map((value,index)=><td key={index}>{integer.format(value)}</td>)}</tr>)}</tbody>
      </table></div> : <Empty>Las operaciones ejecutadas y sus resultados aparecerán aquí.</Empty>}
    </div>
  </Panel>;
}
