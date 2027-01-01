import { useState } from "react";
import { date, eur, integer, num, pc } from "./api";
import { Empty, ErrorBox, Loading, Panel, useQuery } from "./components";
import { LineChart } from "./research";
import type { Deployment } from "./manager-activity";

type Balances={total_value_cents:number|null;cash_cents:number|null;holdings_cents:number|null;
  available_cash_cents:number|null;complete:boolean};
type Point=Balances & {date:string;nav_cents:number;cash_reference_cents:number|null};
type Benchmark={status:string;start?:string;end?:string;observations:number;portfolio_return:number|null;
  benchmark_return:number|null;excess_return:number|null;
  points:{date:string;portfolio_index:number;benchmark_index:number}[]};
type Report={status:string;through?:string;points:Point[];benchmark:Benchmark;
  current?:null|(Balances & {captured_at:string;oldest_quote:string|null;net_nav_cents:number|null;stale:string[];missing:string[]});
  basis?:{calendar:string;intervals:number;expected_intervals:number;observations:number;short_sample:boolean};
  metrics?:{latest_nav_cents:number;available_cash_cents:number|null;net_return:number|null;excess_cash_cents:number|null;
    volatility:number|null;max_drawdown:number|null;sharpe_zero:number|null;profitable_intervals:number|null;
    equity_weight:number|null;average_equity_weight:number|null};
  activity?:{buys:number;sells:number;net_deployed_cents:number;fees_cents:number}};

const euroAxis=(value:number)=>eur(value*100);

export function EquityOverview({onResults,revision}:{onResults:()=>void;revision?:string}){
  const [days,setDays]=useState(90);
  const [showCash,setShowCash]=useState(false);
  const query=useQuery<Report>(`/portfolio/performance?days=${days}`,30,revision);
  const current=query.data?.current;
  const history=(query.data?.points??[]).filter(point=>point.total_value_cents!=null);
  const values=history.map(point=>point.total_value_cents!/100);
  const cash=history.map(point=>point.cash_cents!/100);
  const labels=history.map(point=>point.date);
  if(current?.total_value_cents!=null && current.cash_cents!=null){
    values.push(current.total_value_cents/100);
    cash.push(current.cash_cents/100);
    labels.push(current.captured_at);
  }
  const [inspected,setInspected]=useState<number>();
  const point=Math.min(inspected??values.length-1,values.length-1);
  const trend=values.length>1 ? values.at(-1)!-values[0] : null;
  return <Panel title="Evolución del patrimonio" meta={<button className="text-link" onClick={onResults}>Ver rendimiento →</button>}>
    {query.error&&<ErrorBox error={query.error}/>}
    {!query.data&&!query.error ? <Loading/> : <div className="panel-body equity-overview">
      <div className="equity-header">
        <div className="portfolio-total"><span>{current?.complete ? "Patrimonio actual" : "Patrimonio indicativo"}</span>
          <strong>{eur(current?.total_value_cents)}</strong>
          <small>{current?.missing.length ? `Pendiente de valoración: ${current.missing.join(", ")}` : current?.stale.length
            ? `Incluye precios antiguos o de referencia: ${current.stale.join(", ")}` : "Efectivo más valoración de posiciones"}</small></div>
        <div className="equity-controls"><div role="group" aria-label="Periodo del gráfico">
          {[30,90,365].map(period=><button type="button" className={period===days?"selected":""} aria-pressed={period===days} key={period}
            onClick={()=>{setDays(period);setInspected(undefined);}}>{period===365?"1 año":`${period} días`}</button>)}
        </div><label><input type="checkbox" checked={showCash} onChange={event=>setShowCash(event.target.checked)}/> Mostrar efectivo</label></div>
      </div>
      <div className="equity-balances">
        <div><span>Efectivo disponible</span><strong>{eur(current?.available_cash_cents)}</strong></div>
        <div><span>Valor de las acciones</span><strong>{eur(current?.holdings_cents)}</strong></div>
        <div><span>Valor neto con ajustes</span><strong>{eur(current?.net_nav_cents)}</strong></div>
        <div><span>Cambio desde el primer dato del gráfico</span><strong className={trend==null?"":trend>=0?"positive":"negative"}>
          {trend!=null&&trend>0?"+":""}{trend==null?"—":eur(trend*100)}</strong></div>
      </div>
      {values.length>1 ? <>
        <LineChart values={values} other={showCash?cash:undefined} labels={labels} timeScale axisFormat={euroAxis}
          caption="Patrimonio observado en euros a lo largo del tiempo"/>
        <div className="equity-scrubber"><label>Consultar fecha<input type="range" min={0} max={values.length-1} value={point}
          onChange={event=>setInspected(Number(event.target.value))} aria-valuetext={date(labels[point])}/></label>
          <output>{date(labels[point])} · <strong>{eur(values[point]*100)}</strong>{showCash&&` · Efectivo ${eur(cash[point]*100)}`}</output></div>
        <p className="muted">{history.length} valoraciones diarias observadas{labels.length>history.length?" y la última valoración disponible":""}.</p>
      </> : <Empty>El gráfico aparecerá cuando haya dos valoraciones disponibles.</Empty>}
    </div>}
  </Panel>;
}

export function ManagerPerformance({deployment}:{deployment?:Deployment}){
  const [days,setDays]=useState(90);
  const [mode,setMode]=useState("balances");
  const query=useQuery<Report>(`/portfolio/performance?days=${days}`,60);
  const report=query.data;
  const comparison=mode==="reference" && report?.status!=="EXTERNAL_FLOWS";
  const points=(report?.points ?? []).filter(p=>comparison || p.total_value_cents!=null);
  const current=report?.current, benchmark=report?.benchmark;
  const aligned=benchmark?.points ?? [];
  const metrics=report?.metrics, basis=report?.basis, activity=report?.activity;
  return <Panel title="Evolución y rendimiento del mandato">
    <div className="panel-body">
      <div className="toolbar"><label>Periodo <select value={days} onChange={event=>setDays(Number(event.target.value))}>
        <option value={30}>30 días</option><option value={90}>90 días</option><option value={365}>365 días</option>
      </select></label><label>Comparación <select value={mode==="reference" && !comparison?"balances":mode} onChange={event=>setMode(event.target.value)}>
        <option value="balances">Patrimonio total y efectivo real</option>
        <option value="benchmark">Patrimonio frente a ACWI en EUR</option>
        <option value="reference" disabled={report?.status==="EXTERNAL_FLOWS"}>Cartera frente a efectivo al 0 %</option>
      </select></label></div>
      {current&&<>
        <dl className="metrics">
          <div><dt>Patrimonio total ahora</dt><dd>{eur(current.total_value_cents)}</dd><small>Efectivo + acciones a precio observado</small></div>
          <div><dt>Efectivo en cuenta</dt><dd>{eur(current.cash_cents)}</dd><small>{eur(current.available_cash_cents)} disponibles</small></div>
          <div><dt>Valor de las acciones</dt><dd>{eur(current.holdings_cents)}</dd></div>
          <div><dt>Valor neto con ajustes</dt><dd>{eur(current.net_nav_cents)}</dd><small>Incluye dividendos pendientes y reserva fiscal</small></div>
        </dl>
        {!current.complete&&<p className="muted">{current.missing.length>0
          ? `Falta una valoración utilizable para ${current.missing.join(", ")}.`
          : `Valoración indicativa. Últimas cotizaciones para ${current.stale.join(", ")}.`}</p>}
      </>}
      {query.error ? <ErrorBox error={query.error}/> : !report ? <Loading/> : !metrics || !basis || !activity ?
        <Empty>Aún faltan valoraciones diarias completas en este periodo.</Empty> : <>
          {report.status==="EXTERNAL_FLOWS" && <p className="muted">Hay movimientos de capital por conciliar. Solo se muestran saldos observados.</p>}
          <dl className="metrics">
            <div><dt>Resultado neto frente a efectivo al 0 %</dt><dd>{eur(metrics.excess_cash_cents)}</dd><small>{pc(metrics.net_return)} en el periodo</small></div>
            <div><dt>Patrimonio frente a ACWI en EUR</dt><dd>{benchmark?.excess_return!=null?`${num(benchmark.excess_return*100)} pp`:"—"}</dd>
              <small>{aligned.length>1?`Patrimonio ${pc(benchmark?.portfolio_return)} · ACWI ${pc(benchmark?.benchmark_return)}`:"Faltan datos comparables"}</small></div>
            <div><dt>Volatilidad anualizada</dt><dd>{pc(metrics.volatility)}</dd><small>{basis.intervals} intervalos válidos de {basis.expected_intervals}</small></div>
            <div><dt>Caída máxima observada</dt><dd>{pc(metrics.max_drawdown)}</dd></div>
            <div><dt>Sharpe frente a efectivo</dt><dd>{num(metrics.sharpe_zero)}</dd><small>Desde 21 intervalos válidos</small></div>
            <div><dt>Exposición a acciones</dt><dd>{pc(metrics.equity_weight)}</dd><small>{pc(metrics.average_equity_weight)} de media</small></div>
            <div><dt>Intervalos positivos</dt><dd>{pc(metrics.profitable_intervals)}</dd></div>
            <div><dt>Compras y ventas</dt><dd>{integer.format(activity.buys)} / {integer.format(activity.sells)}</dd><small>{eur(activity.fees_cents)} en comisiones</small></div>
            <div><dt>Compras menos ventas</dt><dd>{eur(activity.net_deployed_cents)}</dd><small>Incluye los gastos registrados</small></div>
            {deployment?.target_cash_cents!=null&&<div><dt>Despliegue actual del mandato</dt>
              <dd>{eur(deployment.net_deployed_cents)}</dd><small>Objetivo {eur(deployment.target_cash_cents)}</small></div>}
          </dl>
          {mode==="benchmark" ? aligned.length>1 ? <>
            <LineChart values={aligned.map(p=>p.portfolio_index)} other={aligned.map(p=>p.benchmark_index)}
              labels={aligned.map(p=>p.date)} caption="Patrimonio frente al ETF ACWI en euros, base 100"/>
            <p className="muted"><span className="performance-nav">━ Patrimonio total</span> · <span className="performance-cash">━ ACWI en EUR</span>
              {" · "}{aligned.length} fechas comunes del {date(benchmark?.start)} al {date(benchmark?.end)} · Base 100</p>
          </> : <Empty>{report.status==="EXTERNAL_FLOWS"?"La comparación requiere conciliar los movimientos de capital.":"Se necesitan al menos dos fechas con valoración completa y cierre de ACWI."}</Empty>
          : points.length>0 ? <>
            <LineChart values={points.map(p=>(comparison?p.nav_cents:p.total_value_cents!)/100)}
              other={points.map(p=>(comparison?p.cash_reference_cents!:p.cash_cents!)/100)}
              labels={points.map(p=>p.date)} axisFormat={euroAxis}
              caption={comparison?"Valor neto frente a mantener el capital en efectivo":"Patrimonio total y efectivo en cuenta, en euros"}/>
            <p className="muted"><span className="performance-nav">━ {comparison?"Valor neto":"Patrimonio total"}</span>
              {" · "}<span className="performance-cash">━ {comparison?"Efectivo al 0 %":"Efectivo en cuenta"}</span></p>
          </> : <Empty>Aún faltan valoraciones con efectivo y acciones desglosados.</Empty>}
          <p className="muted">{basis.observations} valoraciones completas hasta {date(report.through)}.
            {basis.short_sample&&" Muestra corta."} Los saltos sin valoración quedan fuera de la volatilidad.</p>
          <details><summary>Cómo se calcula</summary><p>El patrimonio suma efectivo y acciones valoradas a mercado. La referencia de efectivo al 0 % parte del primer valor neto del periodo.
            La volatilidad usa el valor neto en pares de sesiones consecutivas según {basis.calendar==="WEEKDAYS"?"días laborables":"el calendario observado de "+basis.calendar}.
            Cada punto usa la última valoración completa de un día terminado. ACWI usa cierres ajustados del ETF iShares MSCI ACWI convertidos a EUR y solo se compara en fechas comunes.</p></details>
        </>}
    </div>
  </Panel>;
}
