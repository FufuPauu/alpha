import {useState} from "react";
import {api,date,follow,num,pc,type Job} from "./api";
import {Badge,Empty,ErrorBox,Loading,Panel,useQuery} from "./components";

type Source={id:string;region:string;model:string;depth:string;status:string;url:string};
type Engine={status:string;test_return?:number;observations?:number};
type Report={as_of:string;observations:number;gs_quant:Engine;finrl:Engine;tradingview:Engine;
  execution?:{nautilus:Engine&{version?:string;fill_count?:number;fees_eur?:number;total_return?:number};replay_id?:string;symbol?:string};
  orderbook:Engine&{symbol?:string;fresh?:boolean;event_age_seconds?:number;sequence_verified?:boolean;
    event_clock?:string;local_clock_offset_seconds?:number;
    features?:{spread_fraction:number;imbalance10:number}}};
const labels:Record<string,string>={OFFLINE_ANALYTICS_COMPUTED:"Analítica local calculada",FINRL_SHADOW_BENCHMARK:"Benchmark experimental entrenado",
  MANUAL_TRAINING_NOT_REQUESTED:"Entrenamiento bajo petición",RESEARCH_DATA:"Datos de contraste recibidos",SYMBOL_NOT_REQUESTED:"Sin símbolo solicitado",
  SOURCE_UNAVAILABLE:"Fuente no disponible",SEQUENCED_VENUE_BOOK:"Libro secuenciado recibido",
  NAUTILUS_REPLAY_COMPLETE:"Reproducción de cierres completada",NAUTILUS_FILL_MISMATCH:"Ejecución simulada no conciliada",
  OPTIONAL_ENGINE_FAILED:"Falló el proceso del motor",ISOLATED_ENVIRONMENT_NOT_INSTALLED:"Entorno separado pendiente",
  OPTIONAL_ENGINE_TIMEOUT:"Tiempo de cálculo agotado",INSUFFICIENT_PANEL:"Histórico insuficiente",
  CLOCK_OR_FEED_LATENCY_UNVERIFIED:"Libro recibido con desfase horario",
  COINBASE_CONNECTOR_NOT_INSTALLED:"Conector WebSocket pendiente",TRADINGVIEW_BRIDGE_NOT_INSTALLED:"Conector local pendiente",
  UNUSABLE_SEQUENCE_GAP_RESNAPSHOT_REQUIRED:"Saltos de secuencia. Hace falta otra captura"};
const names={gs_quant:"GS-Quant",finrl:"FinRL",tradingview:"TradingView",orderbook:"Coinbase"};
type Availability={installed:boolean;version?:string};

export function QuantIntegrations(){
  const query=useQuery<{report:Report|null;capabilities:{depth:{sources:Source[]};execution_engines?:Record<string,Availability>}}>("/portfolio/quant-integrations",60);
  const [finrl,setFinrl]=useState(false),[tv,setTv]=useState(""),[book,setBook]=useState("");
  const [busy,setBusy]=useState(false),[error,setError]=useState("");
  const [jobState,setJobState]=useState<string>();
  const report=query.data?.report;
  const engines=query.data?.capabilities.execution_engines;
  const replay=report?.execution;
  async function run(){
    setBusy(true);setError("");setJobState(undefined);
    try{const job=await api<Job>("/portfolio/quant-integrations",{finrl,tradingview_symbol:tv.trim().toUpperCase()||null,book_symbol:book.trim().toUpperCase()||null});
      await follow(job.id,job=>setJobState(job.state),AbortSignal.timeout(600000));query.reload();}
    catch(e){setError((e as Error).message);}finally{setBusy(false);}
  }
  return <Panel title="Fuentes y motores externos">
    <div className="panel-body"><p className="muted">Fuentes de investigación y simulación. Para probar TradingView o Coinbase, elige un símbolo o par.</p>
    <div className="toolbar">
      <label>TradingView<input value={tv} onChange={e=>setTv(e.target.value)} placeholder="NASDAQ:AAPL" maxLength={60}/></label>
      <label>Libro Coinbase<input value={book} onChange={e=>setBook(e.target.value)} placeholder="BTC-USD" maxLength={25}/></label>
      <label className="check-label"><input type="checkbox" checked={finrl} onChange={e=>setFinrl(e.target.checked)}/> Entrenar benchmark FinRL</label>
      <button className="button" disabled={busy} onClick={run}>{busy ? "Calculando…" : "Revisar integraciones"}</button>
    </div>
    {busy&&jobState&&<div className="inline-status" role="status"><Badge state={jobState}/></div>}
    {(error||query.error) && <ErrorBox error={error||query.error}/>}
    {engines&&<dl className="metrics">
      <div><dt>NautilusTrader</dt><dd>{engines.nautilus.installed?"Entorno instalado":"Entorno pendiente"}</dd></div>
      <div><dt>QuantConnect LEAN</dt><dd>{engines.lean.installed?"Lanzador detectado":"Lanzador pendiente"}</dd></div>
      <div><dt>VectorBT PRO</dt><dd>{engines.vectorbt_pro.installed?engines.vectorbt_pro.version??"Paquete detectado":"Acceso con licencia pendiente"}</dd></div>
    </dl>}
    {report ? <><p className="muted">{date(report.as_of)} · {report.observations} observaciones comunes</p>
      <div className="table-scroll"><table><thead><tr><th>Motor</th><th>Resultado</th></tr></thead><tbody>
        {(["gs_quant","finrl","tradingview","orderbook"] as const).map(k=><tr key={k}><td>{names[k]}</td><td>{labels[report[k].status]||report[k].status}</td></tr>)}
      </tbody></table></div>
      {report.finrl.test_return!=null && <p>Retorno del benchmark en su test: {pc(report.finrl.test_return)}. Es una simulación diaria simplificada, pendiente de validación en el libro fiscal.</p>}
      {report.orderbook.features && <p>{report.orderbook.symbol}: spread {pc(report.orderbook.features.spread_fraction)}. Instantánea de una sola bolsa; su vigencia se comprueba al capturarla.</p>}
      {report.orderbook.status==="CLOCK_OR_FEED_LATENCY_UNVERIFIED"&&<p className="muted">
        {report.orderbook.symbol} · Secuencia comprobada. Antigüedad del último evento: {num(report.orderbook.event_age_seconds)} s.</p>}
      {report.orderbook.event_clock==="COINBASE_SERVER"&&<p className="muted">
        Antigüedad comprobada con el reloj de Coinbase. Desfase del reloj local: {num(report.orderbook.local_clock_offset_seconds)} s.</p>}
      {replay&&<details open><summary>Reproducción de ejecución con NautilusTrader</summary>
        <p>{labels[replay.nautilus.status]??replay.nautilus.status}{replay.symbol&&` · ${replay.symbol}`}.
          {replay.nautilus.fill_count!=null&&` ${replay.nautilus.fill_count} órdenes simuladas · retorno ${pc(replay.nautilus.total_return)}.`}</p>
        {replay.replay_id&&<a className="text-link" href={`/api/portfolio/quant-integrations/replay/${replay.replay_id}.csv`}>Descargar cierres y señales fechadas para reproducir en otro motor</a>}
        <p className="muted">Ensayo de una unidad con cierres ajustados en EUR, comisión simulada y diferencial cero.</p>
      </details>}
    </> : !query.data&&!query.error ? <Loading/> : <Empty>Todavía no se han calculado diagnósticos externos.</Empty>}
    <details><summary>Cobertura de profundidad de mercado</summary>
      <p>MBP agrupa volumen por precio; MBO conserva órdenes visibles individuales. La profundidad mundial requiere contratar y conectar fuentes por mercado. El conector público disponible cubre Coinbase, sin extrapolar su liquidez a acciones.</p>
      <div className="table-scroll"><table><thead><tr><th>Fuente</th><th>Mercado</th><th>Formato</th><th>Acceso</th></tr></thead><tbody>
        {query.data?.capabilities.depth.sources.map(s=><tr key={s.id}><td><a className="text-link" href={s.url} target="_blank" rel="noreferrer">{s.id}</a></td><td>{s.region}</td><td>{s.model}</td><td>{s.status==="BOUNDED_PUBLIC_CONNECTOR" ? "Conector público acotado" : "Contrato y conector pendientes"}</td></tr>)}
      </tbody></table></div>
    </details>
    </div>
  </Panel>;
}
