import { useState } from "react";
import { date, pc } from "./api";
import { Panel, Empty, ErrorBox, Loading, useQuery } from "./components";

type Tasks = {return:number; volatility:number; drawdown:number};
type Levels = Record<string,Tasks>;
type Company = {
  symbol:string; sector:string; listing:string; origin:string; partial:boolean; currency:string;
  review:{method:string;block?:string;error?:string;metrics:Record<string,number>};
  fiscal_end?:string; publication?:string; predictions?:Levels; sector_head:boolean; local_head:boolean;
  pending?:{day:string;estimate:number}; history:{through:string;estimate:number;observed:number}[]; warning?:string;
};
type Transfer = {at:string;error?:string;cut:string;through:string;examples:number;train:number;test:number;
  sectors:number;listings:number;rmse:Levels;outputs:Company[];excluded:{symbol:string;reason:string}[]};
type Failure = {symbol:string;id:string;created_at:string;attempts:number;status:string;reason:string;
  detail:string;stage:string;action:string;current:boolean;latest:string};
type Issues = {total:number;rows:Failure[]};
const levels:Record<string,string>={mean:"Media de entrenamiento",global:"Global",sector:"+ ajuste sectorial",listing:"+ ajuste individual"};

function Comparison({values}:{values:Levels}){
  return <div className="table-scroll"><table><thead><tr>
    <th>Modelo</th><th>Rentabilidad</th><th>Volatilidad anual</th><th>Caída máxima</th>
  </tr></thead><tbody>{Object.entries(levels).map(([k,label])=>{
    const v=values[k];
    return v?<tr key={k}><td>{label}</td><td>{pc(v.return)}</td><td>{pc(v.volatility)}</td><td>{pc(v.drawdown)}</td></tr>:null;
  })}</tbody></table></div>
}

export function TransferView({data}:{data:Transfer}){
  const [sector,setSector]=useState(""), [symbol,setSymbol]=useState("");
  if(data.error)return <ErrorBox error={data.error}/>;
  if(!data.at)return <Empty>Pendiente de la primera evaluación transversal.</Empty>;
  const list=data.outputs.filter(c=>!sector||c.sector===sector).sort((a,b)=>a.symbol.localeCompare(b.symbol));
  const selected=list.find(c=>c.symbol===symbol)||list[0];
  return <>
    <Panel title="Red compartida a 63 sesiones" meta="En evaluación · 0 % de la cartera">
      <div className="panel-body">
        <dl className="metrics"><div><dt>Cotizaciones</dt><dd>{data.outputs.length}</dd></div>
          <div><dt>Ajustes sectoriales</dt><dd>{data.sectors}</dd></div>
          <div><dt>Ajustes individuales</dt><dd>{data.listings}</dd></div>
          <div><dt>Entrenamiento</dt><dd>{data.train}</dd></div><div><dt>Prueba</dt><dd>{data.test}</dd></div>
          <div><dt>Bloques excluidos en el corte</dt><dd>{data.examples-data.train-data.test}</dd></div></dl>
        <h3>Error histórico desde {data.cut}</h3>
        <p className="quiet">Menor RMSE indica menor error. Se usa el grupo de empresas y sectores disponible hoy.
          Esta prueba retrospectiva puede tener sesgo de selección.</p>
        <Comparison values={data.rmse}/>
        <p>La red con ambos ajustes {data.rmse.listing.return<data.rmse.mean.return?"reduce":"no reduce"} el error de rentabilidad frente a la media en esta muestra.</p>
        <p className="quiet">Último cálculo {date(data.at)} · Cierre común de entrenamiento hasta {data.through}.
          Cada ajuste aprende el error que queda tras el anterior. Los tres niveles producen una sola estimación por objetivo.</p>
        {data.excluded.length>0&&<details><summary>Exclusiones ({data.excluded.length})</summary>
          {data.excluded.map(r=><p key={r.symbol}>{r.symbol} · {r.reason}</p>)}</details>}
      </div>
    </Panel>
    {selected&&<Panel title="Detalle por empresa"><div className="panel-body">
      <div className="brain-controls"><label>Sector <select value={sector} onChange={e=>setSector(e.target.value)}>
        <option value="">Todos</option>{Array.from(new Set(data.outputs.map(r=>r.sector))).sort().map(k=><option key={k}>{k}</option>)}</select></label>
        <label>Cotización <select value={selected.symbol} onChange={e=>setSymbol(e.target.value)}>
          {list.map(r=><option key={r.listing}>{r.symbol}</option>)}</select></label></div>
      <h3>{selected.review.method}</h3>
      <p>{selected.partial?"Estudio original de precios":"Informe completo"} · Cierre fiscal {selected.fiscal_end||"sin verificar"} · Publicación o aceptación {selected.publication||"sin confirmar"}</p>
      {[selected.review.block,selected.review.error,selected.warning].map(v=>v&&<p key={v} className="candidate">{v}</p>)}
      <dl className="metrics">{Object.entries(selected.review.metrics).map(([k,v])=><div key={k}><dt>{k}</dt><dd>{pc(v)}</dd></div>)}</dl>
      <h3>Previsión al {selected.origin} · {selected.currency}</h3>
      {(!selected.sector_head||!selected.local_head)&&<p>Sin muestra suficiente para algún ajuste. Se conserva la estimación anterior en ese nivel.</p>}
      {selected.predictions?<Comparison values={selected.predictions}/>:<Empty>Sin cierre reciente compatible con el entrenamiento.</Empty>}
      <h3>Seguimiento prospectivo</h3>
      {selected.pending&&<p>Rentabilidad prevista el {selected.pending.day} y conservada hasta el vencimiento · {pc(selected.pending.estimate)}</p>}
      {selected.history.length===0?<p className="quiet">Aún no ha vencido ningún bloque.</p>:selected.history.map(r=>
        <p key={r.through}>{r.through} · Prevista {pc(r.estimate)} · Observada {pc(r.observed)} · Error absoluto {pc(Math.abs(r.estimate-r.observed))}</p>)}
    </div></Panel>}
  </>
}

export function SharedNetwork(){
  const q=useQuery<Transfer>("/brain/transfer",90);
  return q.error?<ErrorBox error={q.error}/>:q.data?<TransferView data={q.data}/>:<Loading/>;
}

export function FailureList({data}:{data:Issues}){
  return <>{data.rows.map(r=><details key={r.id}>
    <summary><strong>{r.symbol}</strong> · {r.stage} · {date(r.created_at)} · {r.current?"Último intento":r.latest==="COMPLETE"?"Informe posterior completo":"Estado posterior "+r.latest}</summary>
    <p>{r.detail}</p><p>{r.action}</p>
    {r.reason!==r.detail&&<p className="quiet">Motivo original · {r.reason}</p>}
    <small className="quiet">{r.status} · Intentos {r.attempts} · {r.id}</small>
  </details>)}</>
}

export function Failures(){
  const [search,setSearch]=useState(""),[offset,setOffset]=useState(0);
  const q=useQuery<Issues>("/brain/failures?q="+encodeURIComponent(search)+"&offset="+offset,60);
  return <Panel title="Análisis fallidos o incompletos"><div className="panel-body">
    <p className="quiet">Cada fila corresponde a un trabajo. Se conserva el motivo inicial y, si se ha podido repetir la lectura, se muestra el diagnóstico actualizado.</p>
    <div className="brain-controls"><label>Símbolo <input value={search} maxLength={80} onChange={e=>{setSearch(e.target.value);setOffset(0)}}/></label>
      <button className="button secondary small" disabled={!offset} onClick={()=>setOffset(offset-30)}>Anterior</button>
      {q.data&&<span>{q.data.total?offset+1:0}–{offset+q.data.rows.length} de {q.data.total}</span>}
      <button className="button secondary small" disabled={!q.data||offset+30>=q.data.total} onClick={()=>setOffset(offset+30)}>Siguiente</button>
    </div>
    {q.error?<ErrorBox error={q.error}/>:!q.data?<Loading/>:q.data.rows.length?<FailureList data={q.data}/>:<Empty>Sin incidencias registradas.</Empty>}
  </div></Panel>
}
