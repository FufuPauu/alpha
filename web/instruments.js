/* Specialized instruments use the same server-side financial core as research. */
"use strict";
const LAB = {kind:"option",busy:false,results:{},drafts:{},dirty:{},error:null};
const LAB_NAMES = {option:"Opciones europeas",bond:"Bonos regulares",fund:"Valor liquidativo"};
function decimalNumber(value,digits=2){
  const text=String(value??"");
  if(!/^-?\d+(?:\.\d+)?$/.test(text))return n(value,digits);
  const negative=text.startsWith("-"),[whole,fraction=""]=text.replace(/^-/,"").split(".");
  const base=BigInt(whole+fraction.padEnd(digits,"0").slice(0,digits));
  const rounded=base+(fraction.length>digits&&fraction[digits]>="5"?1n:0n);
  const expanded=rounded.toString().padStart(digits+1,"0"),integer=digits?expanded.slice(0,-digits):expanded;
  const decimals=digits?","+expanded.slice(-digits):"";
  const grouped=new Intl.NumberFormat("es-ES",{maximumFractionDigits:0}).format(BigInt(integer));
  return (negative&&rounded!==0n?"−":"")+grouped+decimals;
}

function labInput(name,label,{type="number",unit="",note="",value="",required=true,min, max,step="any",placeholder=""}={}){
  const current=LAB.drafts[LAB.kind]?.[name]??value;
  return `<label class="field"><span>${E(label)}${unit?` <em>${E(unit)}</em>`:""}</span><input name="${E(name)}" type="${E(type)}" value="${E(current)}" ${required?"required":""} ${min!==undefined?`min="${E(min)}"`:""} ${max!==undefined?`max="${E(max)}"`:""} ${type==="number"?`step="${E(step)}"`:""} ${placeholder?`placeholder="${E(placeholder)}"`:""}>${note?`<small>${E(note)}</small>`:""}</label>`;
}
function labSelect(name,label,choices,initial){
  const current=LAB.drafts[LAB.kind]?.[name]??initial;
  return `<label class="field"><span>${E(label)}</span><select name="${E(name)}">${choices.map(([value,title])=>`<option value="${E(value)}" ${String(current)===String(value)?"selected":""}>${E(title)}</option>`).join("")}</select></label>`;
}
function labCurrency(){return labInput("currency","Divisa común",{type:"text",value:"EUR",note:"Código de tres letras. Todos los importes deben usar esta misma moneda.",placeholder:"EUR"});}
function instrumentCapabilitiesHTML(){return `<div class="section-label">OTROS INSTRUMENTOS DEL NÚCLEO</div><div class="grid three">${panel("Opciones europeas",'<div class="panel-body help-section">Prima, IV admisible, Greeks con unidades y sensibilidades de spot/volatilidad. Tipo anual efectivo y dividendos continuos explícitos.</div>')}${panel("Bonos regulares",'<div class="panel-body help-section">Precio limpio/sucio, flujos, YTM nominal, duración, convexidad y DV01 sobre una malla de cupones regular.</div>')}${panel("NAV contable",'<div class="panel-body help-section">Activos menos pasivos por participación, con aritmética Decimal y una misma moneda. No sustituye al NAV oficial de un fondo.</div>')}</div><div class="space-top"><button class="button quiet" data-view="instruments">Abrir instrumentos ↗</button></div>`;}
function labForm(){
  let fields="",scope="";
  if(LAB.kind==="option"){
    scope="Opción europea vanilla por una unidad de subyacente. Curva plana con tipo anual efectivo y dividendos con rendimiento continuo. Inputs manuales, sin cotización ni superficie implícita descargada.";
    fields=[labCurrency(),labSelect("option_type","Derecho",[["call","Call"],["put","Put"]],"call"),
      labInput("spot","Precio del subyacente",{min:.000001,placeholder:"Spot en la divisa indicada"}),
      labInput("strike","Precio de ejercicio",{min:.000001,placeholder:"Strike contractual"}),
      labInput("time_years","Tiempo hasta vencimiento",{min:.000001,max:50,unit:"años",note:"Fracción de año explícita. No se infiere un calendario contractual."}),
      labInput("volatility","Volatilidad anual",{min:.000001,max:500,unit:"%",placeholder:"Volatilidad elegida por el analista"}),
      labInput("zero_rate","Tipo de la curva",{min:-49.999,max:100,unit:"% anual efectivo",value:3}),
      labInput("dividend_yield","Rendimiento por dividendo",{min:0,max:100,unit:"% continuo",value:0}),
      labInput("market_price","Prima de mercado",{required:false,min:.000001,note:"Opcional, por unidad. Si es admisible, se calcula su volatilidad implícita."})].join("");
  }else if(LAB.kind==="bond"){
    scope="Bono de cupón fijo con periodos regulares. El precio es un importe por el nominal introducido. No incluye fechas reales, cupones irregulares, calendario bursátil, crédito ni reglas particulares de un ISIN.";
    fields=[labCurrency(),labInput("face","Nominal",{min:.000001,placeholder:"Importe nominal del bono"}),
      labInput("coupon_rate","Cupón fijo anual",{min:0,max:100,unit:"%",placeholder:"Cupón contractual"}),
      labInput("maturity_years","Plazo de la malla de cupones",{min:.000001,max:50,unit:"años",note:"Plazo × frecuencia debe ser un entero. Se mide desde el cupón anterior."}),
      labSelect("frequency","Pagos por año",[[1,"1 · Anual"],[2,"2 · Semestral"],[4,"4 · Trimestral"],[12,"12 · Mensual"]],2),
      labInput("settlement_fraction","Desde el cupón anterior",{min:0,unit:"años",value:0,note:"Fracción regular entre 0 y 1/frecuencia. No es una fecha de liquidación."}),
      labInput("zero_rate","Tipo de la curva",{min:-49.999,max:100,unit:"% anual efectivo",value:3}),
      labInput("market_dirty_price","Precio sucio de mercado",{required:false,min:.000001,note:"Opcional, importe por nominal. Activa YTM y riesgo respecto a ese precio."})].join("");
  }else{
    scope="Contabilidad de NAV en una sola divisa: activos menos pasivos, dividido entre participaciones. No descarga ni certifica el NAV oficial de un fondo. Convierte y concilia antes las partidas de otras monedas.";
    fields=[labCurrency(),labInput("units","Participaciones en circulación",{min:.000001,placeholder:"Número de participaciones"}),
      ...[["assets","Activos","Importes positivos por línea"],["liabilities","Pasivos","0 si no hay pasivos"]].map(([name,label,placeholder])=>`<label class="field wide"><span>${label} · misma divisa</span><textarea name="${name}" rows="5" required placeholder="${placeholder}">${E(LAB.drafts.fund?.[name]??"")}</textarea><small>Un importe por línea o separado por punto y coma. Se admite punto o coma decimal, sin separadores de miles.</small></label>`)].join("");
  }
  return `<form id="instrument-form"><fieldset class="instrument-fieldset" ${LAB.busy?"disabled":""}><div class="notice">${E(scope)}</div><div class="form-grid space-top">${fields}</div><div class="form-actions"><button class="button primary" type="submit">${LAB.busy?'<span class="spinner"></span>Calculando y verificando…':"Calcular con el núcleo compartido ↗"}</button><p>Las tasas se introducen en porcentaje.<br>Las fórmulas se ejecutan en el servidor y la descarga conserva esos inputs.</p></div></fieldset></form>`;
}
function labDownloads(result){
  const links=result.downloads||{};
  const excel=localDownloadUrl(links.excel),json=localDownloadUrl(links.json);
  return `<div class="file-exports">${excel?`<a class="button small primary" href="${excel}" download>↓ Excel con fórmulas</a>`:""}${json?`<a class="button small quiet" href="${json}" download>↓ JSON de cálculo</a>`:""}<span class="snapshot-caption">Calculado ${E(time(result.generated_at))} · ID ${E((result.id||"").slice(0,8))}</span></div>`;
}
function labCheckTable(checks){
  return genericTable(checks||[],[["check","Control"],["status","Estado",pill],["detail","Evidencia"]]);
}
function instrumentResults(envelope){
  const r=envelope.result||{},i=envelope.inputs||{},cur=i.currency||"";
  let content=labDownloads(envelope)+`<div id="instrument-stale" class="notice ${LAB.dirty[LAB.kind]?"":"hidden"}" role="status">Has modificado los inputs. Los resultados siguientes pertenecen al último cálculo; vuelve a calcular para actualizarlos.</div>`;
  content+=`<div class="section-label">ÚLTIMO RESULTADO CALCULADO <span>IMPORTES POR LA UNIDAD DECLARADA</span></div>`;
  if(envelope.kind==="option"){
    content+=`<div class="metric-strip">${metric("Prima teórica",n(r.price,4),`${cur} por unidad de subyacente`)}${metric("Delta",n(r.delta,5),"Cambio de prima por +1 de spot")}${metric("Gamma",n(r.gamma,6),"Cambio de delta por +1 de spot")}${metric("IV de la prima de mercado",pct(r.implied_volatility,2),"Solo para prima admisible en el modelo")}</div>`;
    content+=`<div class="grid two">${chartPanel("Prima y valor a vencimiento","lab-option-spot","La prima incluye tiempo; el payoff es el importe bruto al vencimiento con spot variable.")}${chartPanel("Sensibilidad a la volatilidad","lab-option-vol","Spot, plazo, tipos y dividendo se mantienen constantes. No es una superficie calibrada al mercado.")}</div>`;
    content+=`<div class="section-label">SENSIBILIDADES Y CONVENCIONES</div>${panel("Greeks por unidad",genericTable([
      {metric:"Vega por +1 punto porcentual de volatilidad",value:r.vega_per_vol_point,unit:cur},
      {metric:"Theta por día",value:r.theta_per_day,unit:cur+" / día"},
      {metric:"Rho por +1 punto de tipo efectivo",value:r.rho_per_effective_rate_point,unit:cur},
      {metric:"Vega por unidad decimal de volatilidad",value:r.vega,unit:cur},
      {metric:"Theta anual",value:r.theta,unit:cur+" / año"}
    ],[["metric","Magnitud"],["value","Valor",v=>n(v,6)],["unit","Unidad"]]))}`;
    if((r.scenarios||[]).some(row=>finite(row.delta)))content+=chartPanel("Delta sobre el precio del subyacente","lab-option-delta","Mismo modelo europeo y mismos parámetros; solo cambia el spot.");
  }else if(envelope.kind==="bond"){
    content+=`<div class="metric-strip">${metric("Precio limpio",n(r.clean,4),`${cur} por nominal ${n(i.face)}`)}${metric("Precio sucio",n(r.dirty,4),"Limpio + cupón corrido")}${metric("Rentabilidad a vencimiento",pct(r.ytm,3),`Base: ${r.analytics_price_basis||"precio declarado"}`)}${metric("DV01",n(r.dv01,6),`${cur} por 1 punto básico de rendimiento`)}</div>`;
    content+=`<div class="grid two">${chartPanel("Precio frente al tipo de la curva","lab-bond-rate","Revaloración completa con desplazamientos del tipo plano. No incluye cambios de spread de crédito.")}${chartPanel("Cupones y principal","lab-bond-cashflows","Malla regular en años desde la liquidación; no son fechas contractuales observadas.")}</div>`;
    content+=`<div class="section-label">RIESGO DE TIPO Y DESCUENTO</div>${panel("Métricas del bono",genericTable([
      {metric:"Cupón corrido",value:r.accrued,unit:cur},
      {metric:"Duración de Macaulay",value:r.macaulay_duration,unit:"años"},
      {metric:"Duración modificada",value:r.modified_duration,unit:"por unidad decimal de rendimiento"},
      {metric:"Convexidad",value:r.convexity,unit:"por rendimiento decimal al cuadrado"}
    ],[["metric","Magnitud"],["value","Valor",v=>n(v,6)],["unit","Unidad"]]),"La duración y convexidad se refieren a la convención de rendimiento por frecuencia del bono. El tipo de la curva es anual efectivo.")}`;
    content+=panel("Flujos descontados",genericTable(r.cashflows||[],[["time","Años",v=>n(v,4)],["amount","Flujo",v=>n(v,4)],["discount_factor","Factor",v=>n(v,7)],["pv","Valor presente",v=>n(v,4)]]));
  }else{
    content+=`<div class="metric-strip">${metric("Activos",decimalNumber(r.total_assets),cur)}${metric("Pasivos",decimalNumber(r.total_liabilities),cur)}${metric("Patrimonio neto",decimalNumber(r.net_assets),cur)}${metric("Valor liquidativo",decimalNumber(r.nav,6),`${cur} por participación`)}</div>`;
    content+=`<div class="grid two">${chartPanel("Puente de patrimonio neto","lab-fund-bridge","El resultado depende de la integridad, fecha y moneda de los importes introducidos.")}${chartPanel("NAV y participaciones","lab-fund-units","Sensibilidad contable: patrimonio constante y número de participaciones variable. No es una predicción del NAV.")}</div>`;
  }
  const definitions=Object.entries(envelope.definitions||{}).map(([name,meaning])=>({name,meaning:typeof meaning==="string"?meaning:JSON.stringify(meaning)}));
  content+=`<div class="section-label">VERIFICACIÓN DEL CÁLCULO</div>${panel("Identidades y límites",labCheckTable(envelope.checks))}`;
  if(envelope.warnings?.length)content+=notice(envelope.warnings.map(E).join(" "));
  if(definitions.length)content+=`<details class="assumptions lab-definitions"><summary>Definiciones y supuestos del motor</summary>${genericTable(definitions,[["name","Concepto"],["meaning","Definición"]])}</details>`;
  content+=`<details class="assumptions lab-definitions"><summary>Inputs del resultado guardado</summary>${genericTable(Object.entries(i).map(([name,value])=>({name,value:Array.isArray(value)?value.join("; "):value})),[["name","Campo"],["value","Valor"]])}</details>`;
  return content;
}
function renderInstruments(){
  cleanMainPlots();
  const result=LAB.results[LAB.kind];
  let html=pageHead("INSTRUMENT WORKBENCH","Instrumentos y contabilidad","Opciones europeas, bonos de cupón fijo y NAV calculados con el mismo núcleo financiero de la plataforma.");
  html+=`<div class="lab-selector" role="group" aria-label="Tipo de instrumento">${Object.entries(LAB_NAMES).map(([kind,title])=>`<button type="button" class="button ${LAB.kind===kind?"primary":"quiet"}" data-lab-kind="${kind}" aria-pressed="${LAB.kind===kind}" ${LAB.busy?"disabled":""}>${title}</button>`).join("")}</div>`;
  html+=panel(LAB_NAMES[LAB.kind],`<div class="panel-body">${labForm()}</div>`,"Los inputs de esta pantalla son supuestos manuales. No sustituyen las condiciones del emisor ni una cotización negociable.",'<span class="pill">INPUTS MANUALES</span>');
  if(LAB.error)html+=notice(E(LAB.error),"error");
  if(result)html+=instrumentResults(result);
  else html+=`<div class="instrument-start"><span class="eyebrow">CÁLCULO TRAZABLE</span><p>Introduce los parámetros y pulsa calcular. Verás precios, sensibilidades, controles y descargas del mismo resultado, con sus unidades y convenciones.</p></div>`;
  $("#main").innerHTML=html;
  $("#main").setAttribute("aria-busy",LAB.busy?"true":"false");
  if(result)requestAnimationFrame(()=>drawInstruments(result));
}
function drawInstruments(envelope){
  const r=envelope.result||{},i=envelope.inputs||{},currency=i.currency||"";
  const axis=text=>({title:{text,font:{size:10}},gridcolor:C.line});
  if(envelope.kind==="option"){
    const rows=r.scenarios||[],vol=r.volatility_scenarios||[];
    plot("lab-option-spot",[
      {x:rows.map(x=>x.spot),y:rows.map(x=>x.price),type:"scatter",mode:"lines",name:"Prima teórica",line:{color:C.amber}},
      {x:rows.map(x=>x.spot),y:rows.map(x=>x.payoff),type:"scatter",mode:"lines",name:"Payoff a vencimiento",line:{color:C.blue,dash:"dot"}}
    ],{xaxis:axis(`Spot (${currency})`),yaxis:axis(`Importe (${currency})`)});
    plot("lab-option-vol",[{x:vol.map(x=>x.volatility),y:vol.map(x=>x.price),type:"scatter",mode:"lines",line:{color:C.purple},name:"Prima"}],{xaxis:{...axis("Volatilidad anual"),tickformat:".0%"},yaxis:axis(`Prima (${currency})`)});
    if(rows.some(x=>finite(x.delta)))plot("lab-option-delta",[{x:rows.map(x=>x.spot),y:rows.map(x=>x.delta),type:"scatter",mode:"lines",line:{color:C.green},name:"Delta"}],{xaxis:axis(`Spot (${currency})`),yaxis:axis("Delta por unidad")});
  }else if(envelope.kind==="bond"){
    const rows=r.rate_scenarios||[],flows=r.cashflows||[];
    plot("lab-bond-rate",[
      {x:rows.map(x=>x.zero_rate),y:rows.map(x=>x.clean),type:"scatter",mode:"lines",line:{color:C.amber},name:"Precio limpio"},
      {x:rows.map(x=>x.zero_rate),y:rows.map(x=>x.dirty),type:"scatter",mode:"lines",line:{color:C.blue,dash:"dot"},name:"Precio sucio"}
    ],{xaxis:{...axis("Tipo anual efectivo"),tickformat:".1%"},yaxis:axis(`Precio (${currency})`)});
    plot("lab-bond-cashflows",[{x:flows.map(x=>x.time),y:flows.map(x=>x.amount),type:"bar",name:"Cupón y principal",marker:{color:C.green}}],{xaxis:axis("Años desde liquidación"),yaxis:axis(`Flujo (${currency})`)});
  }else{
    plot("lab-fund-bridge",[{x:["Activos","Pasivos","Patrimonio"],y:[Number(r.total_assets),-Number(r.total_liabilities),0],measure:["relative","relative","total"],type:"waterfall",connector:{line:{color:C.line}},increasing:{marker:{color:C.green}},decreasing:{marker:{color:C.red}},totals:{marker:{color:C.amber}}}],{showlegend:false,yaxis:axis(currency)});
    const rows=r.unit_scenarios||[];
    if(rows.length)plot("lab-fund-units",[{x:rows.map(x=>Number(x.units)),y:rows.map(x=>Number(x.nav)),type:"scatter",mode:"lines",line:{color:C.blue},name:"NAV"}],{xaxis:axis("Participaciones"),yaxis:axis(`NAV (${currency}/participación)`)});
    else $("#lab-fund-units").innerHTML='<div class="chart-empty">El cálculo no incluye una sensibilidad de participaciones.</div>';
  }
}
function labAmounts(raw){
  const parts=String(raw||"").trim().split(/[;\n\r]+/).map(x=>x.trim()).filter(Boolean);
  if(!parts.length)throw Error("Introduce al menos un importe; usa 0 si no hay pasivos.");
  return parts.map(part=>{
    if(!/^\d+(?:[.,]\d+)?$/.test(part))throw Error("Importes no negativos, uno por línea, sin separadores de miles.");
    // Preserve decimal text for the server's Decimal accounting; converting
    // 18-digit amounts to JavaScript Number here would lose cents/units.
    return part.replace(",",".");
  });
}
function instrumentRequest(form){
  const fd=new FormData(form),num=key=>{const value=fd.get(key);return value===null||value===""?null:Number(value);};
  const currency=String(fd.get("currency")||"").trim().toUpperCase();
  if(!/^[A-Z]{3}$/.test(currency))throw Error("Indica una divisa de tres letras, como EUR o USD.");
  const body={kind:LAB.kind,currency};
  if(LAB.kind==="option")Object.assign(body,{spot:num("spot"),strike:num("strike"),time_years:num("time_years"),volatility:num("volatility")/100,zero_rate:num("zero_rate")/100,dividend_yield:num("dividend_yield")/100,option_type:fd.get("option_type"),market_price:num("market_price")});
  else if(LAB.kind==="bond"){
    const years=num("maturity_years"),frequency=num("frequency"),fraction=num("settlement_fraction");
    if(Math.abs(years*frequency-Math.round(years*frequency))>1e-8)throw Error("Plazo por frecuencia debe ser un entero de pagos regulares.");
    if(!(fraction>=0&&fraction<1/frequency))throw Error("La fracción de liquidación debe estar entre 0 y un periodo de cupón.");
    Object.assign(body,{face:num("face"),coupon_rate:num("coupon_rate")/100,maturity_years:years,frequency,settlement_fraction:fraction,zero_rate:num("zero_rate")/100,market_dirty_price:num("market_dirty_price")});
  }else Object.assign(body,{assets:labAmounts(fd.get("assets")),liabilities:labAmounts(fd.get("liabilities")),units:String(fd.get("units")||"").trim().replace(",",".")});
  LAB.drafts[LAB.kind]=Object.fromEntries(fd.entries());
  return body;
}
async function submitInstrument(form){
  if(LAB.busy)return;
  let body;
  try{body=instrumentRequest(form);}catch(error){toast(error.message);return;}
  LAB.busy=true;LAB.error=null;renderInstruments();status("Calculando instrumento y comprobando identidades…");
  try{
    const result=await post("/desk/instruments",body);
    LAB.results[body.kind]=result;LAB.dirty[body.kind]=false;
    status("Instrumento calculado y guardado",`${LAB_NAMES[body.kind].toUpperCase()} · ${time(result.generated_at)}`);
  }catch(error){LAB.error=error.message;toast(error.message);status("No se pudo completar el cálculo",error.message,true);}
  finally{LAB.busy=false;if(S.view==="instruments")renderInstruments();}
}
document.addEventListener("submit",event=>{if(event.target.id==="instrument-form"){event.preventDefault();submitInstrument(event.target);}});
document.addEventListener("click",event=>{const target=event.target.closest("button[data-lab-kind]");if(target&&!LAB.busy){LAB.kind=target.dataset.labKind;LAB.error=null;renderInstruments();}});
document.addEventListener("input",event=>{
  const form=event.target.closest?.("#instrument-form");
  if(!form||LAB.busy)return;
  LAB.drafts[LAB.kind]=Object.fromEntries(new FormData(form).entries());
  if(LAB.results[LAB.kind]){LAB.dirty[LAB.kind]=true;$("#instrument-stale")?.classList.remove("hidden");}
});
