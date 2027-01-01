import { useEffect,useState,type FormEvent } from "react";
import { api,compact,date,eur,integer,num,pc,type MacroGeography } from "./api";
import { Empty, ErrorBox, Loading, Panel, useQuery } from "./components";
import { MacroContext } from "./macro-context";

export const strategiesLabel: Record<string,string> = {
  VALUE:"Value", SMALL_MID:"Small / mid cap", LARGE_DIP:"Grande con caída",
};
export const engineLabels:Record<string,string>={qlib:"Qlib",kronos:"Kronos",tsfm:"TSFM Finance",finbert:"FinBERT",fingpt:"FinGPT",finer:"FiNER"};
export const THESIS: Record<string,string> = {
  VALIDATED_QUANTITATIVE:"Cumple filtros cuantitativos", WEAKENED:"Debilitada",
  INVALIDATED:"Invalidada", PENDING_DATA:"Datos pendientes",
};
export const REASONS: Record<string,string> = {
  ENTRY_PRICE_ABOVE_CEILING:"El precio con gastos supera el máximo de entrada",
  ENTRY_PRICE_UNVERIFIED:"Pendiente de verificar el precio máximo de entrada",
  VOLATILITY_EXCESS_UNCONFIRMED:"El exceso de volatilidad debe confirmarse en dos cierres",
  VOLATILITY_TRIM_COOLDOWN:"Ya se redujo esta posición por volatilidad en las últimas cinco sesiones",
  VOLATILITY_REDUCTION_IMMATERIAL:"El recorte no reduce suficientemente el riesgo",
  VOLATILITY_COMPARISON_UNAVAILABLE:"Faltan datos comparables para justificar el recorte",
  VOLATILITY_BUY_GUARD:"Compras en espera mientras la cartera supera el objetivo de volatilidad",
  SALE_TO_CASH_NOT_JUSTIFIED:"Mantener conserva más valor que vender a caja tras gastos y reserva",
  ENTRY_THESIS_VALIDATED:"Tesis de entrada comprobada",
  REENTRY_THESIS_REVALIDATED:"Nueva tesis comprobada tras la venta anterior",
  REENTRY_REQUIRES_NEW_RESEARCH:"La recompra necesita un análisis posterior a la venta",
  DIP_REPURCHASE_THESIS_REVALIDATED:"Caída adicional con tesis renovada: ampliación por tramos",
  DIP_EVIDENCE_INSUFFICIENT:"La caída no tiene evidencia suficiente para ampliar la posición",
  ADD_SIGNAL_VALIDATED:"Señal suficiente para estudiar una ampliación",
  ADD_REQUIRES_STRONGER_EVIDENCE:"La ampliación necesita una señal más fuerte o una caída con evidencia renovada",
  PURCHASE_THESIS_OR_SIGNAL_INSUFFICIENT:"Tesis o señal insuficientes para comprar",
  PURCHASE_OPPORTUNITY_CHANGED:"La oportunidad cambió antes de ejecutar la compra",
  FORECAST_NET_EDGE_INSUFFICIENT:"La predicción aprobada no ofrece margen suficiente tras incertidumbre y costes",
  FORECAST_OUT_OF_RANGE:"Predicción fuera del rango de control",
  FORECAST_CHANGED_AT_FILL:"La predicción cambió o caducó; se recalculará el plan antes de comprar",
  MARGINAL_CAPITAL_NOT_JUSTIFIED:"El capital adicional no compensa costes, incertidumbre y riesgo conjunto",
  SIZE_WITHIN_REBALANCE_BAND:"Dentro de la banda de rebalanceo", IMPROVES_NET_TAIL_OBJECTIVE:"Mejora el objetivo ajustado por riesgo",
  RISK_OR_TARGET_WEIGHT_REDUCTION:"Reduce el riesgo o acerca al peso objetivo", LOW_REMAINING_UPSIDE:"Poco potencial restante",
  NEGATIVE_VALUE_AFTER_PORTFOLIO_RISK:"Valor insuficiente tras evaluar el riesgo", THESIS_REVERSED:"Deterioro de valoración y riesgo",
  NEGATIVE_CASH_AND_DRAWDOWN:"Caja negativa y caída pronunciada", SESSION_NOT_OPEN:"Sesión regular cerrada",
  QUOTE_EXPIRED:"Cotización caducada", FX_EXPIRED:"Tipo de cambio caducado", RECENT_ORDER:"Orden reciente",
  QUOTE_WRONG_LISTING:"La cotización pertenece a otro mercado",
  QUOTE_FETCH_TIMEOUT:"La cotización quedó pendiente para la siguiente revisión",
  HELD_REFERENCE_ONLY:"Posición inmóvil con referencia reciente y margen de riesgo",
  NEEDS_FRESH_FUNDAMENTALS:"Actualización de fundamentales pendiente", FUNDAMENTAL_EVIDENCE_INCOMPLETE:"Evidencia fundamental incompleta",
  PRICE_REQUIRES_RESEARCH_REFRESH:"El precio requiere un nuevo análisis", QUOTE_CURRENCY_CHANGED:"Cambió la divisa de cotización",
  FX_REQUIRES_RESEARCH_REFRESH:"La divisa requiere un nuevo análisis",
  MODEL_VERSION_REQUIRES_REFRESH:"Pendiente de analizar con el modelo actualizado",
  VALUATION_REQUIRES_RECONCILIATION:"Valoración fuera del rango operativo · requiere conciliación",
  COMMON_RISK_HISTORY_INSUFFICIENT:"Histórico común insuficiente", EUR_RISK_SERIES_UNAVAILABLE:"Serie en EUR indisponible",
  RISK_ALLOCATION_INFEASIBLE:"Los límites de riesgo no permiten una asignación viable",
  EUR_RISK_SERIES_INSUFFICIENT:"Histórico en euros insuficiente", CROSS_MARKET_ALIGNMENT_INSUFFICIENT:"Fechas bursátiles comunes insuficientes",
  CASH_OR_EXPOSURE_LIMIT:"Límite de efectivo o exposición", WHOLE_SHARES:"Ajuste inferior a una acción",
  MINIMUM_PURCHASE_ROUNDED_UP:"Compra elevada al mínimo de acciones enteras",
  MINIMUM_PURCHASE_EXCEEDS_LIMIT:"El mínimo de compra supera el margen de la posición",
  BUY_TURNOVER_LIMIT:"Límite de compras de esta revisión",
  MARKET_DATA_UNAVAILABLE:"Proveedor de mercado indisponible", MANAGER_PAUSED_OR_READ_ONLY:"Gestor en pausa o libro en solo lectura",
  REVIEW_TIME_BUDGET:"Pendiente para la próxima revisión",
  MARKET_CAP_CHANGED:"La capitalización requiere actualizar la clasificación",
  RECOVER_DEPLOYED_CAPITAL:"Recupera el capital computable y mantiene acciones",
  KEEP_RECOVERED_POSITION:"Mantiene la posición residual sin reinvertir capital",
  CAPITAL_RECOVERY_CHANGED:"La venta ya no cubre el capital previsto",
  THESIS_REFRESH_REQUIRED:"La tesis requiere una nueva validación",
  EXIT_THESIS_CHANGED:"La evidencia actual no confirma el motivo de salida",
  ORDER_RISK_COVERAGE_INCOMPLETE:"Faltan series de riesgo para comprobar la orden",
  ORDER_VOLATILITY_LIMIT:"El lote superaría el objetivo de volatilidad de la cartera",
  ORDER_TAIL_RISK_LIMIT:"El lote alcanzaría el límite de pérdida de cola de la cartera",
  MINIMUM_HOLD_PERIOD:"Conserva el lote durante los primeros 30 días para rebalanceos y sustituciones",
  USER_SCHEDULED_PAPER_BUY:"Compra solicitada por ti",
  PORTFOLIO_RISK_GUARD:"Compras temporalmente bloqueadas por riesgo o valoración incompleta de la cartera",
  NO_PORTFOLIO_ALLOCATION:"El optimizador no asignó capital en esta revisión",
  ISSUER_ALREADY_HELD:"Ya existe otra cotización del mismo emisor en cartera",
  POSITION_CHANGED:"La posición cambió después de la revisión",
  CORPORATE_ACTION_OR_MARK_UNAVAILABLE:"Pendiente de conciliar eventos corporativos o actualizar el precio",
  PORTFOLIO_MARKS_INCOMPLETE:"Faltan precios vigentes para comprobar toda la exposición",
  CLASSIFICATION_UNAVAILABLE:"Falta verificar la región o estrategia",
  SCORE_INPUTS_MISSING:"Faltan datos para recalcular la señal",
  POSITION_CONCENTRATION_BREACH:"Reduce una posición que supera el máximo del 15,5%",
  PORTFOLIO_CONCENTRATION_BREACH:"Primero debe reducirse una concentración superior al 15,5%",
  ANALYSIS_CHANGED_OR_UNAVAILABLE:"El análisis cambió; se recalculará la orden",
  ENTRY_THESIS_NO_LONGER_ELIGIBLE:"La tesis de entrada ya no cumple los criterios",
  SECURITY_CLAIM_COMPATIBILITY:"El derecho cotizado no es compatible con la valoración de acciones ordinarias",
  ORDER_VOLUME_PARTICIPATION_LIMIT:"La compra supera el 1 % del volumen diario observado, acumulado en el día",
  PURCHASE_LIQUIDITY_UNVERIFIED:"Liquidez de compra insuficiente o sin verificar",
  JOINT_INTEGER_ALLOCATION:"Acciones y presupuesto asignados conjuntamente",
  JOINT_BUDGET_OR_TICKET:"El lote conjunto no permite esta compra con sus pesos y ticket mínimo",
  TICKET_EXCEEDS_TARGET:"El peso objetivo no alcanza el ticket mínimo",
  TICKET_EXCEEDS_LIQUIDITY:"La liquidez verificable no cubre el ticket mínimo",
  TICKET_EXCEEDS_BUDGET:"El presupuesto de la revisión no cubre el ticket mínimo",
  LIMITED_TICKET_ROUNDING:"Ticket mínimo admitido tras volver a calcular el riesgo",
  TICKET_RISK_CHANGED:"El riesgo cambió antes de liquidar el ticket",
  AFTER_TAX_ROTATION_ADVANTAGE:"Ventaja de sustitución tras gastos y reserva fiscal estimada",
  ROTATION_NO_NET_ADVANTAGE:"Mantiene la posición: la alternativa no supera el coste y el margen exigido",
  ROTATION_MODEL_EVIDENCE_MISSING:"Faltan supuestos comparables para justificar la sustitución",
  ROTATION_EXECUTION_WINDOW:"La sustitución necesita una sesión abierta y precios vigentes en ambas empresas",
  ROTATION_BATCH_NOT_EXECUTED:"Mantiene la posición porque la compra asociada no se completó",
};

type ScheduledPurchase={
  id:string;state:string;due_at:string;error?:string;
  payload:{symbol:string;session_date:string;starts_at:string;expires_at:string;minimum_cents?:number;maximum_cents:number;
    units?:number;target_position?:boolean};
  result?:{status:string;reason?:string;open_cost_cents?:number;fill?:{
    amount_cents:number;quantity:number;fees_cents:number;fill_eur:string;quote:{price:string;observed_at:string}}};
};
type PurchaseListing={symbol:string;name:string;session_date:string};

const scheduledStates:Record<string,string>={
  QUEUED:"Programada",RUNNING:"En revisión",RETRY:"Pendiente de reintento",FAILED:"Fallida",
  EXECUTED:"Ejecutada",BLOCKED:"Bloqueada",EXPIRED:"Caducada",TARGET_REACHED:"Objetivo ya alcanzado",
};
const scheduledReasons:Record<string,string>={
  PURCHASE_LIQUIDITY_UNVERIFIED:"La negociación media de 20 sesiones está por debajo de 500.000 € o falta el dato.",
  SESSION_WINDOW_EXPIRED:"Terminó la sesión programada.",LISTING_IDENTITY_CHANGED:"La ficha y la cotización deben corresponder a la misma acción.",
  WHOLE_SHARE_MINIMUM:"Las acciones enteras y los costes impiden alcanzar el mínimo dentro del presupuesto.",
  ACCOUNT_RISK_STOP:"El límite de caída del patrimonio bloquea nuevas compras.",
  PAPER_PAUSED_OR_READ_ONLY:"La cuenta simulada está pausada o en modo de lectura.",
  ORDER_BUDGET_LIMIT:"El precio con la comisión supera el importe máximo.",
  QUOTE_UNAVAILABLE:"La fuente aún no ofrece una cotización verificable.",
};

export function ScheduledPurchases({canBuy,onFilled}:{canBuy?:boolean;onFilled?:()=>void}){
  const query=useQuery<ScheduledPurchase[]>("/portfolio/scheduled-purchases",8);
  const [add,setAdd]=useState(false),[symbol,setSymbol]=useState(""),[mode,setMode]=useState("target");
  const [pending,setPending]=useState(false),[error,setError]=useState(""),[watched,setWatched]=useState("");
  const choices=useQuery<PurchaseListing[]>(add?"/portfolio/purchase-listings":null);
  const listing=choices.data?.find(row=>row.symbol===symbol)??choices.data?.[0];
  const recent=query.data?.find(row=>row.id===watched);
  useEffect(()=>{
    if(recent?.result?.status==="EXECUTED"){setWatched("");onFilled?.();}
  },[recent?.result?.status,onFilled]);
  async function submit(event:FormEvent<HTMLFormElement>){
    event.preventDefault();
    if(!listing)return;
    const data=new FormData(event.currentTarget);
    const maximum_cents=Math.round(Number(data.get("maximum"))*100);
    const sizing=mode==="target"?{target_position:true,minimum_cents:Math.round(Number(data.get("minimum"))*100)}:
      {units:Number(data.get("units"))};
    setPending(true);setError("");
    try {
      const job=await api<ScheduledPurchase>("/portfolio/scheduled-purchases",{symbol:listing.symbol,
        session_date:data.get("date"),maximum_cents,...sizing,request_id:crypto.randomUUID()},AbortSignal.timeout(15000));
      setWatched(job.id);setAdd(false);query.reload();
    }catch(error){setError((error as Error).message);}finally{setPending(false);}
  }
  const precision=new Intl.NumberFormat("es-ES",{maximumFractionDigits:4});
  return <Panel title="Compras solicitadas" meta={canBuy&&<button className="button secondary small" type="button"
    aria-expanded={add} onClick={()=>setAdd(!add)}>{add?"Cerrar":"Nueva compra simulada"}</button>}>
    {add&&<div className="panel-body">{choices.error ? <ErrorBox error={choices.error}/> : !listing ? <Loading/> :
      <form className="lab-form" onSubmit={submit}>
        <label>Acción verificada<select value={listing.symbol} onChange={event=>setSymbol(event.target.value)}>{choices.data?.map(row=>
          <option value={row.symbol} key={row.symbol}>{row.symbol} · {row.name}</option>)}</select></label>
        <label>Sesión<input type="date" name="date" key={listing.symbol} min={listing.session_date} defaultValue={listing.session_date} required/></label>
        <label>Tamaño de la orden<select value={mode} onChange={event=>setMode(event.target.value)}>
          <option value="target">Coste total objetivo de la posición</option><option value="units">Número de acciones</option>
        </select></label>
        {mode==="target"?<label>Coste mínimo total, en EUR<input name="minimum" type="number" min=".01" step=".01" required/></label>:
          <label>Acciones<input name="units" type="number" min="1" defaultValue="1" step="1" required/></label>}
        <label>{mode==="target"?"Coste máximo total, en EUR":"Cargo máximo, en EUR"}<input name="maximum" type="number"
          min=".01" step=".01" required/></label>
        <button className="button primary" disabled={pending||!canBuy}>{pending?"Registrando…":"Solicitar compra"}</button>
      </form>}
      {listing&&mode==="target"&&<p className="muted">El cálculo cuenta los lotes abiertos y las comisiones para completar el importe. La orden se revisa durante la sesión elegida.</p>}
      {error&&<ErrorBox error={error}/>}
    </div>}
    {query.error&&<ErrorBox error={query.error}/>}
    {!query.data&&!query.error ? <Loading/> : !query.data?.length ? <Empty>Sin compras solicitadas.</Empty> :
    <div className="table-scroll"><table><thead><tr><th>Acción</th><th>Sesión</th><th>Importe con gastos</th><th>Ejecución</th></tr></thead>
      <tbody>{query.data.map(({id,state,error,payload,result,due_at})=>{
        const status=result?.status??state,reason=result?.reason;
        return <tr key={id}><td><strong>{payload.symbol}</strong>{payload.units&&<small className="cell-sub">{integer.format(payload.units)} acc.</small>}</td><td>{date(payload.starts_at)}<small className="cell-sub">Hasta {date(payload.expires_at)}</small></td>
          <td>{payload.minimum_cents==null?`Hasta ${eur(payload.maximum_cents)}`:`${eur(payload.minimum_cents)} a ${eur(payload.maximum_cents)}`}
            {payload.target_position&&<small className="cell-sub">Coste total de la posición</small>}</td>
          <td><span className={status==="EXECUTED"?"positive":status==="BLOCKED"||status==="EXPIRED"?"negative":""}>{scheduledStates[status]??status}</span>
            {state==="RETRY"&&<small className="cell-sub">Desde {date(due_at)}</small>}
            {(reason||error)&&<small className="cell-sub">{reason==="PURCHASE_LIQUIDITY_UNVERIFIED"&&(payload.units||payload.target_position)
              ? "Falta volumen verificable para la orden." : reason ? scheduledReasons[reason]??REASONS[reason]??reason : error}</small>}
            {result?.fill&&<small className="cell-sub">{integer.format(result.fill.quantity)} acc. a {precision.format(Number(result.fill.fill_eur))} €/acc. · {eur(result.fill.amount_cents)} de cargo</small>}
            {result?.fill&&<small className="cell-sub">{eur(result.fill.fees_cents)} de comisión · Precio observado {date(result.fill.quote.observed_at)}</small>}
            {status==="TARGET_REACHED"&&<small className="cell-sub">Coste abierto {eur(result?.open_cost_cents)}</small>}
          </td></tr>;
      })}</tbody></table></div>
    }
  </Panel>;
}

type Check = { code:string; state:string; actual?:number | null; required?:number | null };
type ThesisArgument = {id:string;title:string;observed_text?:string;period_label:string;implication:string};
export type DecisionDocument = {
  order_risk?:{allowed:boolean;reason?:string|null;observations?:number;
    before_annual_volatility?:number;after_annual_volatility?:number;volatility_limit?:number;
    before_es95?:number;after_es95?:number;es95_limit?:number};
  capital_decision?:{status:string;allowed:boolean;sessions:number;expected_net_eur:number|null;
    conservative_net_eur:number|null;certainty_equivalent_eur:number|null;round_trip_cost_eur?:number;
    incremental_risk_penalty_eur?:number;notional_eur?:number;interpretation:string};
  name?:string; strategy?:string; reasons:string[]; settlement_reason?:string; purchase_blocker?:string;
  ticket_rounding?:{extra_weight:number;limit:number;recent_annualized_volatility:number};
  current_units:number; target_units:number; current_weight?:number; target_weight?:number;
  metrics?:{upside:number;annual_vol:number;score:number;momentum?:number;
    score_breakdown?:{contributions:Record<string,number>;before_limits:number;base_score:number;
      limit_adjustment:number;substituted_inputs:string[]};
    learning?:{status:string;adjustment:number;raw_score:number;observations?:number};
    trade_learning?:{status:string;adjustment:number;observations?:number}};
  purchase_opportunity?:{mode:string;allowed:boolean;max_additional_weight:number|null;
    decline_from_last_purchase?:number|null};
  calibrated_signal?:{status:string;horizon_sessions:number;threshold:number;probability:number;
    expected_sector_excess_return:number;triple_barrier_take_probability?:number|null}|null;
  forecast?:{status:string;horizons:Record<string,{sessions:number;mean_total_return:number;mean_active_return:number;
    p05_active:number;p95_active:number;model_id:string}>};
  mark?:{unit_eur?:string;quote:{observed_at:string}};
  purchase_preview?:{units:number;total_cents:number};
  research_engines?:Record<string,{status:string;engine_status:string;available_at:string;feature:string;value:number|null}>;
  qualitative_context?:{source_disclosures:number;hard_issues:string[];pending:string[];
    macro_transmission?:{status:string;geography?:MacroGeography|null;chains:{channel:string;macro_value:number;issuer_value:number;
      pressure_observed:boolean;hypothesis:string;falsifier:string}[]};
    observed:{topic:string;value:number;interpretation:string}[]};
  rotation?:{status:string;buyer_symbol?:string;model_advantage_cents?:number;hurdle_cents?:number;
    sale?:{fee_cents:number;incremental_tax_reserve_cents:number}};
  thesis?:{status:string;strategy?:string;previous_status?:string;analysis_as_of?:string;qualitative_pending?:string[];fundamental_detail?:string;
    checks?:Check[];reasons?:string[];adaptation?:{mode:string;trade_count_used:boolean;value_trap:{status:string;vetoes:string[]};changes:{field:string;baseline:number;effective:number;band:number[]}[]};
    observations?:{upside?:number;momentum_63?:number;p10_upside?:number|null;drawdown_recent?:number|null};
    price_discipline?:{currency:string;maximum_price:string;fair_value:string;profit_review_price?:number;p10?:number;p90?:number};
    evidence?:{currency:string|null;reviewed_price:number|null;
      scenarios:{name:string;value_per_share:number;gap_to_price:number}[];
      supporting_arguments:ThesisArgument[];challenging_arguments:ThesisArgument[];
      data_requests:{code:string;question:string;preferred_source:string;blocks:boolean}[];
      disconfirmers:{trigger:string;measurement:string;response:string}[]};
  };
  capital_recovery?:{state:string;unrecovered_cents?:number;preview?:{available_proceeds_cents:number;units_remaining:number}};
};
export type ManagerDecision = {
  id:string; at:string; analysis_id?:string; symbol:string; action:string; status:string; document:DecisionDocument;
};

export function valuationUpside(value?:number|null) {
  return value != null && (!Number.isFinite(value) || value < -1 || value > 2) ? "Pendiente de conciliación" : pc(value);
}

const checkLabels: Record<string,{ label:string; format:(value?:number|null)=>string }> = {
  MIN_MARGIN_OF_SAFETY:{label:"Margen de seguridad",format:pc},
  MIN_UPSIDE:{label:"Potencial de valoración",format:valuationUpside},
  MAX_PRICE_EARNINGS:{label:"Precio / beneficio",format:value => value == null ? "—" : num(value) + "×"},
  MIN_CFO_MARGIN:{label:"Margen de caja operativa",format:pc},
  MIN_OPERATING_MARGIN:{label:"Margen operativo",format:pc},
  MIN_ROIIC_5Y:{label:"Retorno incremental a 5 años",format:pc},
  MIN_FCF_CONVERSION:{label:"Conversión a flujo de caja libre",format:pc},
  MIN_PEAK_TO_LAST:{label:"Caída desde el máximo",format:pc},
  MAX_PEAK_TO_LAST:{label:"Caída desde el máximo",format:pc},
  MIN_DAILY_TURNOVER_EUR:{label:"Importe diario negociado",format:value => value == null ? "—" : compact.format(value) + " €"},
  MIN_CAP_EUR:{label:"Capitalización",format:value => value == null ? "—" : compact.format(value) + " €"},
  MAX_CAP_EUR:{label:"Capitalización",format:value => value == null ? "—" : compact.format(value) + " €"},
};
const contributionLabels:Record<string,string> = {
  valuation:"Potencial de valoración",momentum:"Evolución del precio a 63 sesiones",
  downside:"Escenario adverso P10",volatility:"Volatilidad",dispersion:"Dispersión de la valoración",sector:"Calidad sectorial",
};
const scoreNumber=(value:number,signed=false)=>value.toLocaleString("es-ES",
  {minimumFractionDigits:3,maximumFractionDigits:4,signDisplay:signed?"exceptZero":"auto"});

function ScoreCalculation({metrics}:{metrics:NonNullable<DecisionDocument["metrics"]>}) {
  const breakdown=metrics.score_breakdown;
  if (!breakdown) return null;
  const adjusted = [
    {label:"Ajuste por señales históricas",fit:metrics.learning},
    {label:"Ajuste por compras ejecutadas",fit:metrics.trade_learning},
  ];
  return <details className="manager-explain-details"><summary>Cómo se calculó la puntuación · {scoreNumber(metrics.score)}</summary>
    <dl className="manager-score-breakdown">
      {Object.entries(breakdown.contributions).map(([name,value])=><div key={name}>
        <dt>{contributionLabels[name]??name}</dt><dd>{scoreNumber(value,true)}</dd>
      </div>)}
      {breakdown.limit_adjustment!==0&&<div><dt>Ajuste por límite de la escala</dt><dd>{scoreNumber(breakdown.limit_adjustment,true)}</dd></div>}
      <div className="score-total"><dt>Puntuación base</dt><dd>{scoreNumber(breakdown.base_score)}</dd></div>
      {adjusted.map(({label,fit})=><div key={label}><dt>{label}{fit?.status==="APPLIED"&&fit.observations!=null&&
        <small className="cell-sub">{integer.format(fit.observations)} resultados evaluables</small>}</dt>
        <dd>{fit?.status==="APPLIED"?scoreNumber(fit.adjustment,true):"Pendiente de calibración"}</dd></div>)}
      <div className="score-total"><dt>Puntuación final</dt><dd>{scoreNumber(metrics.score)}</dd></div>
    </dl>
    <p className="muted">La puntuación ordena oportunidades. El tamaño y la ejecución se evalúan con el riesgo, el efectivo y el precio de la orden.</p>
    {!!breakdown.substituted_inputs.length&&<p className="muted">{breakdown.substituted_inputs.map(key=>
      ({momentum:"Impulso sin dato, aporte cero",downside:"P10 sin dato, aporte cero",
        dispersion:"Dispersión sin dato, se aplica una penalización prudente"}[key]??key)).join(" · ")}.</p>}
  </details>;
}

export function DecisionThesis({ document, analysis, onNavigate }: {
  document:DecisionDocument; analysis?:string; onNavigate?:()=>void;
}) {
  const thesis = document.thesis;
  const strategy = thesis?.strategy ?? document.strategy;
  const checks = (thesis?.checks ?? []).filter(check => checkLabels[check.code]);
  const prices = thesis?.price_discipline;
  const evidence = thesis?.evidence;
  const orderRisk = document.order_risk;
  const observations = [
    { label:"Potencial según valoración", value:thesis?.observations?.upside ?? document.metrics?.upside, format:valuationUpside },
    { label:"Variación a 63 sesiones", value:thesis?.observations?.momentum_63 ?? document.metrics?.momentum },
    { label:"Volatilidad anualizada", value:document.metrics?.annual_vol },
    { label:"Potencial en escenario P10", value:thesis?.observations?.p10_upside, format:valuationUpside },
  ].filter(item => item.value != null);
  return <div className="manager-thesis">
    <p><strong>{thesis ? THESIS[thesis.status] ?? thesis.status : "Tesis pendiente"}</strong>
      {strategy && <> · {strategiesLabel[strategy] ?? strategy}</>}
      {thesis?.analysis_as_of && <small className="cell-sub">Análisis del {date(thesis.analysis_as_of)}</small>}</p>
    {thesis?.fundamental_detail && <p>{thesis.fundamental_detail}</p>}
    {document.ticket_rounding&&<p>Redondeo para alcanzar el ticket mínimo de hasta {num(document.ticket_rounding.limit*100)} p. p.
      Incremento usado de {num(document.ticket_rounding.extra_weight*100)} p. p. y volatilidad estimada de {pc(document.ticket_rounding.recent_annualized_volatility)}.</p>}
    {prices&&<p>Precio máximo de entrada {num(Number(prices.maximum_price))} {prices.currency} con gastos.
      {prices.p10!=null&&prices.p90!=null&&<> Rango P10–P90 {num(prices.p10)}–{num(prices.p90)} {prices.currency}.</>}
      {prices.profit_review_price!=null&&<> Revisar la posición desde {num(prices.profit_review_price)} {prices.currency}.</>}</p>}
    {observations.length > 0 && <dl className="metrics">{observations.map(item =>
      <div key={item.label}><dt>{item.label}</dt><dd>{(item.format ?? pc)(item.value)}</dd></div>)}</dl>}
    {!!evidence?.scenarios.length && <details open><summary>Escenarios frente al precio evaluado</summary>
      <p>Precio de referencia {num(evidence.reviewed_price)} {evidence.currency}.</p>
      <div className="table-scroll"><table><thead><tr><th>Escenario</th><th>Valor por acción</th><th>Diferencia frente al precio</th></tr></thead>
        <tbody>{evidence.scenarios.map(s=><tr key={s.name}><td>{{BEAR:"Adverso",BASE:"Base",BULL:"Favorable",
          PESSIMISTIC:"Adverso",OPTIMISTIC:"Favorable"}[s.name.toUpperCase()] ?? s.name}</td>
          <td>{num(s.value_per_share)} {evidence.currency}</td><td>{pc(s.gap_to_price)}</td></tr>)}</tbody></table></div>
      <small className="cell-sub">Valores condicionados a los supuestos y al tipo de cambio del análisis.</small>
    </details>}
    {evidence && !!(evidence.supporting_arguments.length+evidence.challenging_arguments.length+
      evidence.data_requests.length+evidence.disconfirmers.length) && <details><summary>Evidencia y condiciones de revisión</summary>
      {evidence.supporting_arguments.map(a=><p key={a.id}><strong>A favor · {a.title} {a.observed_text}</strong>
        <small className="cell-sub">{a.period_label} · {a.implication}</small></p>)}
      {evidence.challenging_arguments.map(a=><p key={a.id}><strong>Objeción · {a.title} {a.observed_text}</strong>
        <small className="cell-sub">{a.period_label} · {a.implication}</small></p>)}
      {evidence.disconfirmers.map(a=><p key={a.trigger}><strong>{a.trigger}</strong>
        <small className="cell-sub">{a.measurement} · {a.response}</small></p>)}
      {evidence.data_requests.map(a=><p key={a.code}><strong>{a.blocks ? "Dato bloqueante" : "Dato pendiente"} · {a.question}</strong>
        <small className="cell-sub">{a.preferred_source}</small></p>)}
    </details>}
    {orderRisk && <details open><summary>Comprobación de riesgo del lote</summary>
      {orderRisk.reason && <p>{REASONS[orderRisk.reason] ?? orderRisk.reason}</p>}
      {orderRisk.observations != null && <dl className="metrics">
        <div><dt>Volatilidad anualizada · antes → tras el lote</dt><dd>{pc(orderRisk.before_annual_volatility)} → {pc(orderRisk.after_annual_volatility)}</dd></div>
        <div><dt>Límite de volatilidad</dt><dd>{pc(orderRisk.volatility_limit)}</dd></div>
        <div><dt>ES 95 % · antes → tras el lote</dt><dd>{pc(orderRisk.before_es95)} → {pc(orderRisk.after_es95)}</dd></div>
        <div><dt>Límite de ES 95 %</dt><dd>{pc(orderRisk.es95_limit)}</dd></div>
      </dl>}
    </details>}
    {document.purchase_opportunity && <p>Compra evaluada: {{ENTRY:"entrada",REENTRY:"recompra tras venta",ADD:"ampliación",DIP_ADD:"ampliación en caída"}[document.purchase_opportunity.mode] ?? document.purchase_opportunity.mode}
      {document.purchase_opportunity.decline_from_last_purchase != null && <> · caída desde el último lote {pc(document.purchase_opportunity.decline_from_last_purchase)}</>}
      {document.purchase_opportunity.max_additional_weight != null && <> · tramo máximo {pc(document.purchase_opportunity.max_additional_weight)} del NAV</>}.
      <small className="cell-sub">{document.purchase_opportunity.allowed ? "Puede competir por presupuesto según el riesgo de cartera." : "Sin autorización de compra en esta revisión."}</small></p>}
    {document.metrics?.score_breakdown && <ScoreCalculation metrics={document.metrics}/>}
    {!document.metrics?.score_breakdown && document.metrics?.learning?.status === "APPLIED" && <p>Ajuste por resultados maduros: {scoreNumber(document.metrics.learning.adjustment,true)} puntos de utilidad · {document.metrics.learning.observations} observaciones.
      <small className="cell-sub">Modifica la puntuación, con un límite de ±0,025; no representa una rentabilidad esperada.</small></p>}
    {document.capital_decision && <details open><summary>¿Compensa añadir este capital?</summary>
      {document.capital_decision.expected_net_eur == null ? <p className="muted">No hay una expectativa aprobada para este lote. El potencial de valoración y la puntuación no estiman su beneficio esperado.</p> : <>
        <dl className="metrics">
          <div><dt>Resultado neto esperado del lote · {document.capital_decision.sessions} sesiones</dt><dd>{eur(document.capital_decision.expected_net_eur*100)}</dd></div>
          <div><dt>Resultado prudente tras incertidumbre</dt><dd>{eur((document.capital_decision.conservative_net_eur ?? 0)*100)}</dd></div>
          <div><dt>Costes de ida y vuelta estimados</dt><dd>{eur((document.capital_decision.round_trip_cost_eur ?? 0)*100)}</dd></div>
          <div><dt>Penalización por riesgo incremental</dt><dd>{eur((document.capital_decision.incremental_risk_penalty_eur ?? 0)*100)}</dd></div>
          <div><dt>Ventaja ajustada por riesgo frente a efectivo</dt><dd>{eur((document.capital_decision.certainty_equivalent_eur ?? 0)*100)}</dd></div>
        </dl>
        <p>{document.capital_decision.allowed ? "El lote supera esta comparación económica." : "Este lote no justifica añadir capital."}</p>
        <p className="muted">Estimaciones condicionadas al modelo. Efectivo con retorno supuesto cero; costes de salida e impacto de referencia. La ventaja ajustada por riesgo es una utilidad de decisión, sin probabilidad de beneficio certificada.</p>
      </>}
    </details>}
    {document.calibrated_signal&&<p>Probabilidad calibrada de superar {pc(document.calibrated_signal.threshold)} en {document.calibrated_signal.horizon_sessions} sesiones: {pc(document.calibrated_signal.probability)}.
      {` Exceso sectorial estimado ${pc(document.calibrated_signal.expected_sector_excess_return)} · ${document.calibrated_signal.status==="APPROVED"?"aprobado para simulación":"evaluación paralela"}.`}</p>}
    {document.forecast&&Object.keys(document.forecast.horizons).length>0&&<div className="table-scroll"><table><thead><tr><th>Horizonte</th><th>Retorno total estimado</th><th>Retorno relativo estimado</th><th>Error relativo · banda empírica</th></tr></thead><tbody>
      {Object.values(document.forecast.horizons).map(f=><tr key={f.sessions}><td>{f.sessions} sesiones</td><td>{pc(f.mean_total_return)}</td><td>{pc(f.mean_active_return)}</td><td>{pc(f.p05_active)} a {pc(f.p95_active)}</td></tr>)}
    </tbody></table><small className="cell-sub">Antes de costes de operación. La banda usa errores posteriores al entrenamiento; su cobertura no está garantizada ante un cambio de mercado.</small></div>}
    {!!Object.keys(document.research_engines??{}).length && <details><summary>Evidencia de los modelos financieros</summary>
      <p className="muted">Salidas de investigación pendientes de validación operativa.</p>
      <dl className="metrics">{Object.entries(document.research_engines??{}).map(([name,model])=><div key={name}><dt>{engineLabels[name]??name}</dt>
        <dd>{model.value==null ? model.status==="MODEL_OUTPUT_OUT_OF_RANGE" ? "Fuera de rango" : "Sin salida para el símbolo" :
          model.feature==="finer_numeric_candidates" ? `${integer.format(model.value)} candidatos numéricos` :
          model.feature.endsWith("_tone") ? `${num(model.value)} de −1 a 1` : pc(model.value)}</dd>
        <small>{date(model.available_at)}</small></div>)}</dl></details>}
    {checks.length > 0 && <div className="table-scroll"><table><thead><tr>
      <th>Criterio</th><th>Observado</th><th>Umbral</th>
    </tr></thead><tbody>{checks.map(check => {
      const info = checkLabels[check.code];
      return <tr key={check.code}><td>{info.label}
        <small className={"cell-sub" + (check.state === "PASS" ? " positive" : "")}>
          {check.state === "PASS" ? "Cumple" : check.state === "MISSING" ? "Pendiente" : "Fuera de umbral"}</small></td>
        <td>{info.format(check.actual)}</td>
        <td>{check.code.startsWith("MAX_") ? "≤" : "≥"} {info.format(check.required)}</td></tr>;
    })}</tbody></table></div>}
    {thesis?.adaptation&&<details><summary>Umbrales variables y protección frente a trampas</summary>
      <p>Modo: {thesis.adaptation.mode==="BOUNDED_CONTEXTUAL"?"adaptación acotada por contexto":"filtros fijos solicitados"}. Cribado de trampas: {thesis.adaptation.value_trap.status}. La falta de compras no interviene en el ajuste.</p>
      <div className="table-scroll"><table><thead><tr><th>Criterio</th><th>Anterior</th><th>Aplicado</th><th>Banda</th></tr></thead><tbody>{thesis.adaptation.changes.map(c=><tr key={c.field}><td>{c.field}</td><td>{num(c.baseline)}</td><td>{num(c.effective)}</td><td>{num(c.band[0])} a {num(c.band[1])}</td></tr>)}</tbody></table></div>
      <p className="muted">Las bandas son reglas expertas pendientes de validación histórica. No modifican los controles de identidad, integridad, liquidez o concentración.</p>
    </details>}
    {!!thesis?.qualitative_pending?.length && <p className="muted">Revisión cualitativa pendiente · {thesis.qualitative_pending.join(", ")}</p>}
    {document.qualitative_context && <details><summary>Contexto documentado de la empresa</summary>
      {document.qualitative_context.macro_transmission?.geography && <MacroContext context={document.qualitative_context.macro_transmission.geography}/>}
      {document.qualitative_context.macro_transmission?.chains.map(chain=><div key={chain.channel}>
        <p><strong>{chain.pressure_observed ? "Presión que contrastar" : "Canal que vigilar"}</strong> · {chain.hypothesis}.</p>
        <p className="muted">{chain.falsifier}. La exposición geográfica y contractual del emisor requiere verificación; no se asigna una probabilidad a este relato.</p>
      </div>)}
      <p>{document.qualitative_context.source_disclosures} documentos corporativos referenciados. {document.qualitative_context.hard_issues.length ? "Hay incidencias de integridad que revisar." : "Sin incidencias adicionales de integridad detectadas por esta comprobación."}</p>
      {document.qualitative_context.observed.map(item=><p key={item.topic}>
        {{CASH_GENERATION:"Generación de caja libre",INCREMENTAL_CAPITAL_RETURN:"Retorno incremental del capital",OPERATING_PROFITABILITY:"Rentabilidad operativa"}[item.topic]??item.topic}: {item.interpretation==="POSITIVE"?"positiva":"no positiva"}.</p>)}
      <p className="muted">Siguen pendientes la lectura del contenido de los documentos, la causalidad de los catalizadores, la posición competitiva futura y la liquidez intradía verificada.</p>
    </details>}
    {document.rotation?.buyer_symbol && <p>Sustitución por {document.rotation.buyer_symbol} · Ventaja prudente de modelo {eur(document.rotation.model_advantage_cents)} frente al margen exigido de {eur(document.rotation.hurdle_cents)}.
      {document.rotation.sale && <> Comisión de venta {eur(document.rotation.sale.fee_cents)} · reserva fiscal adicional estimada {eur(document.rotation.sale.incremental_tax_reserve_cents)}.</>}
      <small className="cell-sub">Comparación de supuestos, sin probabilidad ni rentabilidad esperada asignadas. Estado: {document.rotation.status === "APPROVED" ? "Comprobada" : "Pendiente o no ejecutada"}.</small></p>}
    {analysis && <a className="text-link" href={"#investigacion/" + analysis} onClick={onNavigate}>Abrir análisis de la empresa</a>}
  </div>;
}

export function NextPurchases({ decisions, runAt, previous=false, save }: {
  decisions:ManagerDecision[]; runAt?:string; previous?:boolean; save:(row:ManagerDecision)=>React.ReactNode;
}) {
  const planned = (row:ManagerDecision) => row.status === "DEFERRED" && ["BUY","OVERWEIGHT"].includes(row.action);
  const candidates = decisions.filter(row => planned(row) && row.document.target_units>row.document.current_units)
    .sort((a,b) => Number(planned(b))-Number(planned(a)) ||
      (b.document.metrics?.score ?? -Infinity)-(a.document.metrics?.score ?? -Infinity) || a.symbol.localeCompare(b.symbol));
  if (previous && !candidates.length) return null;
  return <Panel title={previous ? "Compras propuestas en revisiones anteriores" : "Próximas compras"} meta={runAt && <span className="quiet">{date(runAt)}</span>}>
    {candidates.length ? <>
      <p className="manager-watch-note muted">{previous ? "Importes y acciones de la revisión indicada. Para operar hace falta un plan vigente." :
        "Planes con análisis, unidades e importe asignados. Se ejecutan tras volver a verificar precio, liquidez, sesión y límites."}</p>
      <div className="manager-watch-list">{candidates.map(row => {
        const doc = row.document;
        const order = planned(row);
        const strategy = doc.strategy ?? doc.thesis?.strategy;
        const units = order ? doc.purchase_preview?.units ?? doc.target_units-doc.current_units : 0;
        const markedNotional = doc.mark?.unit_eur ? Number(doc.mark.unit_eur)*units*100 : undefined;
        const reason = doc.settlement_reason ?? doc.reasons[0];
        return <article key={row.symbol}>
          <div className="manager-watch-heading">
            <div><strong>{row.symbol}</strong>{doc.name && doc.name !== row.symbol && <small className="cell-sub">{doc.name}</small>}</div>
            <span className={"badge " + (order && !previous ? "amber" : "blue")}><span/>{previous ? date(row.at) : row.action === "OVERWEIGHT" ? "Ampliación aplazada" : "Compra aplazada"}</span>
          </div>
          <div className="manager-watch-fields">
            <span><small>Estrategia</small>{strategy ? strategiesLabel[strategy] ?? strategy : "Pendiente"}</span>
            <span><small>Potencial de valoración</small>{valuationUpside(doc.metrics?.upside ?? doc.thesis?.observations?.upside)}</span>
            <span><small>Peso actual → objetivo</small>{pc(doc.current_weight)} → {pc(doc.target_weight)}</span>
            {units > 0 && <span><small>{doc.purchase_preview ? "Total previsto con gastos" : "Importe estimado antes de gastos"}</small>
              {integer.format(units)} acc. · {eur(doc.purchase_preview?.total_cents ?? markedNotional)}</span>}
          </div>
          <p className="manager-watch-reason">{reason ? REASONS[reason] ?? reason : "Pendiente de decisión de compra"}</p>
          <details><summary>Ver tesis de {row.symbol}</summary><DecisionThesis document={doc} analysis={row.analysis_id}/></details>
          {save(row)}
        </article>;
      })}</div>
    </> : <Empty>{runAt ? "La última revisión no dejó una orden de compra validada. La cola de investigación muestra el trabajo real pendiente y el mandato registra el capital todavía sin asignar." :
      "Los planes aparecerán después de la primera revisión del gestor."}</Empty>}
  </Panel>;
}
