import { useEffect, useState, type ReactNode } from "react";
import { CircleAlert, Database, LoaderCircle, Search } from "lucide-react";
import { api, valuationGap, date, type Summary } from "./api";

const known: Record<string, string> = {
  COMPLETE: "Completo", INCOMPLETE: "Parcial", MISSING: "Sin dato", CONFLICT: "Discrepancia",
  PASS: "Verificado", DONE: "Completado", QUEUED: "En cola", RUNNING: "En ejecución", RETRY: "Reintento",
  FAILED: "Fallido", BLOCKED: "Bloqueada", BUY: "Compra simulada", SKIPPED: "Omitida", FAIL: "Fuera de umbral",
};
export const label = (value: string) => known[value] || value;
export function Badge({ state }: { state: string }) {
  const tone = ["COMPLETE", "PASS", "DONE", "BUY"].includes(state) ? "green" :
    ["RETRY", "INCOMPLETE", "MISSING", "BLOCKED"].includes(state) ? "amber" :
      ["FAIL", "FAILED", "CONFLICT"].includes(state) ? "red" : "blue";
  return <span className={"badge " + tone}><span />{label(state)}</span>;
}

export function PageHead({ title, subtitle, action }: { title: string; subtitle: string; action?: ReactNode }) {
  return <div className="page-head"><div><h1>{title}</h1><p>{subtitle}</p></div>{action}</div>;
}
export function Panel({ title, meta, children }: { title: string; meta?: ReactNode; children: ReactNode }) {
  return <section className="panel"><header className="panel-head"><h2>{title}</h2>{meta}</header>{children}</section>;
}
export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty"><Database size={21} /> <p>{children}</p></div>;
}
export function Loading() {
  return <div className="empty" role="status"><LoaderCircle className="spin" size={20} /> <p>Cargando…</p></div>;
}
export function ErrorBox({ error }: { error: string }) {
  return <div className="error" role="alert"><CircleAlert size={17} /><span>{error}</span></div>;
}
export function useQuery<T>(path: string | null, seconds = 0, revision?: string) {
  const [result, setResult] = useState<{path:string;value:T}>();
  const [failure, setFailure] = useState<{path:string;message:string}>();
  const [version, setVersion] = useState(0);
  useEffect(() => {
    if (path === null) return;
    const controller = new AbortController();
    let loading=false,active=true;
    const load = async () => {
      if (loading) return;
      loading=true;
      try {const value=await api<T>(path,undefined,controller.signal);if(active){setResult({path,value});setFailure(undefined);}}
      catch(e){if(active && (e as Error).name!=="AbortError") setFailure({path,message:(e as Error).message});}
      finally{loading=false;}
    };
    void load();
    const refresh = () => { if (!document.hidden) void load(); };
    const timer = seconds ? setInterval(refresh, seconds * 1000) : undefined;
    if(seconds) document.addEventListener("visibilitychange",refresh);
    return () => { active=false;controller.abort();clearInterval(timer);document.removeEventListener("visibilitychange",refresh); };
  }, [path, seconds, version, revision]);
  return { data:result?.path===path ? result.value : undefined,
    error:failure?.path===path ? failure.message : "",reload: () => setVersion(v => v + 1) };
}

export function SearchField({ value, onChange, placeholder = "Buscar símbolo o empresa" }: {
  value: string; onChange: (value: string) => void; placeholder?: string;
}) {
  return <label className="search-field"><Search size={18} /><input value={value}
    onChange={event => onChange(event.target.value)} placeholder={placeholder} aria-label={placeholder} maxLength={100} /></label>;
}

export function ReportDownload({id,symbol,partial=false}:{id:string;symbol:string;partial?:boolean}) {
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const url="/api/"+(partial?"jobs":"research")+"/"+encodeURIComponent(id)+"/download/pdf";
  async function download() {
    setBusy(true);
    setError("");
    try {
      const response=await fetch(url,{cache:"no-store"});
      if(!response.ok) {
        const detail=await response.json().catch(()=>({}));
        throw new Error(typeof detail.detail==="string"?detail.detail:"No se pudo generar el PDF.");
      }
      const file=await response.blob();
      if(await file.slice(0,5).text()!=="%PDF-") throw new Error("El servidor no entregó un PDF válido.");
      const a=document.createElement("a");
      a.href=URL.createObjectURL(file);
      a.download=symbol.replace(/[^A-Z0-9._-]/gi,"_")+(partial?"-precios-":"-")+id.slice(0,8)+".pdf";
      document.body.append(a);
      a.click();
      a.remove();
      window.setTimeout(()=>URL.revokeObjectURL(a.href),60000);
    } catch(e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }
  return <div><button className="button primary small" disabled={busy} onClick={download}>
    {busy?"Preparando PDF…":partial?"PDF de precios":"Descargar PDF"}</button>
    {error && <div role="alert">{error} <a className="text-link" href={url} download>Descarga directa</a></div>}</div>;
}

export function ResearchTable({ rows }: { rows: Summary[] }) {
  if (!rows.length) return <Empty>No hay análisis para esta búsqueda.</Empty>;
  return <div className="table-scroll"><table><thead><tr><th>Instrumento</th><th>Informe</th><th>Estado</th><th>Precio</th><th>Objetiva</th><th>Subjetiva</th><th>Conjunta</th><th>Fecha</th></tr></thead>
    <tbody>{rows.map(row => <tr key={row.id}><td><a className="instrument" href={"#investigacion/" + row.id}><strong>{row.symbol}</strong>
      <small>{row.name}</small></a></td><td><a className="text-link" href={"/api/research/"+row.id+"/download/pdf"} download>PDF ↓</a>
        {row.version&&<small className="cell-sub">{row.version.replace("research-","").replace("-hub","")}</small>}
        {row.revision_of&&<a className="text-link" href={"#investigacion/"+row.revision_of}>Ver original</a>}</td>
      <td><Badge state={row.status} /></td><td>{row.price ? Number(row.price).toLocaleString("es-ES", {maximumFractionDigits:2}) + " " + row.currency : "—"}</td>
      <td className={typeof row.upside === "number" ? row.upside > 0 ? "positive" : "negative" : ""}>{valuationGap(row.upside)}</td><td>{valuationGap(row.opinion_upside)}</td><td><strong>{valuationGap(row.joint_upside)}</strong></td><td>{date(row.as_of)}</td></tr>)}</tbody></table></div>;
}
