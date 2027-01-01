import { useEffect, useState, type ReactNode } from "react";
import { Activity, ArrowDownToLine, BarChart3, Database, Globe2, Plus, RefreshCw, ShieldCheck, WalletCards } from "lucide-react";
import { api, compact, country, date, eur, follow, integer, num, type Job, type ListingResult, type MarketDepth, type Overview } from "./api";
import { Badge, Empty, ErrorBox, Loading, PageHead, Panel, ResearchTable, SearchField, useQuery } from "./components";
import { strategiesLabel } from "./manager-decisions";
import { SourceConnections,type SourceHealth } from "./manager-activity";

function Tile({ label, value, detail, icon, tone = "" }: { label: string; value: string; detail: string; icon: ReactNode; tone?: string }) {
  return <div className="tile"><header><span className={"tile-icon " + tone}>{icon}</span>{label}</header><strong>{value}</strong><small>{detail}</small></div>;
}
export function OverviewPage() {
  const result = useQuery<Overview>("/overview", 30);
  const info = result.data;
  return <>
    <PageHead title="Resumen de mercado" subtitle="Universo de inversión, investigación reciente y cartera simulada."
      action={<a className="button primary" href="#investigacion"><Plus size={17} /> Nuevo análisis</a>} />
    {result.error && <ErrorBox error={result.error} />}
    {!info ? <Loading /> : <>
      <div className="tiles">
        <Tile label="Instrumentos" value={integer.format(info.totals.instruments)} detail={integer.format(info.totals.countries) + " mercados en el índice"} icon={<Globe2 size={18} />} tone="cyan" />
        <Tile label="Análisis guardados" value={integer.format(info.totals.analyses)} detail="Evidencia y parámetros archivados" icon={<BarChart3 size={18} />} tone="violet" />
        <Tile label="Efectivo simulado" value={eur(info.account?.cash_cents)} detail={info.account?.lots ? info.account.lots + " posiciones" : "Sin posiciones abiertas"} icon={<WalletCards size={18} />} tone="green" />
        <Tile label="Trabajos en curso" value={integer.format(info.totals.pending)} detail="Cola de investigación y fuentes" icon={<Activity size={18} />} tone="amber" />
      </div>
      <div className="dashboard-grid">
        <Panel title="Cobertura por mercado" meta={<span className="quiet"><Globe2 size={15} /> Cotizaciones indexadas</span>}>
          {info.coverage.length ? <div className="coverage">{info.coverage.slice(0, 7).map(row => <div className="coverage-row" key={row.country}>
            <div><span className="market-code">{row.country}</span><span>{country(row.country)}</span></div>
            <progress max={info.coverage[0].listings} value={row.listings} aria-label={country(row.country)} />
            <b>{integer.format(row.listings)}</b>
          </div>)}</div> : <Empty>La cobertura aparecerá después de la primera sincronización.</Empty>}
        </Panel>
        <Panel title="Gestor simulado" meta={<span className="mode"><ShieldCheck size={15} /> PAPER</span>}>
          <div className="paper-summary">
            <div className="account-status"><span className={info.account?.enabled ? "status-dot ready" : "status-dot"} />
              <div><strong>{info.account?.enabled ? "Gestor activo" : info.account?.effective_authority ? "Gestor en pausa" : "Libro en solo lectura"}</strong>
                <small>{info.account?.imported_from ? "Cartera anterior importada" : "Cartera de simulación en EUR"}</small></div>
            </div>
            <dl><div><dt>Capital inicial</dt><dd>{eur(info.account?.initial_cents)}</dd></div>
              <div><dt>Efectivo disponible</dt><dd>{eur(info.account?.available_cents)}</dd></div>
              <div><dt>Posiciones abiertas</dt><dd>{info.account?.lots ?? "—"}</dd></div></dl>
            <a className="button inset" href="#gestor">Acceder al gestor</a>
          </div>
        </Panel>
      </div>
      <Panel title="Investigación reciente" meta={<a className="text-link" href="#investigacion">Ver investigación</a>}>
        <ResearchTable rows={info.recent} />
      </Panel>
    </>}
  </>;
}

export function UniversePage({ initial }: { initial: string }) {
  const [query, setQuery] = useState(initial);
  const [term, setTerm] = useState(initial);
  const [market, setMarket] = useState("");
  const [offset, setOffset] = useState(0);
  const [searching, setSearching] = useState<Job>();
  const [error, setError] = useState("");
  const [expanded, setExpanded] = useState(false);
  useEffect(() => {
    const id = setTimeout(() => { setTerm(query); setOffset(0); }, 250);
    return () => clearTimeout(id);
  }, [query]);
  const result = useQuery<ListingResult>(`/instruments?q=${encodeURIComponent(term)}&offset=${offset}${market ? "&country="+market : ""}`);
  const markets = useQuery<{country:string;listings:number}[]>("/markets");
  const depth = useQuery<MarketDepth|null>("/markets/depth?cached=true",60);
  function openSymbol(symbol:string) {
    window.location.hash="#investigacion/ticker/"+encodeURIComponent(symbol);
  }
  async function expand(value=term,signal=AbortSignal.timeout(150_000)) {
    if (!value.trim()) return;
    setError(""); setExpanded(false);
    try {
      const path = "/instruments?q="+encodeURIComponent(value.trim())+(market ? "&country="+market : "");
      const initial = await api<ListingResult>(path,undefined,signal);
      if (initial.exact_symbol) { openSymbol(initial.exact_symbol); return; }
      const queued = await api<Job>("/instruments/expand", { q: value.trim() },signal);
      setSearching(queued);
      await follow(queued.id, setSearching, signal);
      const fresh = await api<ListingResult>(path,undefined,signal);
      if (fresh.exact_symbol) { openSymbol(fresh.exact_symbol); return; }
      setExpanded(true);
      result.reload();
    } catch (e) { if ((e as Error).name!=="AbortError") {setError((e as Error).message); setSearching(undefined);} }
  }
  useEffect(() => {
    if (!initial) return;
    const ctrl = new AbortController();
    void expand(initial,ctrl.signal);
    return () => ctrl.abort();
  }, [initial]);
  return <>
    <PageHead title="Universo" subtitle="Busca por empresa, ticker, ISIN, CIK o LEI. Elige la cotización o abre el dossier de la entidad legal." />
    {depth.data && <div className="tiles">
      <Tile label="Cotizaciones indexadas" value={integer.format(depth.data.listings)} detail={`${depth.data.markets} mercados observados`} icon={<Globe2 size={17} />} />
      <Tile label="Precios fechados" value={integer.format(depth.data.dated_quotes)} detail={`Últimos 7 días${depth.data.dated_quote_target?` · objetivo ${integer.format(depth.data.dated_quote_target)}`:""}${depth.data.captured_at?` · ${date(depth.data.captured_at)}`:""}`} icon={<Activity size={17} />} />
      {depth.data.registry && <Tile label="Entidades consultables" value={integer.format(depth.data.registry.entities)} detail="Entidades legales activas en GLEIF" icon={<Database size={17} />} />}
    </div>}
    <Panel title="Explorador de instrumentos" meta={<span className="quiet"><Database size={15} /> Índice local</span>}>
      <form className="toolbar" onSubmit={event=>{event.preventDefault();setTerm(query);setOffset(0);void expand(query);}}>
        <SearchField value={query} onChange={setQuery} />
        <label><span className="sr-only">Mercado</span><select value={market} onChange={e => { setMarket(e.target.value); setOffset(0); }}>
          <option value="">Todos los mercados</option>{(markets.data || []).map(item => <option key={item.country} value={item.country}>{country(item.country)}</option>)}</select></label>
        <button className="button secondary" disabled={!query.trim() || !!searching && !["DONE","FAILED"].includes(searching.state)}><RefreshCw size={16} /> Buscar y analizar</button>
      </form>
      {searching && !expanded && <div className="inline-status" role="status"><Badge state={searching.state} /> Buscando en el proveedor</div>}
      {expanded && <div className="inline-status" role="status">Búsqueda externa completada.</div>}
      {(error || result.error) && <ErrorBox error={error || result.error} />}
      {!result.data ? <Loading /> : result.data.items.length ? <>
        <div className="table-scroll"><table><thead><tr><th>Empresa / identificador</th><th>Mercado o domicilio</th><th>Moneda</th><th>ISIN / CIK / LEI</th><th>Observación</th><th /></tr></thead>
          <tbody>{result.data.items.map(row => <tr key={row.symbol}>
            <td><div className="instrument"><strong>{row.symbol.startsWith("LEI.") ? row.name : row.symbol}</strong><small>{row.symbol.startsWith("LEI.") ? "Entidad legal" : row.name}</small></div></td>
            <td><span>{country(row.country)}</span><small className="cell-sub">{row.exchange || "—"}</small></td><td>{row.currency || "—"}</td>
            <td>{row.symbol.startsWith("LEI.") ? row.symbol.slice(4) : row.isin || row.cik || "—"}</td><td>{date(row.observed_at)}</td>
            <td><a className="text-link" href={"#investigacion/ticker/" + encodeURIComponent(row.symbol)}>{row.symbol.startsWith("LEI.") ? "Generar dossier" : "Analizar"}</a></td>
          </tr>)}</tbody></table></div>
        <div className="pager"><button className="button secondary" disabled={offset === 0} onClick={() => setOffset(Math.max(0,offset-30))}>Anterior</button>
          <span>Resultados {offset+1}–{offset+result.data.items.length}</span>
          <button className="button secondary" disabled={result.data.next_offset == null} onClick={() => setOffset(result.data!.next_offset!)}>Siguiente</button></div>
      </> : <Empty>{term ? "Sin coincidencias en el índice. Amplía la búsqueda para consultar el proveedor." : "Aún no hay instrumentos indexados en este mercado."}</Empty>}
    </Panel>
  </>;
}

type ActivityData = {
  jobs: Job[];
  decisions: { key:string; symbol:string; analysis_id:string; at:string; status:string;
    reasons:{code:string;state?:string;actual?:number;required?:number}[];
    evidence?:{strategy?:string;strategies?:{strategy:string;eligible:boolean;reasons:{code:string}[]}[]} }[];
  sources: SourceHealth[];
  coverage: { value:{country:string;rows:number;provider_total:number;offset:number;next_offset:number};updated_at:string }[];
};
const workNames: Record<string, string> = { manage:"Revisión del gestor", research:"Investigación", universe:"Universo", dispatch:"Planificación", paper:"Compra simulada", matrix:"Matriz", backtest:"Backtest", sell:"Venta simulada", mark:"Actualización de cotizaciones" };
export function ActivityPage() {
  const { data, error, reload } = useQuery<ActivityData>("/activity?compact=true", 15);
  const [tab, setTab] = useState("decisiones");
  return <>
    <PageHead title="Actividad" subtitle="Decisiones del gestor, cola de ejecución y disponibilidad de proveedores."
      action={<button className="button secondary" onClick={reload}><RefreshCw size={16} /> Actualizar</button>} />
    {error && <ErrorBox error={error} />}{!data ? <Loading /> : <>
      <div className="tabs" aria-label="Actividad">{["decisiones","trabajos","fuentes"].map(t => <button className={tab === t ? "selected" : ""} key={t} onClick={() => setTab(t)}>{t[0].toUpperCase()+t.slice(1)}</button>)}</div>
      {tab === "decisiones" && <Panel title="Diario de decisiones">
        {!data.decisions.length ? <Empty>El diario se llenará con las decisiones de la investigación programada.</Empty> :
          <div className="table-scroll"><table><thead><tr><th>Instrumento</th><th>Decisión</th><th>Estrategia</th><th>Motivo</th><th>Fecha</th></tr></thead><tbody>
            {data.decisions.map(item => <tr key={item.key}><td><a className="text-link" href={"#investigacion/"+item.analysis_id}>{item.symbol}</a></td><td><Badge state={item.status} /></td>
              <td>{item.evidence?.strategy ? strategiesLabel[item.evidence.strategy] : "—"}</td>
              <td>{item.reasons.length ? <details><summary>{item.reasons.length} controles</summary><ul className="reason-list">{item.reasons.map((r,i) => <li key={i}><span>{r.code.replaceAll("_"," ").toLowerCase()}</span>{r.state && <Badge state={r.state} />} {typeof r.actual === "number" && typeof r.required === "number" && <small>{num(r.actual)} / {num(r.required)}</small>}</li>)}</ul></details> : "Controles superados"}</td>
              <td>{date(item.at)}</td></tr>)}
          </tbody></table></div>}
      </Panel>}
      {tab === "trabajos" && <Panel title="Cola persistente">
        {!data.jobs.length ? <Empty>Sin trabajos.</Empty> : <div className="table-scroll"><table><thead>
          <tr><th>Trabajo</th><th>Estado</th><th>Intentos</th><th>Hora próxima</th><th>Detalle</th></tr></thead><tbody>
            {data.jobs.map(j => <tr key={j.id}><td>{workNames[j.kind] || j.kind}<small className="cell-sub">{j.symbol || j.country || j.id.slice(0,8)}</small></td>
              <td><Badge state={j.state} /></td><td>{j.attempts}</td><td>{j.state === "RETRY" ? date(j.due_at) : "—"}</td><td>{j.error || "—"}</td></tr>)}
          </tbody></table></div>}
      </Panel>}
      {tab === "fuentes" && <>
        <SourceConnections sources={data.sources}/>
        <Panel title="Recorrido regional">
          {!data.coverage.length ? <Empty>El primer lote regional aún está pendiente.</Empty> : <div className="table-scroll"><table><thead>
            <tr><th>Mercado</th><th>Lote recuperado</th><th>Universo declarado por el proveedor</th><th>Fecha</th></tr></thead><tbody>
            {data.coverage.map((c,i) => <tr key={i}><td>{country(c.value.country)}</td><td>{c.value.rows}</td><td>{compact.format(c.value.provider_total)}</td><td>{date(c.updated_at)}</td></tr>)}
          </tbody></table></div>}
        </Panel>
      </>}
    </>}
  </>;
}

type ArchiveEntry = { id:string; kind:string; symbol?:string; captured_at?:string };
export function ArchivePage() {
  const [q,setQ] = useState("");
  const [offset,setOffset] = useState(0);
  const result = useQuery<{items:ArchiveEntry[];next_offset?:number}>(`/archive?q=${encodeURIComponent(q)}&offset=${offset}`);
  return <>
    <PageHead title="Archivo" subtitle="Análisis e informes importados de la terminal anterior." />
    <Panel title="Archivos disponibles">
      <div className="toolbar"><SearchField value={q} onChange={v => { setQ(v); setOffset(0); }} placeholder="Buscar por símbolo o tipo" /></div>
      {result.error && <ErrorBox error={result.error} />}
      {!result.data ? <Loading /> : !result.data.items.length ? <Empty>No se encontraron archivos.</Empty> : <>
        <div className="table-scroll"><table><thead><tr><th>Símbolo</th><th>Archivo</th><th>Fecha</th><th /></tr></thead><tbody>
          {result.data.items.map(item => <tr key={item.id}><td>{item.symbol || "—"}</td><td>{item.kind.replace(/^(report|journal):/,"")}</td><td>{date(item.captured_at)}</td>
            <td><a className="button secondary small" href={"/api/archive/"+item.id}><ArrowDownToLine size={15} /> Descargar</a></td></tr>)}
        </tbody></table></div>
        <div className="pager"><button className="button secondary" disabled={!offset} onClick={() => setOffset(offset-40)}>Anterior</button><button className="button secondary" disabled={result.data.next_offset == null} onClick={() => setOffset(result.data!.next_offset!)}>Siguiente</button></div>
      </>}
    </Panel>
  </>;
}
