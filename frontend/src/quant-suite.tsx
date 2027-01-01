import {useState,type FormEvent} from "react";
import {api,date,type Job} from "./api";
import {Badge,ErrorBox,Panel,useQuery} from "./components";

type SuiteJob=Omit<Job,"result">&{result?:{status?:string;observations?:number;engines?:Record<string,string>}};
type Suite={started_at:string|null;jobs:SuiteJob[]};

const names:Record<string,string>={
  quant_mode:"Métodos estadísticos y redes temporales",
  alpha_pipeline:"Búsqueda y validación de señales",
  quant_integrations:"GS-Quant, FinRL, NautilusTrader y fuentes externas",
  financial_models:"Qlib, Kronos, TSFM, FinBERT, FinGPT y FiNER",
  neural_refresh:"Actualización de redes con nuevos cierres",
  quant_research:"Calibración y validación del gestor",
  gs_quant:"GS-Quant",finrl:"FinRL",tradingview:"TradingView",orderbook:"Profundidad Coinbase",
  nautilus:"NautilusTrader",TA_LIB:"TA-Lib",PYPFOPT:"PyPortfolioOpt",RISKFOLIO:"Riskfolio-Lib",
};
const outcomes:Record<string,string>={
  RESEARCH_ONLY:"Evaluación de investigación",
  RESEARCH_WITHOUT_APPROVED_MODELS:"Evaluación sin modelos aprobados",
  WAITING_FOR_NEW_COMPLETED_SESSION:"A la espera de un nuevo cierre",
  GENUINE_TIMESTAMPED_EVENTS_REQUIRED:"Faltan eventos fechados de negociación u órdenes",
  ON_POLICY_EXECUTION_ROLLOUTS_REQUIRED:"Faltan trayectorias de ejecución de esta política",
  SYMBOL_NOT_REQUESTED:"Falta seleccionar un símbolo",
  OFFLINE_ANALYTICS_COMPUTED:"Diagnóstico calculado",
  FINRL_SHADOW_BENCHMARK:"Simulación de referencia calculada",
  NAUTILUS_REPLAY_COMPLETE:"Reproducción de cierres completada",
  MODEL_INPUT_UNAVAILABLE:"Faltan datos",
};

export function QuantSuite(){
  const query=useQuery<Suite>("/portfolio/quant-suite",5);
  const [pending,setPending]=useState(false),[error,setError]=useState("");
  const [tradingView,setTradingView]=useState(""),[book,setBook]=useState("");
  const active=query.data?.jobs.some(job=>["QUEUED","RUNNING","RETRY"].includes(job.state));
  async function run(event:FormEvent<HTMLFormElement>){
    event.preventDefault();
    setPending(true);
    setError("");
    try {
      await api("/portfolio/quant-suite",{
        tradingview_symbol:tradingView.trim().toUpperCase()||null,
        book_symbol:book.trim().toUpperCase()||null,
      },AbortSignal.timeout(15000));
      query.reload();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setPending(false);
    }
  }
  return <Panel title="Análisis cuantitativo completo">
    <div className="panel-body">
      <form onSubmit={run}>
        <div className="toolbar">
          <button className="button secondary small" disabled={pending||active}>
            {pending?"Enviando…":active?"Análisis en curso":"Ejecutar análisis completo"}
          </button>
        </div>
        <details><summary>Fuentes externas opcionales</summary>
          <div className="toolbar">
            <label>Símbolo de TradingView<input placeholder="NASDAQ:AAPL" value={tradingView}
              onChange={event=>setTradingView(event.target.value)} maxLength={60}/></label>
            <label>Par de Coinbase<input placeholder="BTC-USD" value={book}
              onChange={event=>setBook(event.target.value)} maxLength={25}/></label>
          </div>
        </details>
      </form>
      {(error||query.error)&&<ErrorBox error={error||query.error}/>}
      {!!query.data?.jobs.length&&<details open={active}><summary>Última ejecución · {date(query.data.started_at??undefined)}</summary>
        <div className="table-scroll"><table><thead><tr><th>Evaluación</th><th>Trabajo</th><th>Resultado</th></tr></thead>
          <tbody>{query.data.jobs.map(job=>{
            const status=job.result?.status;
            const engines=Object.entries(job.result?.engines??{});
            return <tr key={job.id}><td>{names[job.kind]??job.kind}</td><td><Badge state={job.state}/></td>
              <td>{job.error||(status?(outcomes[status]??status):"—")}
                {job.result?.observations!=null&&<small className="cell-sub">{job.result.observations} observaciones</small>}
                {!!engines.length&&<details><summary>Estado por motor</summary>
                  <dl>{engines.map(([name,value])=><div key={name}><dt>{names[name]??name}</dt><dd>{outcomes[value]??value}</dd></div>)}</dl>
                </details>}
              </td></tr>;
          })}</tbody></table></div>
      </details>}
    </div>
  </Panel>;
}
