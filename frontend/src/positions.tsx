import { useEffect, useRef, useState, type FormEvent } from "react";
import { ArrowDownToLine, ChevronRight, X } from "lucide-react";
import { api, country, date, eur, follow, integer, pc, type Job } from "./api";
import { Badge, Empty, ErrorBox, Loading, Panel, SearchField, useQuery } from "./components";
import { DecisionThesis, REASONS, type DecisionDocument, type ManagerDecision } from "./manager-decisions";

type Quote = { price: string; currency: string; observed_at: string; retrieved_at?: string; provider: string; symbol?: string;
  last_regular_close_date?:string|null };
type Fx = { eur_per_unit: string; date: string; source: string };

export type Position = {
  symbol: string; name: string; country?: string; units: number; lot_count: number;
  cost_cents: number; value_cents: number | null; unrealized_cents: number | null;
  return_on_cost: number | null; nav_weight: number | null;
  quote: Quote | null; fx: Fx | null; status: string;
  exchange?: string; isin?: string; reference_symbol?: string; native_quote?: Quote|null;
  opened_at?:string|null; closed_at?:string; directed_units?:number;
  listings?: Position[];
};

export type PortfolioNav = {
  initial_cents: number; cash_cents: number; available_cents: number; reserved_cents: number;
  nav_cents: number | null; net_nav_cents: number | null; net_result_cents: number | null;
  observed_holdings_cents: number; cost_cents: number; unrealized_cents: number | null; realized_cents: number | null;
  cumulative_return: number | null; drawdown: number | null; oldest_quote?: string;
  captured_at: string; missing: string[]; stale: string[]; complete: boolean;
  allocation_ready?: boolean; reference_buffers?: Record<string,number>;
  positions?: MarkedLot[];
  dividend_receivables_cents?: number;
  reserve_shortfall_cents?: number;
  reconciliation?: {
    buy_debits_cents: number; sell_credits_cents: number; paid_dividends_cents: number;
    recorded_fees_cents: number; realized_gains_cents: number; realized_losses_cents: number;
    cash_difference_cents: number | null; pnl_difference_cents: number | null;
    sales_without_pnl: number; movements_without_cash: number;
  };
};

type MarkedLot = Pick<Position,"symbol"|"units"|"cost_cents"|"value_cents"|"quote"|"fx"|"status">;
export type PositionLot = { id: string; symbol: string; units: number; cost_cents: number; region: string; style: string;
  analysis_ref: string; opened_at?:string; entry_execution?:string };
export type Movement = { id: string; symbol: string; at: string; kind: string; amount_cents: number; cash_amount_cents?: number; payload: {
  quantity?: number; fees_cents?: number; realized_pnl_cents?: number; reasons?:string[];
  execution?:string; analysis_id?:string;
} };
type ClosedPosition={symbol:string;name:string;closed_at:string;realized_cents:number|null;sales:number};

export type PositionDetail = {
  position: Position;
  realized_cents?: number | null;
  lots: PositionLot[];
  movements: Movement[];
  latest_decision?: { analysis_id?: string; at: string; document: DecisionDocument };
};

export function positionsFromNav(nav?:PortfolioNav|null): Position[] {
  const groups = new Map<string,MarkedLot[]>();
  for (const lot of nav?.positions ?? []) {
    const lots = groups.get(lot.symbol) ?? [];
    lots.push(lot);
    groups.set(lot.symbol,lots);
  }
  return Array.from(groups, ([symbol,lots]) => {
    const cost = lots.reduce((sum,lot) => sum+lot.cost_cents,0);
    const value = lots.some(lot => lot.value_cents == null) ? null :
      lots.reduce((sum,lot) => sum+(lot.value_cents ?? 0),0);
    const pnl = value == null ? null : value-cost;
    return {symbol,name:symbol,units:lots.reduce((sum,lot) => sum+lot.units,0),lot_count:lots.length,
      cost_cents:cost,value_cents:value,unrealized_cents:pnl,return_on_cost:pnl != null && cost ? pnl/cost : null,
      nav_weight:value != null && nav?.net_nav_cents != null && nav.net_nav_cents > 0 ? value/nav.net_nav_cents : null,
      quote:lots[0].quote,fx:lots[0].fx,status:lots[0].status};
  }).sort((a,b) => (b.value_cents ?? b.cost_cents)-(a.value_cents ?? a.cost_cents) || a.symbol.localeCompare(b.symbol));
}

export function availablePosition(position:Position, lots:PositionLot[], events:Movement[], decisions:ManagerDecision[]): PositionDetail {
  const movements = events.filter(event => event.symbol === position.symbol);
  const sales = movements.filter(event => event.kind === "SELL");
  return { position, lots:lots.filter(lot => lot.symbol === position.symbol), movements,
    latest_decision:decisions.find(row => row.symbol === position.symbol),
    realized_cents:events.length < 50 && sales.every(event => event.payload.realized_pnl_cents != null)
      ? sales.reduce((sum,event) => sum+(event.payload.realized_pnl_cents ?? 0),0) : undefined };
}

const STATUS: Record<string,string> = {
  SESSION: "Último precio publicado", LAST_CLOSE: "Último cierre",
  STALE: "Cotización antigua", MISSING: "Sin valoración",
  CROSS_LISTING_REFERENCE: "Valoración con referencia de otro mercado",
};
const priceStatus = (row:Position) => row.status==="LAST_CLOSE" && !row.quote?.last_regular_close_date
  ? "Último precio publicado" : STATUS[row.status];
const quotePrice = new Intl.NumberFormat("es-ES",{maximumFractionDigits:4});
const unitPrice = (quote?:Quote|null)=>quote ? `${quotePrice.format(Number(quote.price))} ${quote.currency}` : "—";
const tone = (value?: number | null) => value == null || value === 0 ? "" : value > 0 ? "positive" : "negative";
const signedEur = (value?: number | null) => value == null ? "—" : (value > 0 ? "+" : "") + eur(value);
const signedPc = (value?: number | null) => (value != null && value > 0 ? "+" : "") + pc(value);
const positionPath = (symbol: string) => "/portfolio/positions/" + encodeURIComponent(symbol);

export function PortfolioBalances({ nav, initialCents }: { nav: PortfolioNav; initialCents?: number }) {
  const initial = nav.initial_cents ?? initialCents;
  const available = nav.available_cents ?? Math.max(0, nav.cash_cents-nav.reserved_cents);
  const netResult = nav.net_result_cents ?? (nav.net_nav_cents != null && initial != null ? nav.net_nav_cents-initial : null);
  const pendingDividends = nav.dividend_receivables_cents ?? 0;
  const book = nav.reconciliation;
  const total = nav.missing.length ? null : nav.cash_cents+nav.observed_holdings_cents;
  const cashBreakdown = [
    { label: "Efectivo disponible", amount: available, className: "cash-available" },
    { label: "Efectivo reservado", amount: Math.min(nav.cash_cents,nav.reserved_cents), className: "cash-reserved" },
    { label: nav.missing.length ? "Valor de las posiciones con precio" : "Valor de las posiciones",
      amount: nav.observed_holdings_cents, className: "cash-invested" },
    ...(pendingDividends ? [{label:"Dividendos por cobrar",amount:pendingDividends,className:"cash-reserved"}] : []),
  ];
  const results = [
    { label: "Valor neto con ajustes", amount: nav.net_nav_cents, note: "Con dividendos pendientes y reserva fiscal" },
    { label: "Resultado neto acumulado", amount: netResult, note: signedPc(nav.cumulative_return) },
    { label: "Resultado realizado", amount: nav.realized_cents, note: "Ventas, incluidas las parciales" },
    { label: "Resultado latente", amount: nav.unrealized_cents, note: nav.stale.length ? "Incluye precios antiguos o de referencia" : "Posiciones abiertas" },
    ...(book ? [{label:"Dividendos cobrados",amount:book.paid_dividends_cents,note:"Abonados en efectivo"}] : []),
    { label: "Dividendos por cobrar", amount: pendingDividends, note: "Pendientes de abono" },
    { label: "Reserva fiscal simulada", amount: -nav.reserved_cents, note: "Deducida del patrimonio neto" },
  ];
  return <div className="dashboard-grid equal portfolio-balances">
    <Panel title="Valor y rentabilidad" meta={<span className="quiet">{nav.missing.length ? "Valoración parcial" : nav.stale.length ? "Precios antiguos" : "EUR"}</span>}>
      <div className="panel-body">
        <div className="portfolio-total"><span>Patrimonio total</span><strong>{eur(total)}</strong></div>
        <dl className="portfolio-breakdown">
          {results.map(row => <div key={row.label}><dt>{row.label}<small>{row.note}</small></dt>
            <dd className={tone(row.amount)}>{signedEur(row.amount)}</dd></div>)}
          <div><dt>Caída desde máximo</dt><dd className={tone(nav.drawdown)}>{pc(nav.drawdown)}</dd></div>
        </dl>
        {book && <details><summary>Desglose de ventas</summary><dl className="portfolio-breakdown">
          <div><dt>Ganancias realizadas registradas</dt><dd className="positive">{signedEur(book.realized_gains_cents)}</dd></div>
          <div><dt>Pérdidas realizadas registradas</dt><dd className="negative">{signedEur(book.realized_losses_cents)}</dd></div>
          {!!book.sales_without_pnl && <div><dt>Ventas sin resultado documentado</dt><dd>{book.sales_without_pnl}</dd></div>}
          {!!book.pnl_difference_cents && <div><dt>Diferencia del resultado por conciliar</dt><dd>{signedEur(book.pnl_difference_cents)}</dd></div>}
        </dl></details>}
      </div>
    </Panel>
    <Panel title="Efectivo y exposición" meta={<span className="quiet">EUR</span>}>
      <div className="panel-body">
        <div className="portfolio-total"><span>Efectivo total</span><strong>{eur(nav.cash_cents)}</strong></div>
        <dl className="portfolio-breakdown">
          {cashBreakdown.map(row => <div className="portfolio-allocation" key={row.label}>
            <dt>{row.label}</dt><dd>{eur(row.amount)}</dd>
            {nav.nav_cents != null && nav.nav_cents > 0 &&
              <progress className={row.className} aria-label={row.label} max={nav.nav_cents} value={row.amount}/>}
          </div>)}
          {!!nav.reserve_shortfall_cents && <div><dt>Reserva fiscal sin cubrir</dt><dd>{eur(nav.reserve_shortfall_cents)}</dd></div>}
        </dl>
        {book && <details><summary>Conciliación del efectivo</summary><dl className="portfolio-breakdown">
          <div><dt>Capital inicial</dt><dd>{eur(initial)}</dd></div>
          <div><dt>Compras con comisiones</dt><dd>{signedEur(-book.buy_debits_cents)}</dd></div>
          <div><dt>Ventas netas de comisiones</dt><dd>{signedEur(book.sell_credits_cents)}</dd></div>
          <div><dt>Dividendos cobrados</dt><dd>{signedEur(book.paid_dividends_cents)}</dd></div>
          <div><dt>Comisiones registradas<small>Ya incluidas en compras y ventas</small></dt><dd>{eur(book.recorded_fees_cents)}</dd></div>
          <div><dt>Diferencia por conciliar</dt><dd>{signedEur(book.cash_difference_cents)}</dd></div>
          {!!book.movements_without_cash && <div><dt>Movimientos sin importe documentado</dt><dd>{book.movements_without_cash}</dd></div>}
        </dl></details>}
      </div>
    </Panel>
  </div>;
}

export function OpenPositions({positions,onSelect,revision}:{
  positions:Position[];onSelect:(symbol:string)=>void;revision?:string
}) {
  const [filter,setFilter]=useState("");
  const [showClosed,setShowClosed]=useState(false);
  const closed=useQuery<ClosedPosition[]>(showClosed?"/portfolio/closed-positions":null,30,revision);
  const listings=positions.flatMap(row=>row.listings??[row]).sort((a,b)=>
    (b.value_cents??b.cost_cents)-(a.value_cents??a.cost_cents)||a.symbol.localeCompare(b.symbol));
  const matches=(row:{symbol:string;name:string})=>`${row.symbol} ${row.name}`.toLocaleLowerCase().includes(filter.trim().toLocaleLowerCase());
  const rows=listings.filter(matches);
  const closedRows=closed.data?.filter(matches);
  return <Panel title="Posiciones" meta={<span className="quiet">{listings.length} cotizaciones abiertas</span>}>
    <div className="positions-toolbar"><div className="position-switch" role="group" aria-label="Estado de las posiciones">
      <button type="button" className={!showClosed?"selected":""} aria-pressed={!showClosed} onClick={()=>setShowClosed(false)}>Abiertas</button>
      <button type="button" className={showClosed?"selected":""} aria-pressed={showClosed} onClick={()=>setShowClosed(true)}>Cerradas</button>
    </div><SearchField value={filter} onChange={setFilter} placeholder="Buscar en posiciones"/></div>
    {showClosed ? closed.error ? <ErrorBox error={closed.error}/> : !closedRows ? <Loading/> : closedRows.length ?
      <div className="table-scroll"><table className="position-table"><thead><tr>
        <th>Empresa</th><th>Última venta</th><th>Ventas registradas</th><th>Resultado realizado histórico</th>
      </tr></thead><tbody>{closedRows.map(row=><tr key={row.symbol}><td><button className="position-link" type="button" aria-haspopup="dialog"
        onClick={()=>onSelect(row.symbol)}><span><strong>{row.symbol}</strong><small>{row.name}</small></span><ChevronRight size={16}/></button></td>
        <td>{date(row.closed_at)}</td><td>{integer.format(row.sales)}</td>
        <td className={tone(row.realized_cents)}>{signedEur(row.realized_cents)}</td></tr>)}</tbody></table></div> :
      <Empty>{filter?"Sin coincidencias.":"Sin posiciones cerradas."}</Empty> :
    rows.length ? <div className="table-scroll"><table className="position-table"><thead><tr>
      <th>Empresa</th><th>Acciones</th><th>Coste con gastos</th><th>Última cotización</th><th>Valor actual</th><th>Peso neto</th><th>Resultado latente</th>
    </tr></thead><tbody>{rows.map(row => <tr key={row.symbol} onClick={() => onSelect(row.symbol)}>
      <td><button className="position-link" type="button" aria-haspopup="dialog" onClick={event => {
        event.stopPropagation();
        onSelect(row.symbol);
      }}><span><strong>{row.symbol}</strong>{row.name !== row.symbol && <small>{row.name}</small>}
        {row.isin&&<small>{row.isin}</small>}</span><ChevronRight size={16}/></button></td>
      <td>{integer.format(row.units)}{row.directed_units ? <small className="cell-sub">{integer.format(row.directed_units)} por orden tuya</small> : null}</td>
      <td>{eur(row.cost_cents)}<small className="cell-sub">{quotePrice.format(row.cost_cents/100/row.units)} €/acción</small></td>
      <td>{unitPrice(row.quote)}<small className="cell-sub">{row.reference_symbol&&row.quote?.symbol ? `${row.quote.symbol} · ` : ""}{date(row.quote?.observed_at)}</small></td>
      <td>{eur(row.value_cents)}<small className={"cell-sub" + (row.status === "STALE" ? " quote-stale" : "")}>{priceStatus(row)}</small></td>
      <td>{pc(row.nav_weight)}{row.nav_weight != null &&
        <progress aria-hidden="true" max={1} value={row.nav_weight}/>}</td>
      <td className={tone(row.unrealized_cents)}><strong>{signedEur(row.unrealized_cents)}</strong>
        <small className={tone(row.return_on_cost) || "muted"}>{signedPc(row.return_on_cost)}</small></td>
    </tr>)}</tbody></table></div> : <Empty>{filter?"Sin coincidencias.":"Sin posiciones abiertas."}</Empty>}
  </Panel>;
}

export function PositionDialog({ symbol, listings, onMarketSelect, fallback, canSell, close, onSold, revision }: {
  symbol: string; listings?: Position[]; onMarketSelect?: (symbol:string)=>void;
  fallback?: PositionDetail; canSell: boolean; close: () => void; onSold: () => void; revision?: string;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const path = positionPath(symbol);
  const result = useQuery<PositionDetail>(fallback ? null : path+"?include_closed=true", 15, revision);
  const [selling,setSelling] = useState(false);
  const [pending,setPending] = useState(false);
  const [error,setError] = useState("");
  const [job,setJob] = useState<Job>();
  useEffect(() => { dialog.current?.showModal(); }, []);
  const detail = result.data ?? fallback;
  const position = detail?.position;
  const analysis = detail?.latest_decision?.analysis_id;
  function downloadAvailable() {
    const file = new Blob([JSON.stringify({ mode:"PAPER", currency:"EUR",
      scope:"CURRENT_LOTS_RECENT_MOVEMENTS_LATEST_DECISION", ...fallback },null,2)],{type:"application/json"});
    const url = URL.createObjectURL(file);
    const link = window.document.createElement("a");
    link.href = url;
    link.download = "posicion-" + symbol + "-datos-disponibles.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url),1000);
  }
  async function sell(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setPending(true);
    const data = new FormData(event.currentTarget);
    try {
      const queued = await api<Job>("/portfolio/exit",{
        symbol, units:Number(data.get("units")), request_id:crypto.randomUUID(),
      });
      setJob(queued);
      await follow(queued.id,setJob,AbortSignal.timeout(180000));
      onSold();
      close();
    } catch(e) { setError((e as Error).message); }
    finally { setPending(false); }
  }
  return <dialog ref={dialog} className="position-dialog" aria-labelledby="position-title" onClose={close}>
    <header className="position-dialog-head">
      <div><h2 id="position-title">{symbol}</h2>{position?.name !== symbol && <span>{position?.name}</span>}</div>
      <div className="position-dialog-actions">
        {position && (fallback ?
          <button className="button secondary small" type="button" onClick={downloadAvailable}><ArrowDownToLine size={15}/> Descargar datos disponibles</button> :
          <a className="button secondary small" href={"/api" + path + "/download?include_closed=true"}><ArrowDownToLine size={15}/> Descargar datos</a>)}
        <button className="button secondary small" type="button" aria-label="Cerrar ficha" onClick={() => dialog.current?.close()}><X size={18}/></button>
      </div>
    </header>
    {listings && <div className="toolbar"><label>Mercado del lote <select value={symbol} onChange={e=>onMarketSelect?.(e.target.value)}>
      {listings.map(item=><option key={item.symbol} value={item.symbol}>{item.symbol} · {integer.format(item.units)} acciones</option>)}
    </select></label></div>}
    {result.error ? <div className="panel-body"><ErrorBox error={result.error}/></div> : !detail || !position ? <Loading/> : <>
      <div className="panel-body">
        <dl className="metrics">
          <div><dt>Acciones</dt><dd>{integer.format(position.units)}</dd></div>
          {position.units>0&&<div><dt>Coste medio por acción</dt><dd>{quotePrice.format(position.cost_cents/100/position.units)} €</dd></div>}
          <div><dt>Coste abierto</dt><dd>{eur(position.cost_cents)}</dd></div>
          <div><dt>Valor actual</dt><dd>{eur(position.value_cents)}</dd></div>
          <div><dt>Resultado latente</dt><dd className={tone(position.unrealized_cents)}>{signedEur(position.unrealized_cents)} · {signedPc(position.return_on_cost)}</dd></div>
          <div><dt>Resultado realizado histórico</dt><dd className={tone(detail.realized_cents)}>{signedEur(detail.realized_cents)}</dd></div>
          <div><dt>Peso actual</dt><dd>{pc(position.nav_weight)}</dd></div>
          {detail.latest_decision?.document.target_weight != null &&
            <div><dt>Peso objetivo en última revisión</dt><dd>{pc(detail.latest_decision.document.target_weight)}</dd></div>}
          {position.country && <div><dt>País</dt><dd>{country(position.country)}</dd></div>}
          {position.status==="CLOSED" ? <div><dt>Posición cerrada</dt><dd>{date(position.closed_at)}</dd></div> : <div><dt>Cotización</dt><dd>{unitPrice(position.quote)}</dd>
            <small className="cell-sub">{priceStatus(position)} · {date(position.quote?.observed_at)}</small>
            {position.quote?.retrieved_at && <small className="cell-sub">Consultada {date(position.quote.retrieved_at)} · {position.quote.provider}</small>}</div>}
          {position.reference_symbol && <div><dt>Último precio de {symbol}</dt><dd>{unitPrice(position.native_quote)}</dd>
            <small className="cell-sub">{date(position.native_quote?.observed_at)} · valoración con {position.reference_symbol}</small></div>}
          {position.fx && position.quote?.currency !== "EUR" && <div><dt>EUR por {position.quote?.currency}</dt>
            <dd>{Number(position.fx.eur_per_unit).toLocaleString("es-ES",{maximumSignificantDigits: 6})}</dd>
            <small className="cell-sub">{date(position.fx.date)} · {position.fx.source.startsWith("https://") ?
              <a className="text-link" href={position.fx.source} target="_blank" rel="noreferrer">Fuente</a> : position.fx.source}</small></div>}
        </dl>
        <div className="position-dialog-actions position-research">
          {canSell && position.units>0 && !selling && <button type="button" className="button secondary small" onClick={() => setSelling(true)}>Vender en simulación</button>}
        </div>
        {selling && <>
          {error && <ErrorBox error={error}/>}
          <form className="lab-form position-sale" onSubmit={sell}>
            <label>Acciones que vender<input name="units" type="number" min="1" max={position.units} defaultValue={position.units} required /></label>
            <button className="button primary" disabled={pending || !canSell}>Registrar venta simulada</button>
            <button type="button" className="button secondary" disabled={pending} onClick={() => setSelling(false)}>Cancelar</button>
          </form>
          {job && pending && <div className="inline-status" role="status"><Badge state={job.state}/> {job.error}</div>}
        </>}
      </div>
      {detail.latest_decision && <details className="position-thesis" open>
        <summary>Tesis del gestor · {date(detail.latest_decision.at)}</summary>
        <DecisionThesis document={detail.latest_decision.document} analysis={analysis} onNavigate={close}/>
      </details>}
      {detail.lots.length>0&&<><h3>Lotes abiertos</h3>
      <div className="table-scroll"><table><thead><tr><th>Entrada</th><th>Origen</th><th>Acciones</th><th>Coste con gastos</th></tr></thead>
        <tbody>{detail.lots.map(lot => <tr key={lot.id}><td>{date(lot.opened_at)}</td>
          <td>{lot.entry_execution==="USER_SCHEDULED_PAPER_BUY"?"Orden tuya":lot.opened_at?"Compra del gestor":"Lote importado"}</td>
          <td>{integer.format(lot.units)}</td><td>{eur(lot.cost_cents)}</td></tr>)}</tbody>
      </table></div></>}
      <h3>Movimientos de la posición</h3>
      {detail.movements.length ? <div className="table-scroll"><table><thead><tr>
        <th>Fecha</th><th>Operación y motivo</th><th>Acciones</th><th>Cargo / abono</th><th>Gastos</th><th>Resultado realizado</th>
      </tr></thead><tbody>{detail.movements.map(row => <tr key={row.id}>
        <td>{date(row.at)}</td><td>{row.kind === "BUY" ? "Compra" : row.kind === "SELL" ? "Venta" : row.kind}
          {row.payload.reasons?.length ? <small className="cell-sub">{row.payload.reasons.map(reason=>REASONS[reason]??reason).join(" · ")}</small> : null}</td>
        <td>{row.payload.quantity ?? "—"}</td><td>{eur(row.cash_amount_cents ?? row.amount_cents)}</td><td>{eur(row.payload.fees_cents)}</td>
        <td className={tone(row.payload.realized_pnl_cents)}>{signedEur(row.payload.realized_pnl_cents)}</td>
      </tr>)}</tbody></table></div> : <Empty>Sin movimientos registrados.</Empty>}
    </>}
  </dialog>;
}
