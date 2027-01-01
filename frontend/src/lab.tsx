import { useState, type FormEvent } from "react";
import { Play } from "lucide-react";
import { api, follow, num, pc, type Job } from "./api";
import { Badge, ErrorBox, PageHead, Panel } from "./components";
import { LineChart } from "./research";

export default function Lab() {
  const [mode,setMode] = useState<"matrix" | "backtest" | "warrant">("backtest");
  const [job,setJob] = useState<Job>();
  const [result,setResult] = useState<Record<string,unknown>>();
  const [error,setError] = useState("");
  const [pending,setPending] = useState(false);
  function select(next:typeof mode) { setMode(next); setResult(undefined); setJob(undefined); setError(""); }
  async function submit(event:FormEvent<HTMLFormElement>) {
    event.preventDefault(); setError(""); setResult(undefined); setPending(true);
    const fields = new FormData(event.currentTarget);
    const mixed = Object.fromEntries(fields);
    try {
      if (mode === "warrant") {
        const payload = Object.fromEntries(Object.entries(mixed).filter(([,v]) => v!=="").map(([k,v]) => [k,["side","exercise"].includes(k) ? v : Number(v)]));
        setResult(await api("/warrant",payload));
      } else {
        const symbols = String(mixed.symbols).split(/[\s,;]+/).filter(Boolean);
        const payload = mode === "matrix" ? { symbols,span:mixed.span, weights:String(mixed.weights).split(/[\s,;]+/).filter(Boolean).map(n=>Number(n)/100) } :
          { symbols,span:mixed.span,lookback:Number(mixed.lookback),top_n:Number(mixed.top_n),cost_bps:Number(mixed.cost_bps) };
        const queued = await api<Job>("/"+mode,payload); setJob(queued);
        setResult(await follow(queued.id,setJob,AbortSignal.timeout(180_000)));
      }
    } catch (e) { setError((e as Error).message); }
    finally { setPending(false); }
  }
  const rows = result?.curve as {date:string;strategy:number;benchmark:number}[] | undefined;
  const correlation = result?.correlation as number[][] | undefined;
  const risk = result?.risk as Record<string,number> | undefined;
  return <>
    <PageHead title="Laboratorio cuantitativo" subtitle="Contrasta estrategias, evalúa el riesgo de una cartera o tasa un warrant vanilla." />
    <div className="tabs">
      <button disabled={pending} className={mode==="backtest"?"selected":""} onClick={()=>select("backtest")}>Backtesting</button>
      <button disabled={pending} className={mode==="matrix"?"selected":""} onClick={()=>select("matrix")}>Matriz de cartera</button>
      <button disabled={pending} className={mode==="warrant"?"selected":""} onClick={()=>select("warrant")}>Warrants</button>
    </div>
    <Panel title={mode==="backtest"?"Reproducción histórica":mode==="matrix"?"Riesgo y correlación":"Contrato vanilla"}>
      <form className="lab-form" onSubmit={submit} key={mode}>
        {mode==="warrant" ? <>
          <label>Opción<select name="side"><option>CALL</option><option>PUT</option></select></label>
          <label>Ejercicio<select name="exercise"><option value="EUROPEAN">Europeo</option><option value="AMERICAN">Americano</option></select></label>
          {[["spot","Subyacente",100],["strike","Ejercicio",100],["years","Años",1],["volatility","Volatilidad decimal",.25],
            ["rate","Tasa decimal",.035],["dividend","Dividendo decimal",0],["parity","Paridad",1],["fx","FX",1]]
            .map(([k,l,v])=><label key={k}>{l}<input type="number" name={String(k)} defaultValue={v} step="any" required /></label>)}
          <label>Bid<input type="number" name="bid" step="any" min="0" /></label><label>Ask<input type="number" name="ask" step="any" min="0" /></label>
        </> : <>
          <label className="wide">Símbolos<input name="symbols" defaultValue="AAPL, MSFT, NVDA" required /></label>
          <label>Histórico<select name="span" defaultValue="2y"><option value="1y">1 año</option><option value="2y">2 años</option><option value="5y">5 años</option></select></label>
          {mode==="matrix" ? <label className="wide">Pesos (%)<input name="weights" defaultValue="40, 30, 30" required /></label> : <>
            <label>Ventana (sesiones)<input type="number" name="lookback" min="2" max="200" defaultValue="20" required /></label>
            <label>Posiciones<input type="number" name="top_n" min="1" max="12" defaultValue="1" required /></label>
            <label>Coste (pb)<input type="number" name="cost_bps" min="0" max="500" defaultValue="5" required /></label>
          </>}
        </>}
        <button className="button primary" disabled={pending}><Play size={15} /> Calcular</button>
      </form>
      {pending && <div className="inline-status" role="status">{job && <Badge state={job.state} />} {job?.error || "Procesando el cálculo"}</div>}
      {error && <ErrorBox error={error} />}
    </Panel>
    {rows && <Panel title="Curva de capital" meta={<span className="quiet">Estrategia · Referencia equiponderada</span>}>
      <div className="panel-body"><LineChart values={rows.map(r=>r.strategy)} other={rows.map(r=>r.benchmark)} labels={rows.map(r=>r.date)}
        caption="Curvas históricas de estrategia y referencia, base uno" /><p className="muted">La composición histórica de valores deslistados queda fuera de esta reproducción.</p></div>
    </Panel>}
    {correlation && <Panel title="Correlación de retornos">
      <div className="table-scroll"><table><thead><tr><th>Instrumento</th>{(result!.symbols as string[]).map(s=><th key={s}>{s}</th>)}</tr></thead><tbody>
        {correlation.map((r,i)=><tr key={i}><th>{(result!.symbols as string[])[i]}</th>{r.map((v,j)=><td key={j}>{num(v)}</td>)}</tr>)}
      </tbody></table></div>
    </Panel>}
    {risk && <Panel title="Métricas de riesgo"><div className="panel-body"><dl className="metrics">
      {[["Retorno anualizado",risk.annualized_return],["Volatilidad",risk.annualized_volatility],["Caída máxima",risk.max_drawdown],["Pérdida esperada de cola",risk.expected_shortfall]].map(([k,v])=>
        <div key={k}><dt>{k}</dt><dd>{pc(v as number)}</dd></div>)}
    </dl></div></Panel>}
    {result?.method != null && <Panel title={String(result.method)}><div className="panel-body"><dl className="metrics">
      {[["Prima teórica","theoretical"],["Intrínseco","intrinsic"],["Delta","delta"],["Gamma","gamma"],["Vega por punto","vega_per_point"],["Volatilidad implícita","implied_volatility"],["Precio de equilibrio","break_even"]]
        .map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v==="implied_volatility"?pc(result[v] as number):num(result[v] as number)}</dd></div>)}
    </dl></div></Panel>}
  </>;
}
