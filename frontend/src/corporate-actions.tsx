import { useState, type FormEvent } from "react";
import { api, date, eur } from "./api";
import { Empty, ErrorBox, Panel, useQuery } from "./components";

type Accrual = { id:string; symbol:string; at:string; amount_cents:number };
type Actions = { receivables:Accrual[]; pending:{key:string;value:{pending:{reason:string;effective_at:string}[]}}[] };

function Payment({ accrual,onPaid }: {accrual:Accrual;onPaid:()=>void}) {
  const [amount,setAmount] = useState((accrual.amount_cents/100).toFixed(2));
  const [paidAt,setPaidAt] = useState("");
  const [source,setSource] = useState("");
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  async function submit(event:FormEvent) {
    event.preventDefault();setBusy(true);setError("");
    try {
      await api("/portfolio/dividend-payment",{accrual_id:accrual.id,gross_eur_cents:Math.round(Number(amount)*100),
        payment_at:new Date(paidAt).toISOString(),source});
      onPaid();
    } catch(e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }
  return <details><summary>Registrar pago verificado de {accrual.symbol}</summary>
    <p className="muted">Registra el importe bruto en euros del cobro comprobado. La reserva fiscal de la simulación se calcula por separado. La fecha exdividendo no acredita el pago.</p>
    <form className="research-form" onSubmit={submit}>
      <label>Importe bruto (EUR)<input type="number" min="0" step="0.01" value={amount} onChange={e=>setAmount(e.target.value)} required/></label>
      <label>Fecha y hora local de pago<input type="datetime-local" value={paidAt} onChange={e=>setPaidAt(e.target.value)} required/></label>
      <label>Fuente del pago<input type="url" value={source} onChange={e=>setSource(e.target.value)} placeholder="https://…" required/></label>
      <button className="button secondary" disabled={busy}>Registrar cobro</button>
    </form>{error && <ErrorBox error={error}/>}
  </details>;
}

export function CorporateActions({canWrite,onChanged}:{canWrite:boolean;onChanged:()=>void}) {
  const view = useQuery<Actions>("/portfolio/corporate-actions",15);
  const data = view.data;
  if (!view.error && !data?.pending.length && !data?.receivables.length) return null;
  return <Panel title="Eventos corporativos y dividendos">
    {view.error && <ErrorBox error={view.error}/>}
    {data?.pending.map(item=><p className="muted" key={item.key}>{item.key.replace("actions:","")} · Conciliación pendiente. La valoración y las operaciones quedan bloqueadas para evitar usar unidades incorrectas.</p>)}
    {data?.receivables.map(accrual=><article className="panel-body" key={accrual.id}>
      <p><strong>{accrual.symbol}</strong> · {eur(accrual.amount_cents)} por cobrar · Derecho del {date(accrual.at)}</p>
      {canWrite ? <Payment accrual={accrual} onPaid={()=>{view.reload();onChanged();}}/> : <p className="muted">Cobro pendiente de verificar.</p>}
    </article>)}
    {data && !data.pending.length && !data.receivables.length && <Empty>No hay eventos pendientes.</Empty>}
  </Panel>;
}
