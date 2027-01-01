import { useState, type FormEvent } from "react";
import { BookOpen, Upload, Trash2 } from "lucide-react";
import { date, eur, num, pc } from "./api";
import { PageHead, Panel, Empty, ErrorBox, Loading, useQuery } from "./components";
import { SharedNetwork, Failures } from "./transfer";
import "./brain.css";

type Company={symbol:string;sector:string;listing:string;isin:string};
type Loss={origin:string;through:string;observed:number;predicted:number;baseline:number;network:number;weight?:number};
type Learner={listing:number;isin:string;through:string;examples:number;updates:number;weight:number;blocks:number;remaining:number;estimate:number;tasks?:{volatility:number;drawdown:number};losses:Loss[]};
type Block={day:string;prediction:number;candidate:number;observed:number;base:number};
type Series={symbol:string;listing:number;partial:boolean;blocks:Block[]};
type Scores=Record<string,{skill:number|null;rmse:number;wins:number}>;
type History={at:string;models:Scores;recent:Scores;series:Series[];matrix:Record<string,Record<string,number|null>>};
type Trial={document_trial:boolean;symbol:string;warning?:string;pending:{analysis:string;recorded:string;action:string;choice:string;feature?:{margin:number};predictions:Record<string,number>};
  comparison:Record<string,{blocks:number;wins:number;eligible:boolean;p:number|null}>;
  results:{through:string;observed:number;action:string;reasons:string[];predictions:Record<string,number>}[]};
type BrainData={gaps:{symbol:string;reason:string;state:string;created_at:string;result?:string}[];learners:Learner[];rejected:number;experiments:Trial[];companies:Company[];weeks:{week:number;at:string;models:number;blocks:number;nav:number;cash:number;passed:number;decisions:number}[]};
type Note={isin:string;digest:string;filename:string;symbol:string;published:string;topics:string[];observations:number};
type DocumentDetail=Note&{received:string;analysis?:string;as_of?:string;body:string;checklist?:string[];facts:{location:string;line:number;metric:string;period:string;currency:string;unit:string;value?:number;reference?:number;status:string}[]};
const names:Record<string,string>={online:"Red actual",online_v2:"Red alternativa",heuristic:"Heurística",quantitative:"Media",probabilistic:"Probabilístico",stochastic:"Bootstrap",committee:"Comité",candidate:"Red alternativa",document:"Documental"};
function metric(label:string,value:string|number){return <div key={label}><dt>{label}</dt><dd>{value}</dd></div>}
function Chart({blocks}:{blocks:Block[]}){
  const [errors,setErrors]=useState(false);
  const height=Math.max(.001,...blocks.flatMap(b=>[Math.abs(b.observed),Math.abs(b.prediction),Math.abs(b.candidate),Math.abs(b.observed-b.prediction),Math.abs(b.observed-b.candidate)]));
  const x=(i:number)=>70+i*680/Math.max(1,blocks.length-1);
  const y=(v:number)=>116-96*v/height;
  const lines=([["observed","Real"],["prediction","Red actual"],["candidate","Alternativa"]] as const).filter(([k])=>!errors||k!=="observed");
  return <><div className="brain-controls"><button className="button secondary small" onClick={()=>setErrors(!errors)}>{errors?"Ver rentabilidades":"Ver errores absolutos"}</button>
    {lines.map(([k,label])=><span className={k} key={k}>● {label}</span>)}</div>
    <svg className="brain-chart" viewBox="0 0 780 250" role="img" aria-label={errors?"Errores absolutos por bloque":"Retornos predichos y observados por bloque"}>
      {[height,height/2,0,-height/2,-height].map(v=><g key={v}><text x="0" y={y(v)+4}>{pc(v)}</text><path d={"M70 "+y(v)+"H758"} stroke="#344961"/></g>)}
      {lines.map(([k])=><polyline key={k} className={k} fill="none" stroke="currentColor" strokeWidth="2.5" points={blocks.map((b,i)=>x(i)+","+y(errors?Math.abs(b[k]-b.observed):b[k])).join(" ")}/>)}
      {blocks.map((b,i)=><g key={b.day}><circle cx={x(i)} cy={y(errors?Math.abs(b.prediction-b.observed):b.prediction)} r="4" fill="var(--accent)"><title>{b.day+" · Red "+pc(b.prediction)+" · Real "+pc(b.observed)}</title></circle>
        {i%3===0&&<text x={x(i)-24} y={241}>{b.day.slice(0,7)}</text>}</g>)}
    </svg></>
}
function Accuracy({series,model}:{series:Series;model?:Learner}){
  const rows=series.blocks;
  const rmse=(key:"prediction"|"candidate"|"base")=>Math.sqrt(rows.reduce((a,b)=>a+(b[key]-b.observed)**2,0)/rows.length);
  return <><dl className="metrics">{metric("Bloques históricos",rows.length)}{metric("Acierto de dirección",pc(rows.filter(b=>b.observed*b.prediction>0).length/rows.length))}
    {metric("RMSE red",pc(rmse("prediction")))}{metric("RMSE alternativa",pc(rmse("candidate")))}{metric("RMSE media histórica",pc(rmse("base")))}</dl>
    <Chart blocks={rows}/>
    <details><summary>Predicciones por fecha de cierre</summary><div className="table-scroll"><table><thead><tr><th>Fecha</th><th>Real</th><th>Red</th><th>Alternativa</th><th>Error absoluto</th></tr></thead><tbody>
      {[...rows].reverse().map(b=><tr key={b.day}><td>{b.day}</td><td>{pc(b.observed)}</td><td>{pc(b.prediction)}</td><td>{pc(b.candidate)}</td><td>{pc(Math.abs(b.observed-b.prediction))}</td></tr>)}</tbody></table></div></details>
    <h3>Seguimiento prospectivo</h3>
    {model?<><dl className="metrics">{metric("Último cierre",model.through)}{metric("Ejemplos",model.examples)}{metric("Actualizaciones",model.updates)}{metric("Peso en precio",pc(model.weight))}{metric("Retorno previsto",pc(model.estimate))}{metric("Volatilidad anual",pc(model.tasks?.volatility))}{metric("Caída máxima",pc(model.tasks?.drawdown))}{metric("Sesiones pendientes",model.remaining)}</dl>
    {model.losses.length?<div className="table-scroll"><table><thead><tr><th>Cierre</th><th>Predicción</th><th>Observado</th><th>Error absoluto</th><th>Peso posterior</th></tr></thead><tbody>{model.losses.map(l=><tr key={l.origin}><td>{l.through}</td><td>{pc(l.predicted)}</td><td>{pc(l.observed)}</td><td>{pc(Math.sqrt(l.network))}</td><td>{pc(l.weight)}</td></tr>)}</tbody></table></div>:<p className="quiet">Todavía no ha vencido un bloque prospectivo. Los resultados históricos no cuentan como pruebas en vivo.</p>}</>:<p>Sin modelo incremental registrado para esta cotización.</p>}</>
}
function Engines({history:h}:{history:History}){
  const keys=Object.keys(h.matrix);
  return <Panel title="Motores y solapamientos"><div className="panel-body"><p>Mejora del error cuadrático frente a la mejor referencia entre cero y media histórica. Una caída reciente exige revisión. Por sí sola no demuestra sobreajuste.</p>
    <div className="table-scroll"><table><thead><tr><th>Motor</th><th>Mejora histórica</th><th>4 últimos bloques</th><th>RMSE</th><th>Lectura</th></tr></thead><tbody>
    {keys.map(k=>{const a=h.models[k],b=h.recent[k];return <tr key={k}><td>{names[k]}</td><td>{pc(a?.skill)}</td><td>{pc(b?.skill)}</td><td>{pc(a?.rmse)}</td>
    <td>{!a||a.skill==null?"Sin referencia":b?.skill!=null&&b.skill<a.skill-.05?"Deterioro reciente":a.skill<=0?"Sin ventaja histórica":"Mejora histórica"}</td></tr>})}</tbody></table></div>
    <h3>Correlación entre predicciones</h3><p className="quiet">Correlación de Pearson sobre todos los bloques disponibles. Se resaltan pares con |r| ≥ 0,90. El bootstrap participa en el estrés y no repite el voto de la media.</p>
    <div className="table-scroll"><table className="brain-matrix"><thead><tr><th>Motor</th>{keys.map(k=><th key={k}>{names[k]}</th>)}</tr></thead><tbody>
      {keys.map(k=><tr key={k}><td>{names[k]}</td>{keys.map(j=>{const v=h.matrix[k][j];return <td key={j} className={k!==j&&Math.abs(v??0)>=.9?"overlap":""}>{k===j?"·":num(v)}</td>})}</tr>)}</tbody></table></div></div></Panel>
}
function Memory({companies}:{companies:Company[]}){
  const [symbol,setSymbol]=useState(""),[published,setPublished]=useState(""),[query,setQuery]=useState(""),[id,setId]=useState(""),[busy,setBusy]=useState(false),[error,setError]=useState(""),[message,setMessage]=useState("");
  const list=useQuery<Note[]>("/brain/documents?q="+encodeURIComponent(query));
  const doc=useQuery<DocumentDetail>(id?"/brain/documents/"+id:null);
  async function send(e:FormEvent<HTMLFormElement>){
    e.preventDefault();const form=e.currentTarget,file=new FormData(form).get("file");
    if(!(file instanceof File)||!file.size||file.size>8388608){setError("Selecciona un archivo de hasta 8 MiB.");return}
    setBusy(true);setError("");setMessage("");
    try{
      const res=await fetch("/api/brain/documents?"+new URLSearchParams({filename:file.name,symbol,published}),{method:"POST",headers:{"Content-Type":"application/octet-stream"},body:file});
      const data=await res.json();if(!res.ok)throw Error(typeof data.detail==="string"?data.detail:"No se pudo guardar el archivo");
      setId(data.digest);setQuery("");list.reload();doc.reload();
      setMessage(data.added?"Guardado en memoria local."+(data.queued?" Se ha solicitado revisar la empresa en Financial Hub.":""):"Este documento ya estaba guardado. Se conserva su ficha original.");
    }catch(err){setError(String(err))}finally{setBusy(false)}
  }
  async function remove(){
    if(!confirm("¿Eliminar el texto y las cifras del documento? Los resultados históricos ya registrados se conservan."))return;
    try{const r=await fetch("/api/brain/documents/"+id,{method:"DELETE"});if(!r.ok)throw Error("No se pudo eliminar");setId("");setMessage("");list.reload()}catch(err){setError(String(err))}
  }
  const d=doc.data;
  return <><Panel title="Biblioteca privada" meta={<BookOpen size={18}/>}><div className="panel-body">
    <p>Adjunta un informe o una tesis. Se conserva el texto extraído en esta instalación. El archivo original no se envía al proveedor ni se guarda en GitHub.</p>
    <form className="brain-form" onSubmit={send}><label>Empresa<select value={symbol} onChange={e=>setSymbol(e.target.value)}><option value="">Lectura general</option>{companies.map(c=><option key={c.symbol}>{c.symbol}</option>)}</select></label>
    <label>Fecha de publicación<input required type="date" value={published} max={new Date().toISOString().slice(0,10)} onChange={e=>setPublished(e.target.value)}/></label>
    <label>Archivo · hasta 8 MiB<input name="file" type="file" required accept=".csv,.txt,.md,.xlsx,.pptx,.docx,.pdf"/></label>
    <button className="button primary" disabled={busy}><Upload size={16}/>{busy?"Leyendo…":"Leer y contrastar"}</button></form>
    <details><summary>Formatos y criterios de aprendizaje</summary><p>PDF con texto, Word, PowerPoint, Excel, CSV, TXT y Markdown. Sin OCR, macros ni cálculo de fórmulas. Hasta 600.000 caracteres. Usa fechas ISO y punto decimal sin separador de miles.</p>
      <p>Para conciliar cifras, cada fila contiene indicador, cierre fiscal, divisa, unidad (1, K, M o BN) e importe. Ejemplo CSV</p><pre>ventas;2025-12-31;EUR;M;125.4{"\n"}beneficio neto;2025-12-31;EUR;M;10.5</pre>
      <p>También se admiten efectivo, deuda y EBIT. Con ventas y beneficio neto conciliados del último ejercicio se estudia el margen como predictor experimental. El texto general queda disponible para consulta.</p></details>
    {message&&<p role="status">{message}</p>}{(error||list.error||doc.error)&&<ErrorBox error={error||list.error||doc.error}/>}
    <input type="search" aria-label="Buscar en la biblioteca" placeholder="Buscar por texto, empresa o ISIN" maxLength={120} value={query} onChange={e=>setQuery(e.target.value)}/>
    {list.data?.length===0?<Empty>Sin documentos para esta búsqueda.</Empty>:list.data?.map(n=><button type="button" className="brain-file" key={n.digest} onClick={()=>setId(n.digest)}><strong>{n.filename}</strong> {n.symbol||"General"} · {n.published} · {n.observations} cifras</button>)}</div></Panel>
    {d&&<Panel title={d.filename} meta={<button className="button secondary small" onClick={remove}><Trash2 size={15}/> Eliminar</button>}><div className="panel-body">
      <p>{d.symbol||"Lectura general"} {d.isin} · Publicado el {d.published} · Recibido {date(d.received)}</p>
      <p>{d.topics.join(" · ")||"Sin temas detectados"}</p>
      {d.analysis&&<p><a className="text-link" href={"#investigacion/"+d.analysis}>Referencia de Financial Hub del {date(d.as_of)}</a> · Revisar {d.checklist?.join(", ")}</p>}
      {!!d.facts.length&&<div className="table-scroll"><table><thead><tr><th>Origen</th><th>Indicador</th><th>Cierre</th><th>Dato en unidades</th><th>Referencia</th><th>Control</th></tr></thead><tbody>
      {d.facts.map(f=><tr key={f.line}><td>{f.location} · {f.line}</td><td>{f.metric}</td><td>{f.period}</td><td>{num(f.value)} {f.currency}</td><td>{num(f.reference)}</td><td className={f.status==="Coincide"?"positive":"negative"}>{f.status}</td></tr>)}</tbody></table></div>}
      <details><summary>Texto extraído y huella digital</summary><code>{d.digest}</code><pre>{d.body}</pre></details>
    </div></Panel>}</>
}

function Progress({data}:{data:BrainData}){
  return <><Panel title="Revisiones semanales"><div className="panel-body"><p>Primera revisión de cada semana desde el inicio del mandato. La semana 6 marca el objetivo de inversión. El aprendizaje continúa después.</p>
    {!data.weeks.length?<Empty>Pendiente de la primera revisión automática.</Empty>:<div className="table-scroll"><table><thead><tr><th>Semana</th><th>Fecha</th><th>Patrimonio</th><th>Invertido</th><th>Superan p</th><th>Redes</th><th>Bloques</th></tr></thead><tbody>
    {data.weeks.map(w=><tr key={w.at}><td>{w.week}</td><td>{date(w.at)}</td><td>{eur(w.nav)}</td><td>{pc(w.nav?1-w.cash/w.nav:null)}</td><td>{w.passed} / {w.decisions}</td><td>{w.models}</td><td>{w.blocks}</td></tr>)}</tbody></table></div>}</div></Panel>
    <Panel title="Investigación automática"><div className="panel-body"><p>Se vuelven a consultar datos ausentes de divisa, macroeconomía y estados financieros. Los documentos vinculados también pueden solicitar una actualización.</p>
    {data.gaps.length===0?<Empty>Sin solicitudes adicionales registradas.</Empty>:data.gaps.map(g=><p key={g.created_at+g.symbol}>{date(g.created_at)} · {g.symbol} · {g.reason} · {g.result||g.state}</p>)}</div></Panel>
    <Panel title="Decisiones y corrección de errores"><div className="panel-body"><p>Las variantes se comparan en observación, sin enviar órdenes. La evaluación empieza al primer cierre posterior al registro y mide 63 sesiones en moneda local. No mide la rentabilidad de una operación.</p>
    {data.experiments.length===0&&<Empty>Todavía no hay comparaciones registradas.</Empty>}
    {data.experiments.map(t=><details key={t.symbol+t.pending.analysis+String(t.document_trial)}><summary>{t.symbol} · {t.document_trial?"Serie documental":"Precios"} · {t.pending.recorded} · {t.results.length} bloques · {names[t.pending.choice]}</summary>
      {t.warning&&<ErrorBox error={t.warning}/>}
      <p>Señal registrada {t.pending.action} · Red {pc(t.pending.predictions.online)} · Alternativa {pc(t.pending.predictions.candidate)} · Documental {pc(t.pending.predictions.document)}</p>
      {Object.entries(t.comparison).map(([k,v])=><p key={k}>{names[k]} · {v.wins} mejoras en {v.blocks} comparaciones · p {num(v.p)} · {v.eligible?"Candidata en observación":"Sin evidencia suficiente"}</p>)}
      {t.results.map(r=><p key={r.through}>{r.through} · {r.action} · Previsto {pc(r.predictions.online)} · Real {pc(r.observed)} · {r.reasons.join(" · ")||"Sin alerta de error"}</p>)}</details>)}</div></Panel></>
}
export default function Brain(){
  const [tab,setTab]=useState("Evolución"),[sector,setSector]=useState(""),[symbol,setSymbol]=useState("");
  const q=useQuery<BrainData>("/brain",90);
  const h=useQuery<History>(tab==="Evolución"||tab==="Motores"?"/brain/history":null,900);
  const data=q.data;
  if(!data)return q.error?<ErrorBox error={q.error}/>:<Loading/>;
  const sectors=new Map(data.companies.map(c=>[c.listing,c.sector]));
  const list=(h.data?.series||[]).filter(s=>!sector||(sectors.get(String(s.listing))||"Sin sector")===sector);
  const selected=list.find(s=>s.symbol===symbol)||list[0];
  const points=list.flatMap(s=>s.blocks);
  return <div className="brain"><PageHead title="Cerebro y aprendizaje" subtitle="Seguimiento de predicciones, datos y decisiones de la simulación."/>
    <dl className="metrics">{metric("Redes registradas",data.learners.length)}{metric("Ejemplos acumulados",data.learners.reduce((a,m)=>a+m.examples,0).toLocaleString("es-ES"))}{metric("Bloques prospectivos",data.learners.reduce((a,m)=>a+m.blocks,0))}{metric("Redes con peso",data.learners.filter(m=>m.weight>0).length)}</dl>
    <div className="brain-controls">{["Evolución","Red compartida","Diagnóstico","Motores","Seguimiento","Documentos"].map(t=><button type="button" className={"button "+(tab===t?"primary":"secondary")} aria-pressed={tab===t} key={t} onClick={()=>setTab(t)}>{t}</button>)}</div>
    {data.rejected>0&&<ErrorBox error={data.rejected+" estados con huella incorrecta excluidos"}/>}
    {(h.error||q.error)&&<ErrorBox error={h.error||q.error}/>}
    {tab==="Red compartida"?<SharedNetwork/>:tab==="Diagnóstico"?<Failures/>:tab==="Documentos"?<Memory companies={data.companies}/>:tab==="Seguimiento"?<Progress data={data}/>:!h.data?<Loading/>:tab==="Motores"?<Engines history={h.data}/>:
    <Panel title="Predicciones a 63 sesiones" meta={<a className="text-link" href="/api/validation/prices" download>Descargar histórico</a>}><div className="panel-body">
      <div className="brain-controls"><label>Sector <select value={sector} onChange={e=>setSector(e.target.value)}><option value="">Todos</option>{Array.from(new Set(h.data.series.map(s=>sectors.get(String(s.listing))||"Sin sector"))).sort().map(k=><option key={k}>{k}</option>)}</select></label>
      <label>Cotización <select value={selected?.symbol||""} onChange={e=>setSymbol(e.target.value)}>{list.map(s=><option key={s.listing}>{s.symbol}</option>)}</select></label></div>
      {selected?<><p className="quiet">{list.length} cotizaciones · RMSE del grupo por bloque {pc(Math.sqrt(points.reduce((a,b)=>a+(b.observed-b.prediction)**2,0)/points.length))} · {selected.partial?"Solo precios":"Informe completo"} · {date(h.data.at)}</p>
        <Accuracy series={selected} model={data.learners.find(m=>m.listing===selected.listing)}/></>:<Empty>Sin muestras históricas disponibles.</Empty>}
    </div></Panel>}</div>
}
