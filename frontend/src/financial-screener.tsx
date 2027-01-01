import { useState, type FormEvent } from "react";
import { ArrowDown, ArrowUp, Search } from "lucide-react";
import { LineChart } from "./research";
import { compact, date, num, pc } from "./api";
import { Empty, ErrorBox, Loading, PageHead, Panel, SearchField, useQuery } from "./components";

type Metric = {key:string;label:string};
type Result = {
  valuation_basis?:{basis?:string;periodEnd?:string;currency?:string}|null;
  research_id?:string|null;symbol:string;name:string;as_of?:string;currency:string;mic:string;isin:string;sector:string;
  recent?:{id:string;as_of:string};listing_id:number;value:number|null;fundamentals?:{pe:number;roic:number};
  returns:{ret1y:number;ret1m:number};risk:{vol1y:number;maxDrawdown1y:number};
  captures:{sha256:string}[];
};
type Screener = {metric:string;label:string;count:number;results:Result[];message?:string};
const percentage = new Set(["ret1y","vol1y","maxDrawdown1y","fcfYield","dividendYield","grossMargin",
  "operatingMargin","netMargin","roe","roic","revenueGrowth","epsGrowth"]);
const renderValue=(key:string,n:number|null)=>n==null?"—":percentage.has(key)?pc(n):
  key==="marketCapEur"?compact.format(n)+" €":num(n);
function Trend({n}:{n?:number}) {
  return <span className={n==null?"muted":n>=0?"positive":"negative"}>{pc(n)}</span>;
}

function Preview({row,close}:{row:Result;close:()=>void}) {
  const {data,error}=useQuery<{dates:string[];closes:number[];volatility:number;drawdown:number;change:number}>("/screener/prices/"+row.listing_id);
  return <Panel title={row.symbol+" · "+row.name+" · "+row.currency} meta={<button className="button secondary small" onClick={close}>Cerrar</button>}>
    {error?<ErrorBox error={error}/>:!data?<Loading/>:<div className="panel-body">
      <dl className="metrics"><div><dt>Cierre · {date(data.dates.at(-1))}</dt><dd>{num(data.closes.at(-1))} {row.currency}</dd></div>
        <div><dt>Desde {date(data.dates[0])}</dt><dd><Trend n={data.change}/></dd></div>
        <div><dt>Volatilidad anualizada</dt><dd>{pc(data.volatility)}</dd></div>
        <div><dt>Caída máxima</dt><dd>{pc(data.drawdown)}</dd></div></dl>
      <LineChart values={data.closes} labels={data.dates} caption={"Cierres de "+row.symbol}/>
      <span className="quiet">{data.dates.length} cierres ajustados por desdoblamientos, sin dividendos. Volatilidad diaria anualizada con 252 sesiones.</span>
    </div>}
  </Panel>;
}

export function FinancialScreenerPage({initial=""}:{initial?:string}) {
  const [query,setQuery] = useState(initial);
  const [metric,setMetric] = useState("marketCapEur");
  const [minimum,setMinimum] = useState("");
  const [maximum,setMaximum] = useState("");
  const [preview,setPreview]=useState<Result>();
  const [asc,setAsc] = useState(false);
  const [applied,setApplied] = useState({query:initial,metric,minimum,maximum});
  const metrics = useQuery<{metrics:Metric[]}>("/screener/metrics");
  const params = new URLSearchParams({metric:applied.metric,limit:"50"});
  if (applied.query) params.set("q",applied.query);
  for(const key of ["minimum","maximum"] as const) {
    if(applied[key]) params.set(key,String(Number(applied[key])/(percentage.has(applied.metric)?100:1)));
  }
  const result = useQuery<Screener>("/screener?"+params.toString());
  function submit(event:FormEvent) {
    event.preventDefault();
    setPreview(undefined);
    const next={query:query.trim(),metric,minimum,maximum};
    if(JSON.stringify(next)===JSON.stringify(applied)) result.reload();
    else setApplied(next);
  }
  const rows=[...result.data?.results??[]].sort((a,b)=>a.value==null?Number(b.value!=null):b.value==null?-1:
    (asc?1:-1)*(a.value-b.value));
  const unit=percentage.has(metric)?" (%)":metric==="marketCapEur"?" (€)":"";
  return <>
    <PageHead title="Buscar acciones" subtitle="Compara empresas y abre un análisis de la cotización primaria en Financial Hub."/>
    <Panel title="Filtros de mercado">
      <form className="hub-filters" onSubmit={submit}>
        <SearchField value={query} onChange={v=>setQuery(v.slice(0,80))} placeholder="Empresa, ticker o ISIN" />
        <label>Indicador<select value={metric} onChange={e=>{setMetric(e.target.value);setMinimum("");setMaximum("");}}>
          {(metrics.data?.metrics??[{key:metric,label:"Capitalización (EUR)"}]).map(m=><option key={m.key} value={m.key}>{m.label}</option>)}
        </select></label>
        <label>Mínimo{unit}<input type="number" step="any" value={minimum} onChange={e=>setMinimum(e.target.value)} placeholder="Sin límite"/></label>
        <label>Máximo{unit}<input type="number" step="any" value={maximum} onChange={e=>setMaximum(e.target.value)} placeholder="Sin límite"/></label>
        <button className="button primary"><Search size={16}/> Buscar</button>
      </form>
      {metrics.error&&<ErrorBox error={metrics.error}/>}
    </Panel>
    {preview&&<Preview row={preview} close={()=>setPreview(undefined)}/>}
    <Panel title={result.data?(rows.length===1?"1 resultado":rows.length+" resultados"):"Resultados"} meta={<span className="quiet">Hasta 50 por capitalización</span>}>
      {result.error?<ErrorBox error={result.error}/>:!result.data?<Loading/>:!rows.length?
        <Empty>{result.data.message??"No hay coincidencias."}</Empty>:
        <div className="table-scroll"><table className="hub-table"><thead><tr><th>Empresa</th>
          <th><button onClick={()=>setAsc(!asc)}>{result.data.label} {asc?<ArrowUp size={13}/>:<ArrowDown size={13}/>}</button></th>
          <th>PER</th><th>ROIC</th><th>1 mes</th><th>1 año</th><th>Caída máx. 1 año</th><th>Datos y periodo</th><th>Informe</th>
        </tr></thead><tbody>{rows.map(row=>{
          const ticker=row.research_id??(row.mic?.match(/^X[A-Z0-9]{3}$/)?row.symbol+"."+row.mic:row.symbol);
          const link="#investigacion/ticker/"+encodeURIComponent(ticker);
          return <tr key={row.listing_id}><td><button type="button" className="instrument hub-price-link" title="Ver gráfico de precios"
            onClick={()=>{setPreview(row);window.scrollTo(0,0);}}><strong>{row.symbol} <span className="quiet">{row.mic} · {row.currency}</span></strong>
            <small>{row.name}</small><small className="text-link">Ver gráfico</small></button></td><td><strong>{renderValue(applied.metric,row.value)}</strong></td>
            <td>{num(row.fundamentals?.pe)}</td><td>{pc(row.fundamentals?.roic)}</td>
            <td><Trend n={row.returns.ret1m}/></td><td><Trend n={row.returns.ret1y}/></td>
            <td>{pc(row.risk.maxDrawdown1y)}</td>
            <td><details><summary>{date(row.as_of)} · {row.valuation_basis?.basis?.toUpperCase()||"Sin periodo"}</summary>
              <small>{row.valuation_basis?.basis==="ttm"?"Últimos doce meses":"Periodo contable"} · {date(row.valuation_basis?.periodEnd)}<br/>
              Ratios del proveedor. El informe usa ejercicios fiscales cerrados.<br/>{row.isin}<br/>{row.sector}<br/>Volatilidad anual {pc(row.risk.vol1y)}<br/>
              MCP {row.captures.map(c=>c.sha256.slice(0,10)).join(" · ")}</small></details></td>
            <td>{row.recent?<><a className="button secondary small" href={"#investigacion/"+row.recent.id}>Ver análisis</a>
              <small className="cell-sub">{date(row.recent.as_of)}</small></>:row.research_id===null?<small>Falta identificador verificable</small>:<a className="button secondary small" href={link}>Analizar</a>}</td></tr>;
        })}</tbody></table></div>}
    </Panel>
  </>;
}
