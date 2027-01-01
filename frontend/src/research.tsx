import { useEffect, useRef, useState, type FormEvent } from "react";
import { BarChart3, Download, FileCheck2, Plus, ShieldCheck } from "lucide-react";
import { api, compact, date, follow, num, pc, valuationGap, type Job, type Snapshot, type Summary } from "./api";
import { Badge, Empty, ErrorBox, Loading, PageHead, Panel, ReportDownload, ResearchTable, SearchField, useQuery } from "./components";
import { ModelPanel, type Outputs } from "./hub-engines";
import { ValuationReview, MacroPanel } from "./valuation-review";
import { MacroContext } from "./macro-context";

const concepts: Record<string, string> = {
  revenue:"Ingresos", ebit:"Resultado operativo", cfo:"Flujo de explotación", net_income:"Beneficio neto",
  capex:"Inversión en inmovilizado", cash:"Efectivo", debt:"Deuda", common_equity:"Patrimonio común",
  free_cash_flow:"Flujo tras capex", operating_margin:"Margen operativo", fcf_conversion:"Conversión FCF / beneficio (5 años)",
  roiic_5y:"ROIIC a 5 años", price_earnings:"PER", roiic_3y:"ROIIC a 3 años", market_cap_eur:"Capitalización en EUR",
  annualized_volatility:"Volatilidad anualizada", max_drawdown:"Caída máxima", expected_shortfall:"Pérdida esperada de cola",
  assets:"Activos", equity:"Patrimonio consolidado", liabilities:"Pasivos",
};
const concept = (name: string) => concepts[name] || name.replaceAll("_"," ");
const assumptionText = (value:unknown):string => {
  if (value == null) return "—";
  if (typeof value === "number") return num(value);
  if (typeof value === "boolean") return value ? "Sí" : "No";
  if (typeof value === "string") return value;
  if (Array.isArray(value)) return value.map(assumptionText).join(" · ");
  if (typeof value === "object") return Object.entries(value).map(([key,item])=>concept(key)+": "+assumptionText(item)).join(" · ");
  return String(value);
};
export function LineChart({ values, other, labels, caption, axisFormat=num, timeScale=false }: {
  values:number[];other?:number[];labels:string[];caption:string;axisFormat?:(value:number)=>string;timeScale?:boolean }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const element = canvas.current!;
    const chart = element.getContext("2d");
    if (!chart || values.length < 2) return;
    const draw = () => {
      const width = element.clientWidth, height = element.clientHeight, pixel = Math.min(devicePixelRatio || 1, 2);
      if (width < 90) return;
      element.width = width*pixel; element.height = height*pixel;
      chart.setTransform(pixel,0,0,pixel,0,0);
      const all = other ? values.concat(other) : values;
      const low = Math.min(...all), high = Math.max(...all), spread = high-low || 1;
      chart.font = "12px system-ui";
      const left = Math.max(49,chart.measureText(axisFormat(low)).width+10,chart.measureText(axisFormat(high)).width+10);
      const top = 15, right = 14, bottom = 30, drawH = height-top-bottom, drawW = width-left-right;
      const y = (p:number) => top + drawH - (p-low)/spread*drawH;
      const times=timeScale ? labels.map(label=>Date.parse(label)) : [];
      const elapsed=times.length ? times.at(-1)!-times[0] : 0;
      const x = (i:number) => left + (elapsed>0 ? (times[i]-times[0])/elapsed : i/(values.length-1))*drawW;
      chart.lineWidth = 1;
      for (let k=0;k<5;k++) {
        const value = low+spread*k/4, row = y(value);
        chart.strokeStyle="#243248"; chart.beginPath(); chart.moveTo(left,row); chart.lineTo(width-right,row); chart.stroke();
        chart.fillStyle="#a0adc0"; chart.fillText(axisFormat(value),1,row+4);
      }
      for (let k=0;k<3;k++) {
        const index=Math.round((values.length-1)*k/2);
        const label=elapsed>0 ? new Intl.DateTimeFormat("es-ES",{day:"numeric",month:"short",
          timeZone:"UTC"}).format(times[0]+elapsed*k/2) : labels[index]?.slice(0,10) || "";
        const column=elapsed>0 ? left+drawW*k/2 : x(index);
        chart.fillStyle="#a0adc0";
        chart.fillText(label, Math.min(width-chart.measureText(label).width-4,Math.max(left,column-22)),height-6);
      }
      const line = (set:number[]) => set.forEach((price,i) => i===0 ? chart.moveTo(x(i),y(price)) : chart.lineTo(x(i),y(price)));
      const gradient=chart.createLinearGradient(0,top,0,height-bottom);
      gradient.addColorStop(0,"#52e4c336"); gradient.addColorStop(1,"#52e4c300");
      chart.beginPath(); line(values); chart.lineTo(x(values.length-1),height-bottom); chart.lineTo(left,height-bottom); chart.closePath();
      chart.fillStyle=gradient; chart.fill(); chart.beginPath(); line(values); chart.strokeStyle="#57e3bb"; chart.lineWidth=2; chart.stroke();
      if (other) { chart.beginPath(); line(other); chart.strokeStyle="#9f93fa"; chart.lineWidth=1.4; chart.stroke(); }
      if (timeScale) {
        chart.beginPath();chart.arc(x(values.length-1),y(values.at(-1)!),3.5,0,Math.PI*2);
        chart.fillStyle="#57e3bb";chart.fill();
      }
    };
    draw();
    const viewport = new ResizeObserver(draw);
    viewport.observe(element);
    return () => viewport.disconnect();
  }, [values, other, labels, axisFormat,timeScale]);
  return values.length < 2 ? <Empty>El histórico disponible es insuficiente para el gráfico.</Empty> :
    <canvas ref={canvas} className="chart" role="img" aria-label={caption} />;
}

type PriceStudy={id:string;symbol:string;name:string;as_of:string;reason:string;net_ev:number;stress:number};

function StudyLibrary() {
  const [mode,setMode]=useState("Últimas valoraciones");
  const [q,setQ]=useState("");
  const [offset,setOffset]=useState(0);
  const prices=mode==="Solo precios";
  const pageSize=20;
  const params=new URLSearchParams({q,limit:String(pageSize+1),offset:String(offset)});
  const reports=useQuery<Summary[]>(prices?null:"/research?current_only="+(mode==="Últimas valoraciones")+"&"+params,30);
  const partial=useQuery<PriceStudy[]>(prices?"/price-studies?"+params:null,30);
  const result=prices?partial:reports;
  const count=result.data?.length??0;
  return <Panel title="Informes y descargas">
    <div className="toolbar">
      <SearchField value={q} onChange={value=>{setQ(value.slice(0,80));setOffset(0);}}/>
      {offset>0&&<button className="button secondary small" onClick={()=>setOffset(offset-pageSize)}>Anterior</button>}
      {count>0&&<span className="quiet">{offset+1}–{offset+Math.min(count,pageSize)}</span>}
      {count>pageSize&&<button className="button secondary small" onClick={()=>setOffset(offset+pageSize)}>Siguiente</button>}
    </div>
    <div className="tabs">{["Últimas valoraciones","Historial completo","Solo precios"].map(label=>
      <button key={label} aria-pressed={mode===label} className={mode===label?"selected":""}
        onClick={()=>{setMode(label);setOffset(0);}}>{label}</button>)}</div>
    {result.error&&<ErrorBox error={result.error}/>}
    {!result.data&&!result.error&&<Loading/>}
    {!prices&&reports.data&&<ResearchTable rows={reports.data.slice(0,pageSize)}/>}
    {prices&&partial.data&&(count===0?<Empty>No hay estudios de precios para esta búsqueda.</Empty>:
      <div className="table-scroll"><table><thead><tr><th>Instrumento</th><th>Informe</th><th>Fecha</th><th>Retorno neto · 63 sesiones</th><th>Estrés</th><th>Por qué falta la valoración</th></tr></thead>
      <tbody>{partial.data.slice(0,pageSize).map(row=><tr key={row.id}><td><a className="instrument" href={"#motores/"+row.id}><strong>{row.symbol}</strong><small>{row.name}</small></a></td>
        <td><ReportDownload partial id={row.id} symbol={row.symbol}/></td><td>{date(row.as_of)}</td><td>{pc(row.net_ev)}</td><td>{pc(row.stress)}</td>
        <td style={{whiteSpace:"normal",minWidth:230}}>{row.reason}</td></tr>)}</tbody></table></div>)}
  </Panel>;
}

export function ResearchPage({ initial,resume }: { initial:string;resume?:string }) {
  const [partial,setPartial] = useState<(Outputs & {symbol:string;reason:string;synthesis:{net_ev:number;conservative_ev:number}})>();
  const [symbol,setSymbol] = useState(initial);
  const [rate,setRate] = useState("9.5");
  const [discountMode,setDiscountMode] = useState("AUTO");
  const [growth,setGrowth] = useState("2.5");
  const [years,setYears] = useState("7");
  const [job,setJob] = useState<Job>();
  const [error,setError] = useState("");
  const [pending,setPending] = useState(false);
  const active = useRef<AbortController | undefined>(undefined);
  useEffect(() => () => active.current?.abort(),[]);
  async function run(selected:string,existing?:string) {
    setError(""); setPending(true); setPartial(undefined); setJob(undefined);
    active.current?.abort();
    const controller = new AbortController(); active.current = controller;
    try {
      let id=existing;
      if(!id) {
        const progress = await api<Job>("/research",{symbol:selected,discount_mode:discountMode,discount_rate:discountMode==="AUTO"?0.095:Number(rate)/100,terminal_growth:Number(growth)/100,years:Number(years)},controller.signal);
        if(controller.signal.aborted) return;
        id=progress.id;
        setJob(progress);
        window.history.replaceState(null,"","#investigacion/trabajo/"+id);
      }
      const done = await follow(encodeURIComponent(id),j=>{
        setJob(j);
        if(existing && j.payload?.symbol) setSymbol(j.payload.symbol);
      },controller.signal);
      if(controller.signal.aborted) return;
      if(done.status==="PRICE_ONLY") setPartial(done as NonNullable<typeof partial>);
      else if(done.analysis_id) window.location.hash = "#investigacion/" + done.analysis_id;
      else setError(String(done.reason||"El trabajo terminó sin un informe verificable."));
    } catch (e) { if ((e as Error).name !== "AbortError") setError((e as Error).message); }
    finally { if (!controller.signal.aborted) setPending(false); }
  }
  useEffect(() => { if (initial || resume) void run(initial,resume); },[initial,resume]);
  return <>
    <PageHead title="Investigación" subtitle="Financial Hub MCP · Acciones primarias. Revisa las hipótesis, el EV y las simulaciones en el PDF." />
    <Panel title="Nuevo análisis" meta={<BarChart3 size={18} className="muted" />}>
      <form className="research-form" onSubmit={(event:FormEvent)=>{event.preventDefault();void run(symbol);}}>
        <label>Ticker primario<input value={symbol} onChange={e => setSymbol(e.target.value.toUpperCase())} required maxLength={25} placeholder="AAPL" /></label>
        <label>Descuento<select value={discountMode} onChange={e => setDiscountMode(e.target.value)}><option value="AUTO">Curva MCP · beta supuesta de 1</option><option value="SCENARIO">Tasa de escenario manual</option></select></label>
        {discountMode === "SCENARIO" && <label>Tasa (%)<input type="number" step=".1" min="2" max="50" value={rate} onChange={e => setRate(e.target.value)} required /></label>}
        <label>Crecimiento terminal (%)<input type="number" step=".1" min="-5" max="6" value={growth} onChange={e => setGrowth(e.target.value)} required /></label>
        <label>Horizonte (años)<input type="number" min="3" max="15" value={years} onChange={e => setYears(e.target.value)} required /></label>
        <button className="button primary" disabled={pending}><Plus size={17} /> Analizar</button>
      </form>
      {job && pending && <div className="inline-status" role="status"><Badge state={job.state} />
        {job.payload?.symbol} · {job.error || (job.state==="QUEUED"?"Esperando un motor disponible":"El análisis puede tardar varios minutos")}
        {job.state==="RETRY" && job.due_at && " · Próximo intento "+date(job.due_at)}
        {" · "}Puedes recargar esta página sin repetir el trabajo.</div>}
      {error && <ErrorBox error={error} />}
    </Panel>
    {partial&&<><Panel title={partial.symbol+" · Solo análisis de precios"}><div className="panel-body">
      {job && <ReportDownload id={job.id} symbol={partial.symbol} partial/>}
      <p>EV neto a 63 sesiones {pc(partial.synthesis.net_ev)} · Bajo estrés {pc(partial.synthesis.conservative_ev)}</p>
      <p className="muted">Sin valoración ni entrada en cartera. {partial.reason}</p></div></Panel>
      {partial.macro&&<MacroPanel macro={partial.macro}/>}<ModelPanel data={partial} symbol={partial.symbol}/></>}
    <StudyLibrary/>
  </>;
}

export function SnapshotPage({ id }: { id:string }) {
  const result = useQuery<Snapshot & Outputs>("/research/"+id);
  const controls = useQuery<{security_blocked:boolean;stored_version:string;current_version:string;
    revaluation?:{price:number;upside:number;bear:number;bull:number;periods:number}|null}>("/research/"+id+"/current-controls");
  const [tab,setTab] = useState("Resumen");
  const [evidenceState,setEvidenceState] = useState("");
  const [evidencePending,setEvidencePending] = useState(false);
  const evidenceRequest=useRef<AbortController | undefined>(undefined);
  useEffect(()=>()=>evidenceRequest.current?.abort(),[id]);
  async function refreshEvidence() {
    evidenceRequest.current?.abort();
    const controller=new AbortController();evidenceRequest.current=controller;
    setEvidencePending(true);setEvidenceState("");
    try {
      const queued=await api<Job>("/research/"+id+"/evidence",{},controller.signal);
      const updated=await follow(queued.id,()=>{},controller.signal);
      if(updated.analysis_id) window.location.hash="#investigacion/"+updated.analysis_id;
      else setEvidenceState(String(updated.reason||"Sin nuevo informe verificable."));
    } catch(e) {if((e as Error).name!=="AbortError")setEvidenceState((e as Error).message);}
    finally {if(!controller.signal.aborted)setEvidencePending(false);}
  }
  const data = result.data;
  if (!data) return result.error ? <ErrorBox error={result.error} /> : <Loading />;
  const v = data.valuation;
  return <>
    <PageHead title={data.symbol+" · "+data.name} subtitle={[data.sector,date(data.as_of)].filter(Boolean).join(" · ")}
      action={<a className="button secondary" href="#investigacion">Volver a investigación</a>} />
    <div className="snapshot-toolbar"><Badge state={v.status} /><span className="quiet">Snapshot {data.id.slice(0,8)}</span>
      <span className="spacer" />{["json","xlsx"].map(kind => <a key={kind} download className="button secondary small" href={`/api/research/${id}/download/${kind}`}><Download size={15} /> {kind.toUpperCase()}</a>)}
      <ReportDownload id={id} symbol={data.symbol}/></div>
    {v.reason && <ErrorBox error={v.reason} />}
    {data.pre_delivery_audit && <Panel title="Financial Hub MCP · Revisión matemática aprobada">
      <div className="panel-body"><p>EV neto a {data.pre_delivery_audit.agent_synthesis.horizon_sessions} sesiones <strong>{pc(data.pre_delivery_audit.agent_synthesis.net_ev)}</strong>
      {" · "}EV bajo estrés <strong>{pc(data.pre_delivery_audit.agent_synthesis.conservative_ev)}</strong></p>
      <p className="muted">Estimaciones en moneda local. El PDF incluye el detalle de los modelos y las simulaciones en calculos.json. La cartera es simulada. Sin órdenes reales.</p></div>
    </Panel>}
    {controls.data?.security_blocked && <ErrorBox error="Revisión actual: este derecho cotizado no permite aplicar directamente la valoración de acciones ordinarias. Las compras automáticas están bloqueadas. El análisis original se conserva como documento histórico."/>}
    {controls.data && controls.data.stored_version !== controls.data.current_version && <p className="muted">Análisis histórico conservado. Las nuevas compras requieren una revisión con la versión vigente.</p>}
    {controls.data?.revaluation && <Panel title="Valoración revisada con los datos del informe"><div className="panel-body">
      <p>En la fecha del informe el mercado cotizaba a <strong>{num(Number(data.quote?.price))} {data.reporting_currency}</strong>.
        El caso base pasa de {num(v.price)} a <strong>{num(controls.data.revaluation.price)} {data.reporting_currency}</strong> ({valuationGap(controls.data.revaluation.upside)}).</p>
      <p>Escenario bajista {num(controls.data.revaluation.bear)} · Alcista {num(controls.data.revaluation.bull)} {data.reporting_currency}.
        {controls.data.revaluation.periods ? " El cálculo incorpora "+controls.data.revaluation.periods+" ejercicios de consenso." : " El cálculo usa las cuentas históricas."}</p>
      <small>Los apartados siguientes y las descargas corresponden al informe original.</small>
    </div></Panel>}
    {data.warnings.map((warning,i) => <div className="inline-status" key={i}>{warning}</div>)}
    <div className="tabs">{["Resumen","Análisis quant","Estados anuales","Empresa y dirección","Sector y activos","Integridad","Procedencia","Supuestos"].map(name => <button key={name} onClick={() => setTab(name)} className={name===tab ? "selected" : ""}>{name}</button>)}</div>
    {tab==="Resumen" && <>
      {data.thesis&&<ValuationReview key={data.id} data={data}/>}
      {(data.neural_validation||data.external_engines)&&<ModelPanel data={data} symbol={data.symbol}/>}
      {data.macro_geography&&<Panel title="Contexto económico"><div className="panel-body"><MacroContext context={data.macro_geography}/></div></Panel>}
      {data.investment_memo&&<Panel title="Memoria de inversión y plan de contraste"><div className="panel-body">
        {data.investment_memo.narrative.map((p,i)=><p key={i}>{p}</p>)}
        <button className="button secondary small" disabled={evidencePending} onClick={()=>void refreshEvidence()}>{evidencePending?"Consultando fuentes primarias…":"Buscar evidencia actualizada"}</button>
        {evidenceState&&<p role="status" className="quiet">{evidenceState}</p>}
        <details><summary>Tesis y objeciones documentadas</summary>{[...data.investment_memo.supporting_arguments,...data.investment_memo.challenging_arguments].map(a=><p key={a.id}><strong>{a.title}: {a.observed_text||num(a.observed)}</strong><small className="cell-sub">{a.period_label} · {a.implication}</small></p>)}</details>
        <details><summary>Datos que faltan y fuentes que consultar</summary>{data.investment_memo.data_requests.map(r=><p key={r.code}><strong>{r.blocks?"Bloqueante · ":""}{r.question}</strong><small className="cell-sub">{r.preferred_source}</small></p>)}</details>
        {!!data.primary_evidence?.documents.length&&<details><summary>Documentos primarios leídos de forma acotada</summary>{data.primary_evidence.documents.map(d=><p key={d.id}><a className="text-link" href={d.url} target="_blank" rel="noreferrer">Documento de origen</a><small className="cell-sub">Obtenido: {date(d.retrieved_at)} · {d.topic_mentions.join(", ")}</small></p>)}</details>}
      </div></Panel>}
      <div className="dashboard-grid">
        <Panel title="Precio histórico" meta={data.quote && <span className="quiet">{data.quote.currency} · {data.quote.provider}</span>}>
          <div className="panel-body"><LineChart values={data.sparkline.map(x=>x.close)} labels={data.sparkline.map(x=>x.date)} caption={"Evolución del precio de "+data.symbol} /></div>
        </Panel>
        <Panel title="Valoración" meta={<FileCheck2 size={18} className="muted" />}>
          <div className="panel-body"><dl className="list-metrics">
            <div><dt>Precio observado</dt><dd>{data.quote ? `${num(Number(data.quote.price))} ${data.quote.currency}` : "—"}</dd></div>
            <div><dt>Fecha de cotización</dt><dd>{date(data.quote?.observed_at)}</dd></div>
            <div><dt>Valor estimado por el modelo</dt><dd>{num(v.price)} {data.reporting_currency}</dd></div>
            {v.price!=null && v.price<=0
              ? <div><dt>Valor residual no positivo</dt><dd>Sin objetivo de precio</dd></div>
              : <div><dt>Potencial del modelo</dt><dd className={(v.upside ?? 0)>0 ? "positive" : ""}>{pc(v.upside)}</dd></div>}
            <div><dt>Método</dt><dd>{v.method || "—"}</dd></div>
            <div><dt>Indicadores disponibles</dt><dd>{pc(data.controls.coverage)}</dd></div>
          </dl><p className="quiet">La cobertura mide disponibilidad de indicadores compatibles con el modelo, no precisión ni confianza. Potencial = valor / precio comparable − 1. El descuento usa supuestos explícitos, manuales o estimados por empresa y divisa.</p>
          {data.quote && data.quote.currency!==data.reporting_currency && <p className="quiet">El precio cotiza en {data.quote.currency}; el modelo está en {data.reporting_currency}. El potencial utiliza el precio convertido a la moneda del modelo.</p>}</div>
        </Panel>
      </div>
      {v.scenarios && Object.keys(v.scenarios).length>0 && <Panel title="Escenarios de valoración">
        <div className="panel-body scenario-grid">{Object.entries(v.scenarios).map(([k,s]) => <div key={k}><small>{k}</small><strong>{num(s.price)} {data.reporting_currency}</strong><span>{s.terminal_share!=null ? `${pc(s.terminal_share)} del valor empresa procede del terminal descontado` : "Peso terminal no aplicable"}</span></div>)}</div>
        {v.scenarios.BASE && v.scenarios.ALCISTA && v.scenarios.BAJISTA &&
          (v.scenarios.ALCISTA.price<v.scenarios.BASE.price || v.scenarios.BAJISTA.price>v.scenarios.BASE.price) &&
          <div className="inline-status">Los escenarios están invertidos. El crecimiento puede exigir más reinversión de la que genera el negocio. Si el flujo terminal es negativo, bajar la tasa de descuento aumenta el peso de las pérdidas.</div>}
        <p className="panel-body quiet">Los nombres describen los supuestos de cada escenario. El escenario ajustado utiliza hipótesis más prudentes de crecimiento, margen y descuento.</p>
      </Panel>}
      {data.shadow_analysis?.status === "AVAILABLE" && <Panel title="Comparación matemática sin órdenes">
        <div className="panel-body"><dl className="metrics">
          <div><dt>Modelo operativo</dt><dd>{num(data.shadow_analysis.production_price)} {data.reporting_currency}</dd></div>
          <div><dt>ROIC convergiendo a WACC</dt><dd>{num(data.shadow_analysis.roic_fade_price)} {data.reporting_currency}</dd></div>
          <div><dt>Estrés conjunto de crecimiento, margen y descuento</dt><dd>{num(data.shadow_analysis.joint_stress_price)} {data.reporting_currency}</dd></div>
        </dl>
        {data.shadow_analysis.uncertainty ? <p>P10 / P50 / P90 del modelo de comparación: {[data.shadow_analysis.uncertainty.p10,data.shadow_analysis.uncertainty.p50,data.shadow_analysis.uncertainty.p90].map(num).join(" / ")} {data.reporting_currency}.</p> :
          <p className="muted">Historial insuficiente para estimar la distribución de comparación: se requieren al menos seis cambios anuales comparables.</p>}
        <p className="muted">El retorno del capital converge al coste de capital. Las perturbaciones de crecimiento y margen incorporan historia de la empresa cuando es suficiente. Son supuestos pendientes de validación futura; no cambian las órdenes ni el valor del modelo operativo.</p></div>
      </Panel>}
      <div className="dashboard-grid equal">
        <Panel title="Métricas financieras" meta={<small>Ejercicio cerrado · {date(data.annual[0]?.period_end)}</small>}><div className="panel-body"><dl className="metrics">{(v.method === "RESIDUAL_INCOME" ? ["market_cap_eur","net_income","roe","net_margin","price_book","price_earnings"] : ["market_cap_eur","free_cash_flow","operating_margin","fcf_conversion","roiic_5y","price_earnings"]).map(key => {
          const value = data.metrics[key];
          return <div key={key}><dt>{concept(key)}</dt><dd>{key.includes("margin") || key.startsWith("roiic") || key==="roe" || key==="fcf_conversion" ? pc(value) : value==null ? "—" : Math.abs(value)>10000 ? compact.format(value) : num(value)}</dd></div>;
        })}</dl>
          <p className="quiet">El PER divide la capitalización al precio observado entre el beneficio del último ejercicio cerrado. En el buscador, Financial Hub puede usar los últimos doce meses (TTM) con un cierre más reciente.</p>
          {v.method==="FCFF"&&data.metrics.roic!=null&&<details><summary>Cómo se calcula el ROIC · {pc(data.metrics.roic)}</summary>
            <p>Resultado operativo después de impuestos dividido entre el capital invertido medio de dos cierres. El capital incluye patrimonio y deuda, menos caja e inversiones financieras a corto plazo.</p>
            {data.annual[0]?.values.provider_roic!=null&&<p>ROIC anual publicado por Financial Hub · {pc(data.annual[0].values.provider_roic)}. El proveedor puede usar otra definición de capital o de resultado.</p>}
          </details>}
        </div></Panel>
        <Panel title="Riesgo histórico"><div className="panel-body"><dl className="metrics">{["annualized_volatility","max_drawdown","var","expected_shortfall"].map(key => <div key={key}><dt>{concept(key)}</dt><dd>{pc(data.risks[key] as number)}</dd></div>)}</dl></div></Panel>
      </div>
      {v.uncertainty && <Panel title="Incertidumbre de los supuestos"><div className="panel-body"><dl className="metrics">
        <div><dt>P10 / P50 / P90</dt><dd>{[v.uncertainty.p10,v.uncertainty.p50,v.uncertainty.p90].map(num).join(" / ")} {data.reporting_currency}</dd></div>
        <div><dt>Anchura económica P10–P90 / referencia</dt><dd>{pc(v.uncertainty.relative_interval_width)}</dd></div>
        <div><dt>Variación numérica entre submuestras</dt><dd>{pc(v.uncertainty.numerical_median_dispersion)}</dd></div>
      </dl><p className="quiet">La anchura describe los supuestos económicos. La estabilidad numérica solo mide la repetibilidad del cálculo; no acredita precisión ni probabilidades del mercado.</p></div></Panel>}
    </>}
    {tab==="Análisis quant" && <>
      {data.quant_diagnostics?.status==="AVAILABLE" && <Panel title="Valoración inversa y resistencia a los supuestos"><div className="panel-body"><dl className="metrics">
        <div><dt>Crecimiento inicial asumido</dt><dd>{pc(data.quant_diagnostics.assumed_growth)}</dd></div>
        <div><dt>Crecimiento compatible con el precio</dt><dd>{data.quant_diagnostics.inverse_status==="ONE_ROOT_FOUND" ? pc(data.quant_diagnostics.implied_growth) : data.quant_diagnostics.inverse_status==="MULTIPLE_ROOTS" ? "Varias soluciones encontradas" : "Sin raíz acotada"}</dd></div>
        <div><dt>Potencial con ROIC convergiendo a WACC</dt><dd>{valuationGap(data.quant_diagnostics.roic_fade_upside)}</dd></div>
        <div><dt>Potencial en estrés conjunto</dt><dd>{valuationGap(data.quant_diagnostics.joint_stress_upside)}</dd></div></dl>
        <p className="muted">La valoración inversa explora 75 tasas de crecimiento inicial con los demás supuestos del modelo. El resultado depende del intervalo explorado.</p>
        <div className="table-scroll"><table><thead><tr><th>Tasa de descuento</th><th>Valor por acción · {data.quant_diagnostics.currency}</th><th>Potencial del escenario</th></tr></thead><tbody>
          {data.quant_diagnostics.discount_sensitivity?.map(r=><tr key={r.discount_rate}><td>{pc(r.discount_rate)}</td><td>{r.price==null ? "Fuera de dominio" : num(r.price)}</td><td>{valuationGap(r.upside)}</td></tr>)}</tbody></table></div>
        <p className="muted">Diagnósticos de supuestos. Se guardan con el nuevo análisis y no modifican las órdenes ni los informes anteriores.</p>
      </div></Panel>}
      {data.quant_diagnostics?.status!=="AVAILABLE" && <Empty>Este diagnóstico requiere un análisis nuevo con FCFF completo y datos compatibles. Los informes históricos se conservan.</Empty>}
    </>}
    {tab==="Estados anuales" && <Panel title="Periodos fiscales">
      {!data.annual.length ? <Empty>Las fuentes consultadas no devolvieron estados compatibles.</Empty> : <div className="table-scroll"><table><thead><tr><th>Cierre</th><th>Publicación</th><th>Moneda</th><th>Ingresos</th><th>EBIT</th><th>Beneficio</th><th>Balance</th></tr></thead><tbody>
        {data.annual.map(year => <tr key={year.period_end}><td>{date(year.period_end)}</td><td>{date(year.published_on)}</td><td>{year.currency}</td>
          {["revenue","ebit","net_income"].map(k => <td key={k}>{year.values[k] == null ? "—" : compact.format(year.values[k])}</td>)}<td><Badge state={year.balance} /></td></tr>)}
      </tbody></table></div>}
    </Panel>}
    {tab==="Procedencia" && <Panel title="Evidencias" meta={<ShieldCheck size={18} className="muted" />}>
      <div className="panel-body sources">{data.quote && <a href={data.quote.source} target="_blank" rel="noreferrer">Cotización · {data.quote.provider}</a>}
        {data.issuer && <a href={data.issuer.source} target="_blank" rel="noreferrer">Identidad legal · {data.issuer.lei}</a>}
        {data.controls.conflicting_fields.length>0 && <ErrorBox error={"Discrepancias: "+data.controls.conflicting_fields.map(concept).join(", ")} />}
        {data.annual.map((year,index) => <details key={year.period_end} open={index===0}><summary>{date(year.period_end)} · {Object.keys(year.observations).length} observaciones</summary>
          <ul>{Object.entries(year.observations).map(([k,f]) => <li key={k}><span>{concept(k)}</span>
            <span>{f.unit==="fraction"?pc(f.value):f.unit==="number"&&k!=="shares_outstanding"?num(f.value)+" ×":
              compact.format(f.value)+" "+(k==="shares_outstanding"?"acciones":f.currency??year.currency)}</span>
            {/^https?:\/\//i.test(f.source)?<a href={f.source} target="_blank" rel="noreferrer">{f.tag}</a>:<span>Financial Hub · {f.tag}</span>}
            <small>{f.published_on ? date(f.published_on) : "Publicación sin fecha"}</small></li>)}</ul></details>)}
      </div>
    </Panel>}
    {tab==="Empresa y dirección" && <>
      <Panel title="Perfil empresarial"><div className="panel-body"><dl className="metrics">
        {Object.entries({"Sector":data.company?.sector,"Industria":data.company?.industry,"Sede":data.company?.country,
          "Empleados":data.company?.employees}).map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v ?? "—"}</dd></div>)}
      </dl>{data.company?.source && <p><a className="text-link" href={data.company.source} target="_blank" rel="noreferrer">Ver perfil publicado</a></p>}</div></Panel>
      <Panel title="Directivos publicados">{data.company?.officers.length ? <div className="table-scroll"><table><thead><tr>
        <th>Nombre</th><th>Cargo</th><th>Ejercicio de remuneración</th></tr></thead><tbody>
        {data.company.officers.map((row,i)=><tr key={i}><td>{row.name}</td><td>{row.role}</td><td>{row.fiscal_year ?? "—"}</td></tr>)}
        </tbody></table></div> : <Empty>Sin directivos documentados en el perfil disponible.</Empty>}</Panel>
    </>}
    {tab==="Sector y activos" && <>
      {data.peer_context && <Panel title="Comparación con empresas del sector"><div className="panel-body">
        <p>{data.peer_context.peer_issuers} emisores comparables observados · {date(data.peer_context.available_at)}</p>
        {data.peer_context.status === "AVAILABLE" ? <dl className="metrics">{Object.entries(data.peer_context.metrics).map(([name,item])=>
          <div key={name}><dt>{concept(name)}</dt><dd>Percentil {num(item.percentile*100)}</dd><small>{item.observations} emisores para esta métrica</small></div>)}</dl> :
          <Empty>Se necesitan al menos ocho emisores con datos compatibles por métrica. La ausencia de comparables no se convierte en una señal favorable.</Empty>}
        <p className="muted">Las cotizaciones del mismo emisor cuentan una sola vez. La comparación de calidad ayuda a ordenar las candidatas; no representa precisión, rentabilidad esperada ni probabilidad de éxito.</p>
      </div></Panel>}
      <Panel title={data.research_scope?.sector_label || "Especialización pendiente"}><div className="panel-body">
        {data.research_scope ? <><p className="quiet">{data.research_scope.knowledge_status}</p><dl className="metrics">
          {Object.entries({"Activo":data.research_scope.asset_label,"Conductores":data.research_scope.drivers,"Evidencia necesaria":data.research_scope.evidence,
            "Modelo sectorial":data.research_scope.model,"Método por activo":data.research_scope.asset_method}).map(([k,value])=><div key={k}><dt>{k}</dt><dd>{value}</dd></div>)}
        </dl></> : <p>Genera un nuevo análisis para obtener clasificación y fuentes ampliadas. El PDF añade el marco sectorial a los análisis anteriores.</p>}
      </div></Panel>
      {data.biomedical && <Panel title="Farma: biología y ensayos"><div className="panel-body"><p>{data.biomedical.scope}</p>
        {data.biomedical.trials.map(r=><p key={r.nct}><a className="text-link" href={r.source} target="_blank" rel="noreferrer">{r.nct}</a> · {r.phases.join(", ")} · {r.status}<br/>{r.title}</p>)}
        {data.biomedical.labels.map((r,i)=><details key={i}><summary>{(r.brand.length?r.brand:r.generic).join(" / ")}</summary>
          {Object.entries({"Mecanismo de acción":r.mechanism,"Farmacodinámica":r.pharmacodynamics,"Farmacocinética":r.pharmacokinetics,"Indicaciones en etiqueta":r.indications}).map(([k,value])=><p key={k}><strong>{k}: </strong>{value || "No disponible en la fuente recuperada"}</p>)}
          <a className="text-link" href={r.source} target="_blank" rel="noreferrer">Etiqueta original SPL</a></details>)}
        {data.biomedical.warnings.map((w,i)=><p className="quiet" key={i}>{w}</p>)}
      </div></Panel>}
    </>}
    {tab==="Integridad" && <Panel title="Coherencia e interpretación"><div className="panel-body">
      <p>Cobertura, calidad de las fuentes y confianza del modelo son conceptos distintos. Margen de seguridad = 1 − precio / valor; potencial = valor / precio − 1.</p>
      {data.information_audit?.checks.map((r,i)=><p key={i}><strong>{r.code} · {r.state}: </strong>{r.detail}</p>)}
      {!data.information_audit && <p>Este snapshot es anterior a los controles ampliados. Genera otro análisis para obtener el registro de integridad.</p>}
    </div></Panel>}
    {tab==="Supuestos" && <Panel title="Parámetros reproducibles"><div className="panel-body"><dl className="metrics">
      {Object.entries(v.assumptions).map(([k,value]) => <div key={k}><dt>{concept(k)}</dt><dd>{assumptionText(value)}</dd></div>)}
    </dl></div></Panel>}
  </>;
}
