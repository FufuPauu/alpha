import {useState} from "react";
import {api,date,eur,num} from "./api";
import {Empty,ErrorBox,Panel,useQuery} from "./components";

type Document={event_id:string;at:string;symbol:string;side:string;quantity:number;amount_cents:number;fill_eur?:string;
  action_type?:{code:string;label:string};
  fees_cents?:number;realized_pnl_cents?:number;reasons:string[];analysis_id?:string;provenance:string;
  learning_at_decision:{status:string;adjustment?:number};learning_followup:{status:string};
  thesis?:{status:string};decision_context?:{current_units?:number;target_units?:number;current_weight?:number;target_weight?:number}};
type Trade={event_id:string;document:Document;display_action?:{code:string;label:string};integrity_verified:boolean;
  outcomes:{horizon:number;active_return:number;status:string;decision_comparison?:{
    comparison:string;advantage_cents:number;reinvestment?:{symbol:string}}}[]};
type EmailConfig={enabled:boolean;host:string;port:number;username:string;recipient:string;sender:string;password_configured:boolean;ready:boolean};

export function TradeInbox(){
  const q=useQuery<{notifications:{id:string;read_at:string|null;document:Document}[];unread:number;email_delivery:{state:string;n:number}[]}>("/portfolio/notifications",10);
  const [error,setError]=useState("");
  async function read(){try{await api("/portfolio/notifications/read",{ids:q.data?.notifications.filter(n=>!n.read_at).map(n=>n.id)||[]});q.reload();}catch(e){setError(String(e));}}
  if(!q.data?.unread&&!q.error)return null;
  return <Panel title={`Avisos de operaciones · ${q.data?.unread??0} sin leer`} meta={<button className="button secondary small" onClick={read}>Marcar como leídos</button>}>
    <div className="panel-body">{(error||q.error)&&<ErrorBox error={error||q.error}/>}
      {q.data?.notifications.filter(n=>!n.read_at).slice(0,5).map(n=><p key={n.id}><strong>{n.document.action_type?.label??(n.document.side==="BUY"?"Compra":"Venta")} · simulación · {n.document.symbol} · {n.document.quantity} acciones · {eur(n.document.amount_cents)}</strong>
        <small className="cell-sub">{n.document.reasons.join(". ")}</small><small className="cell-sub">{date(n.document.at)} · Expediente completo en Actividad</small></p>)}
    </div>
  </Panel>;
}

export function TradeJournal(){
  const [limit,setLimit]=useState(50);
  const q=useQuery<{trades:Trade[];learning:{status:string;validated_cohorts:number;executed_models?:number;executed_input_trades?:number;
    sale_models?:number;sale_input_trades?:number}}>(`/portfolio/trade-journal?limit=${limit}`,30);
  return <Panel title="Compras y ventas: motivos, costes y aprendizaje" meta={<a className="text-link" href="/api/portfolio/trade-journal/download">Descargar expedientes JSON</a>}>
    <div className="panel-body">{q.error&&<ErrorBox error={q.error}/>}
      <p>Calibraciones validadas: {q.data?.learning.validated_cohorts??0}. Los resultados se evalúan a 21, 63 y 252 sesiones; una plusvalía aislada no demuestra una buena decisión.</p>
      <p>Experiencia ejecutada: {q.data?.learning.executed_input_trades??0} compras con resultado maduro disponible · {q.data?.learning.executed_models??0} modelos validados. Se entrena por separado y solo puede ajustar la utilidad dentro de límites acotados.</p>
      <p>Salidas discrecionales con evidencia madura {q.data?.learning.sale_input_trades??0}. Modelos validados {q.data?.learning.sale_models??0}.</p>
      {!q.data?.trades.length?<Empty>Todavía no hay operaciones registradas.</Empty>:<div className="table-scroll"><table><thead><tr><th>Operación</th><th>Importe y costes</th><th>Por qué y qué se aprendió</th></tr></thead><tbody>{q.data.trades.map(t=>{const d=t.document;return <tr key={t.event_id}>
        <td><strong>{t.display_action?.label??d.action_type?.label??(d.side==="BUY"?"Compra":"Venta")} · {d.symbol}</strong><small className="cell-sub">{d.quantity} acciones · {date(d.at)}</small>
          <small className="cell-sub">{t.integrity_verified?"Huella del expediente verificada":"Revisar integridad del expediente"}</small></td>
        <td>{eur(d.amount_cents)}<small className="cell-sub">Precio: {d.fill_eur??"sin detalle"} EUR · comisión {d.fees_cents==null?"sin detalle":eur(d.fees_cents)}</small>
          {d.realized_pnl_cents!=null&&<small className="cell-sub">Resultado realizado: {eur(d.realized_pnl_cents)}</small>}</td>
        <td>{d.reasons.map((r,i)=><p key={i}>{r}</p>)}<details><summary>Evidencia y seguimiento</summary>
          <p>Aprendizaje aplicado: {d.learning_at_decision.status}. Ajuste: {num(d.learning_at_decision.adjustment??0)}.</p>
          {d.decision_context&&<p>Unidades antes / objetivo: {d.decision_context.current_units??"—"} / {d.decision_context.target_units??"—"}.</p>}
          {t.outcomes.length?t.outcomes.map(o=><p key={o.horizon}>{o.horizon} sesiones · Retorno del activo frente a la referencia {(100*o.active_return).toFixed(2)} %.
            {o.decision_comparison&&<> Diferencia frente a {d.side==="BUY"?"conservar el efectivo":"mantener las acciones"} {eur(o.decision_comparison.advantage_cents)}.
              {o.decision_comparison.reinvestment&&<> Incluye la sustitución por {o.decision_comparison.reinvestment.symbol}.</>}</>}</p>):<p>Seguimiento pendiente de sesiones y datos comparables suficientes.</p>}
          {d.provenance==="RECONSTRUCTED_FROM_ORIGINAL_RECORDS"&&<p className="muted">Expediente reconstruido solo con registros originales disponibles.</p>}
          {d.analysis_id&&<a className="text-link" href={"#investigacion/"+d.analysis_id}>Análisis asociado</a>}
          <p><a className="text-link" href={"/api/portfolio/trade-journal/report?event_id="+encodeURIComponent(t.event_id)}>Descargar memoria PDF de la operación</a></p>
        </details></td></tr>;})}</tbody></table></div>}
      {limit<200&&<button className="button secondary small" onClick={()=>setLimit(200)}>Ampliar historial</button>}
    </div>
  </Panel>;
}

export function EmailAlerts(){
  const q=useQuery<EmailConfig>("/portfolio/email-notifications",30);
  const deliveries=useQuery<{email_delivery:{state:string;n:number}[]}>("/portfolio/notifications",20);
  const [edit,setEdit]=useState<EmailConfig>(),[password,setPassword]=useState(""),[message,setMessage]=useState(""),[error,setError]=useState(""),[busy,setBusy]=useState(false);
  const config=edit||q.data;
  const update=(key:keyof EmailConfig,value:string|number|boolean)=>setEdit({...config!,[key]:value});
  async function activate(){if(!config)return;setBusy(true);setError("");try{
    const r=await api<{status:string;activated:boolean}>("/portfolio/email-notifications/activate",{enabled:true,host:config.host,port:config.port,username:config.username,recipient:config.recipient,sender:config.sender,password});
    if(r.activated){setPassword("");setEdit(undefined);q.reload();setMessage("Gmail ha aceptado la autorización. Correo automático activado. No se ha enviado un mensaje de prueba.");}
    else setError(r.status==="EMAIL_CONFIGURATION_REQUIRED"?"Falta la contraseña de aplicación. Créala en Google y pégala en este formulario.":"Google no ha autorizado el envío. Comprueba que has usado una contraseña de aplicación y que corresponde a la cuenta indicada. No se ha activado ni sobrescrito la configuración.");
  }catch(e){setError(String(e));}finally{setBusy(false);}}
  async function save(){if(!config)return;setBusy(true);setError("");try{
    await api("/portfolio/email-notifications",{enabled:config.enabled,host:config.host,port:config.port,username:config.username,recipient:config.recipient,sender:config.sender,password});
    setPassword("");setEdit(undefined);q.reload();setMessage("Configuración guardada. El estado de entrega queda registrado por operación.");
  }catch(e){setError(String(e));}finally{setBusy(false);}}
  async function check(){setBusy(true);setError("");try{const r=await api<{status:string}>("/portfolio/email-notifications/check",{});
    setMessage(r.status==="SMTP_AUTHENTICATED"?"Cuenta autorizada por SMTP. No se ha enviado un correo de prueba.":"La cuenta todavía no ha podido autorizar el envío.");
  }catch(e){setError(String(e));}finally{setBusy(false);}}
  return <Panel title="Notificaciones por correo"><div className="panel-body">
    {(error||q.error)&&<ErrorBox error={error||q.error}/>}
    <p>{q.data?.ready?"Envío automático habilitado para las próximas operaciones y avisos pendientes.":"El correo todavía requiere autorizar la cuenta de envío. Los avisos dentro de la aplicación siguen disponibles."}</p>
    <ol>
      <li>Abre <a className="text-link" href="https://myaccount.google.com/security" target="_blank" rel="noreferrer">Seguridad de tu cuenta Google</a> e inicia sesión con la cuenta que enviará los avisos. Activa la verificación en dos pasos si aún falta.</li>
      <li>En <a className="text-link" href="https://myaccount.google.com/apppasswords" target="_blank" rel="noreferrer">Contraseñas de aplicación</a>, crea una llamada «Finding Alphas». Si Google no ofrece esta opción, revisa sus requisitos en la ayuda enlazada abajo.</li>
      <li>Pega aquí el código que muestra Google. Los espacios entre grupos se eliminan al activar. Usa esa contraseña de aplicación, nunca tu contraseña normal de Gmail.</li>
      <li>Pulsa «Guardar, comprobar y activar». Se comprueba el acceso antes de habilitar los avisos de compras y ventas con PDF.</li>
    </ol>
    <p>{deliveries.data?.email_delivery.map(d=>`${({WAITING_CONFIG:"Pendientes de configuración",READY:"En cola",SENDING:"Enviando",SENT:"Aceptados por SMTP",FAILED:"Fallidos",UNKNOWN:"Entrega sin confirmar, sin reenvío automático"} as Record<string,string>)[d.state]??d.state}: ${d.n}`).join(" · ")}</p>
    {config&&<><div className="toolbar">
      <label>Destino<input type="email" value={config.recipient||""} onChange={e=>update("recipient",e.target.value)}/></label>
      <label>Remitente<input type="email" value={config.sender||""} onChange={e=>update("sender",e.target.value)}/></label>
      <label>Usuario SMTP<input value={config.username||""} onChange={e=>update("username",e.target.value)}/></label>
      <label>Servidor<input value={config.host||""} onChange={e=>update("host",e.target.value)}/></label>
      <label>Puerto<select value={config.port||465} onChange={e=>update("port",Number(e.target.value))}><option value={465}>465 · TLS</option><option value={587}>587 · STARTTLS</option></select></label>
      <label>Contraseña de aplicación<input type="password" autoComplete="new-password" value={password} onChange={e=>setPassword(e.target.value)} placeholder={q.data?.password_configured?"Guardada; dejar vacío para conservar":"Configurar aquí, nunca en el chat"}/></label>
      <label className="check-label"><input type="checkbox" checked={!!config.enabled} onChange={e=>update("enabled",e.target.checked)}/> Activar correo automático</label>
      <button className="button primary" disabled={busy||(!password&&!q.data?.password_configured)} onClick={activate}>{busy?"Comprobando…":"Guardar, comprobar y activar"}</button>
      <button className="button" disabled={busy} onClick={save}>{busy?"Guardando…":"Guardar configuración privada"}</button>
      <button className="button secondary" disabled={busy||!q.data?.password_configured} onClick={check}>Comprobar cuenta sin enviar</button>
    </div><p className="muted">En Windows, las credenciales se cifran para tu usuario con DPAPI. El gestor debe estar encendido y tener conexión; una interrupción con entrega incierta no se reenvía automáticamente.</p>
      <a className="text-link" href="https://support.google.com/accounts/answer/185833" target="_blank" rel="noreferrer">Configurar una contraseña de aplicación de Google</a></>}
    {message&&<p>{message}</p>}
  </div></Panel>;
}
