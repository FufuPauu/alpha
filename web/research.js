/* Stock-centred derivatives research and complete pair/triple exploration. */
"use strict";
const DR={asset:null,contracts:[],loading:false,manual:false,ticker:"",dimension:3,selection:[]};
const oldWarrants=renderWarrants,oldDrawWarrant=drawWarrant,oldMatrix=renderMatrix,oldValuation=valuationHTML;
const oldEquityStart=equityStart,oldOverview=overviewHTML,oldRisk=riskHTML;
equityStart=function(compactView){
  const fields=`<div class="form-grid research-controls"><label class="field"><span>Margen EBIT estable (%) · opcional</span><input name="terminal_operating_margin" type="number" step="any" min="-100" max="100" placeholder="Ancla de consenso o histórico"></label><label class="field"><span>D&A / ingresos estable (%)</span><input name="terminal_da_pct" type="number" step="any" min="0" placeholder="Automática"></label><label class="field"><span>Capex / ingresos estable (%)</span><input name="terminal_capex_pct" type="number" step="any" min="0" placeholder="Automático"></label><label class="field"><span>NWC / ingresos estable (%)</span><input name="terminal_nwc_pct" type="number" step="any" min="-500" max="500" placeholder="Automático"></label></div><p class="research-label">Overrides del analista para FCFF, no datos reportados. Vacío conserva la política declarada de consenso/histórico. No aplica al modelo bancario RI.</p>`;
  return oldEquityStart(compactView).replace("</details>",fields+"</details>");
};
overviewHTML=function(r){
  let extra=r.legacy_calculation?notice(`${E(r.reason)} <button class="button small primary" data-ticker="${E(r.ticker)}">Analizar de nuevo</button>`,"error"):"";
  if(r.report_readiness){const ready=r.report_readiness;extra+=`<div class="report-readiness"><strong>${E(ready.label)}</strong><p>${E(ready.summary)}</p><p>${(ready.missing||[]).slice(0,4).map(E).join(" · ")}</p></div>`;}
  if(r.sector_policy){const p=r.sector_policy;extra+=panel('Validación sectorial · '+p.family,`<div class="panel-body"><p>${E(p.method)}</p><p>${E(p.qualification)}</p><p>Evidencia pendiente: ${p.missing.map(E).join(' · ')||'Inputs documentados; contrastar fuentes'}</p><button class="button quiet" data-view="manager">Abrir gestor y dossier de fármaco</button></div>`);}
  if(r.business_quality){const q=r.business_quality,s=q.summary;extra+=panel('Calidad empresarial compartida',`<div class="panel-body"><p>${s.known}/${s.applicable} criterios con cálculo; ${s.passes} superan un umbral específico. No es una probabilidad de calidad.</p><p>Críticos pendientes: ${E(s.critical_pending.join(', '))}.</p><p>El PDF incluye las 62 fichas, fuentes, fórmulas y limitaciones. La valoración y los criterios no se confunden con una orden de compra.</p><button class="button quiet" data-open-quality="${E(r.id||S.analysisId)}">Revisar los 62 criterios</button></div>`);}
  const context=dataOf(r).research_context,profile=context?.profile||dataOf(r).company_profile;
  if(profile?.description){const excerpt=profile.description.split(/\s+/).slice(0,24).join(" ");extra+=panel("Perfil y modelo de negocio",`<div class="panel-body research-interpretation"><p>${E(excerpt)}… ${link(profile.source,"Descripción completa en origen")}</p><p>${E(profile.industry||"")} · ${E(profile.country||"")}</p></div>`,"Extracto breve del proveedor; el análisis financiero y sus inferencias se presentan por separado.");}
  if(context){const indicators=Object.values(context.macro?.indicators||{}).map(x=>({...x,display:x.status==="OK"?n(x.value,2)+" "+x.unit:"N/D"}));extra+=`<div class="grid two space-top">${panel("Entorno macro fechado",genericTable(indicators,[["name","Indicador"],["display","Último valor"],["date","Fecha"],["status","Estado"]]),context.macro?.region||"")}${panel("Referencia sectorial",`<div class="panel-body research-interpretation"><p>${E(context.sector?.sector||profile?.sector||"Sector no identificado")} · ${E(context.sector?.ticker||"")}</p><p>Retorno 6 meses ${pct(context.sector?.return_6m)} · 1 año ${pct(context.sector?.return_1y)}</p><p>${E(context.sector?.scope||context.sector?.reason||"")}</p></div>`,"Proxy bursátil, no un universo de competidores ni un múltiplo de valoración.")}</div>`;}
  return extra+oldOverview(r);
};

riskHTML=function(r){
  const q=r.quant||{},m=q.metrics||{},d=q.dependence_diagnostics;
  const extra=d?panel("Sharpe y dependencia temporal",`<div class="panel-body risk-method"><div class="metric-strip">${metric("Sharpe con corrección HAC",n(m.sharpe_hac),"Considera autocorrelación estimada")}${metric("Sharpe bajo hipótesis IID",n(m.sharpe_iid),"Referencia; supone independencia")}${metric("Autocorrelación · retardo 1",n(d.lag1_autocorrelation,3),"Dependencia observada entre sesiones")}${metric("Observaciones",n(d.observations,0),"Muestra usada por el estimador")}</div><p>${E(d.qualification||d.definition||"")}</p></div>`,"La corrección depende de ventana y estacionariedad; no valida una estrategia ni sustituye el análisis fuera de muestra."):"";
  return extra+(d?.risk_free_basis?`<p class="research-label">Rf ${pct(m.rf)} anual efectivo, constante en toda la muestra. No se ha usado una serie histórica fechada de rentabilidad de caja.</p>`:"")+oldRisk(r);
};

async function loadDerivativeStock(ticker,options=false){
  ticker=String(ticker||"").trim().toUpperCase();if(!ticker)return;
  const serial=DR.loadSerial=(DR.loadSerial||0)+1;
  DR.loading=true;DR.ticker=ticker;view("warrants");status("Cargando datos del subyacente…");
  try{
    const asset=await api(`/desk/derivatives/underlying?ticker=${encodeURIComponent(ticker)}&options=${options}`);
    if(serial!==DR.loadSerial)return;
    if(!options){S.warrant=null;S.warrantId=null;}DR.asset=asset;
    try{DR.contracts=(await api(`/desk/derivatives/contracts?ticker=${encodeURIComponent(ticker)}`)).items||[];}catch{DR.contracts=[];}
    status(`Subyacente cargado · ${ticker}`,"DATOS CON FECHA · CONTRATOS DISEÑADOS POR EL ANALISTA");
  }catch(err){if(serial===DR.loadSerial){toast(err.message);status("No se pudo cargar el subyacente",err.message,true);}}
  finally{if(serial===DR.loadSerial){DR.loading=false;if(S.view==="warrants")renderWarrants();}}
}

function derivativeHeader(){
  const a=DR.asset,m=a?.metrics||{};
  return pageHead("DERIVATIVES RESEARCH","Acción → contrato → valoración","Investiga el subyacente, diseña el warrant y contrasta precio, riesgo y supuestos.")+`
  <section class="panel research-search"><form id="derivative-stock-form"><label class="field"><span>Acción, ETF o índice</span><input name="ticker" required value="${E(DR.ticker||S.analysis?.ticker||"")}" placeholder="TSLA · AAPL · SAN.MC · ^GSPC" aria-label="Subyacente para investigar"></label><button class="button primary" ${DR.loading?"disabled":""}>${DR.loading?"Cargando datos…":"Investigar subyacente ↗"}</button><button type="button" class="button quiet" data-derivative-manual="true">Diseño manual</button></form></section>
  ${a?`<div class="research-asset"><div><span class="eyebrow">${E(a.ticker)} · ${E(a.profile?.sector||"Subyacente")}</span><h2>${E(a.name||a.ticker)}</h2><p>Última observación ${E(time(a.quote_metadata?.quote_time||a.quote_quality?.as_of))}</p></div><strong>${n(a.price)} <small>${E(a.currency)}</small></strong><button class="button quiet" data-ticker="${E(a.ticker)}">Análisis de empresa</button></div>
  <div class="metric-strip">${metric("Volatilidad realizada",pct(m.annualized_volatility),`${date(m.start)} — ${date(m.end)}`)}${metric("Caída máxima histórica",pct(m.max_drawdown),"Pérdida desde el máximo; no probabilidad futura")}${metric("Observaciones",n(m.observations,0),"Cierres históricos fechados")}${metric("Contratos guardados",n(DR.contracts.length,0),"Diseños locales; no catálogo de emisores")}</div>
  ${chartPanel("Subyacente · precio y contexto del contrato","derivative-underlying","Historia del proveedor. El strike se superpone tras valorar; no es un precio objetivo.","tall")}`:""}`;
}

function researchHTML(w){
  const r=w.research;if(!r)return notice("Valora el contrato para obtener comparación de modelos, probabilidades y superficies. Las cotizaciones bid/ask del emisor deben introducirse con su fecha.");
  const q=r.probabilities?.q||{},p=r.probabilities?.p_historical||{},tick=r.tick_analytics||{};
  return `<div class="section-label">TASACIÓN Y PROBABILIDADES CON DEFINICIÓN</div><div class="grid two">${panel("Precio bajo modelos",genericTable(r.model_comparison||[],[["model","Modelo"],["price","Precio",v=>n(v,5)],["difference_to_contract","Diferencia",v=>n(v,6)],["standard_error","Error numérico MC",v=>n(v,6)]]),"Los modelos de Q valoran el contrato. Sus intervalos MC miden ruido de simulación, no probabilidad de ganar.")}${panel("Probabilidades de ejercicio y beneficio",`<div class="panel-body"><div class="research-probs">${metric("Q · terminar ITM",pct(q.itm),"Medida neutral al riesgo")}${metric("Q · beneficio al vencimiento",pct(q.profit_at_expiry),"Prima de entrada y payoff; sin comisiones")}</div><p>${E(q.definition||"")}</p>${(p.models||[]).map(model=>`<div class="source-card"><strong>${E(model.name)}</strong><p>ITM ${pct(model.itm)} · beneficio ${pct(model.profit_at_expiry)} · P&L mediano ${n(model.median_pnl)}</p><small>${E(model.definition||"")}</small></div>`).join("")}<p>${E(p.definition||p.reason||p.status||"")}</p></div>`,"Las frecuencias históricas P dependen del muestreo y drift elegidos. Q y P no se mezclan ni certifican acierto.")}</div>
  <div class="metric-strip">${metric("Tick supuesto",n(tick.warrant_tick,5),"Editable; confirma el tamaño con el emisor")}${metric("Valor de tick de la posición",n(tick.position_tick,5),w.contract.settlement_currency)}${metric("Movimiento equivalente del subyacente",n(tick.underlying_move_delta_approx,4),"Aproximación local por delta")}${metric("Break-even al vencimiento",n(w.result.entry_break_even_underlying??w.result.expiry_break_even_underlying),w.contract.underlying_currency)}</div>
  <div class="section-label">RIESGO CONJUNTO · NO UNA PROYECCIÓN DE MERCADO</div><div class="grid two">${chartPanel("Superficie de precio · spot × volatilidad","warrant-research-surface","Mismo contrato, plazo y curva. El eje vertical es valor por warrant.","tall")}${chartPanel("Mapa de desviación frente a la prima de entrada","warrant-research-map","Valor del modelo menos prima ask, o prima teórica si no hay ask. Un desajuste de modelo no garantiza arbitraje.","tall")}${chartPanel("Sensibilidad a spot y paso del tiempo","warrant-research-time","Precio manteniendo constantes volatilidad y curva; no trayectoria prevista del subyacente.","tall")}${chartPanel("Delta y gamma · exposición no lineal","warrant-research-greeks","Delta por warrant y gamma por unidad cuadrada; ejes distintos.","tall")}</div>`;
}

renderWarrants=function(){
  oldWarrants();const main=$("#main"),panelNode=main.querySelector("#warrant-form")?.closest(".panel");
  main.querySelector(".page-head")?.remove();
  const header=document.createElement("div");header.innerHTML=derivativeHeader();main.prepend(header);
  if(panelNode){
    const details=document.createElement("details");details.className="contract-designer";details.open=!S.warrant;
    details.innerHTML='<summary>Diseñar o editar contrato <span>Strike · plazo · paridad · ejercicio · precio del emisor</span></summary>';
    panelNode.before(details);details.append(panelNode);details.hidden=!DR.asset&&!DR.manual&&!S.warrant;
    const form=panelNode.querySelector("form");
    if(S.warrant?.payoff?.expiry)form.elements.expiry.value=S.warrant.payoff.expiry;
    if(DR.asset&&!S.warrant){
      form.elements.ticker.value=DR.asset.ticker;
      form.elements.strike.value=Number(DR.asset.price).toFixed(2);
      for(const select of [form.elements.underlying_currency,form.elements.settlement_currency])if(![...select.querySelectorAll("option")].some(o=>o.value===DR.asset.currency)){const o=document.createElement("option");o.value=DR.asset.currency;o.textContent=DR.asset.currency;select.append(o);}
      form.elements.underlying_currency.value=DR.asset.currency;
      form.elements.settlement_currency.value=DR.asset.currency;
    }
    if(!form.querySelector('[name="auto_fx"]')){
      const controls=document.createElement("div");controls.className="form-grid research-controls";
      controls.innerHTML='<label class="field"><span>Tick mínimo supuesto</span><input name="price_tick" type="number" min="0.00000001" step="any" value="0.001"><small>Tamaño por warrant en moneda de liquidación.</small></label><label class="field"><span>Conversión FX</span><select name="auto_fx"><option value="auto">Referencia BCE automática si las divisas difieren</option><option value="manual">FX contractual manual del formulario</option></select><small>Conversión indicativa; no sustituye un modelo quanto.</small></label>';
      form.querySelector(".form-actions")?.before(controls);
    }
    if(form.elements.fx)form.elements.fx.disabled=form.elements.auto_fx?.value==="auto";
  }
  if(S.warrant?.legacy_calculation){
    const note=document.createElement("div");note.innerHTML=notice("Contrato guardado con un motor anterior. Abre el diseñador y vuelve a valorarlo para actualizar controles, coberturas y exportaciones.","error");main.prepend(note);
    for(const anchor of main.querySelectorAll('a[href$="/excel"]'))anchor.remove();
  }
  if(!DR.asset&&!DR.manual&&!S.warrant){const empty=document.createElement("div");empty.innerHTML=noData("Busca primero el subyacente para reunir precio, histórico, volatilidad, referencias de opciones y tus contratos guardados.","Empieza por la acción");main.append(empty);}
  if(DR.asset){
    const options=document.createElement("section");options.className="panel space-top";
    const chain=DR.asset.options||{};options.innerHTML=`<div class="panel-head"><h3>Referencia de opciones cotizadas</h3><button class="button small quiet" data-derivative-options="true">Consultar cadena disponible</button></div><div class="panel-body">${(chain.contracts||[]).length?genericTable(chain.contracts.slice(0,40),[["contractSymbol","Contrato"],["strike","Strike",n],["bid","Bid",n],["ask","Ask",n],["impliedVolatility","Vol. implícita",pct]]):`<p>${E(chain.reason||chain.definition||"Consulta opcional de Yahoo. Son opciones de referencia, no cotizaciones de los warrants del emisor.")}</p>`}</div>`;main.append(options);
  }
  if(S.warrant){const research=document.createElement("div");research.className="space-top";research.innerHTML=researchHTML(S.warrant);main.append(research);}
  if(DR.contracts.length){const saved=document.createElement("section");saved.className="panel space-top";saved.innerHTML=`<div class="panel-head"><h3>Contratos guardados para ${E(DR.ticker)}</h3></div><div class="panel-body">${DR.contracts.map(c=>`<button class="button quiet" data-open-warrant="${E(c.id)}">${E(c.contract.kind)} · K ${n(c.contract.strike)} · ${E(c.contract.exercise_style)} · ${date(c.created_at)}</button>`).join(" ")}</div>`;main.append(saved);}
  requestAnimationFrame(()=>{
    if(DR.asset)plot("derivative-underlying",[{x:DR.asset.history.map(p=>p.date),y:DR.asset.history.map(p=>p.close),type:"scatter",mode:"lines",name:DR.asset.ticker}],{shapes:S.warrant?[{type:"line",xref:"paper",x0:0,x1:1,y0:S.warrant.contract.strike,y1:S.warrant.contract.strike,line:{color:C.amber,dash:"dot"}}]:[]});
    if(S.warrant?.research)drawDerivativeResearch(S.warrant);
  });
};

function drawDerivativeResearch(w){
  const r=w.research,s=r.surface||{},a=s.spots||[],vol=s.volatilities||[];
  if(a.length){
    plot("warrant-research-surface",[{x:a,y:vol,z:s.prices,type:"surface",colorscale:"Cividis",colorbar:{title:{text:w.contract.settlement_currency},thickness:12}}],{hovermode:"closest",scene:{xaxis:{title:{text:"Spot · "+w.contract.underlying_currency}},yaxis:{title:{text:"Volatilidad anual"},tickformat:".0%"},zaxis:{title:{text:"Valor por warrant"}},aspectmode:"auto"},margin:{t:15,b:30,l:0,r:0}});
    const entry=w.inputs.ask??w.result.theoretical_price;
    plot("warrant-research-map",[{x:a,y:vol,z:(s.prices||[]).map(row=>row.map(p=>p-entry)),type:"heatmap",colorscale:"RdBu",zmid:0,hovertemplate:"Spot %{x:.2f}<br>Vol %{y:.1%}<br>Desviación %{z:.4f}<extra></extra>"}],{xaxis:{title:{text:"Spot"}},yaxis:{title:{text:"Volatilidad"},tickformat:".0%"}});
    plot("warrant-research-time",[{x:a,y:s.times_years,z:s.time_prices,type:"surface",colorscale:"Viridis"}],{scene:{xaxis:{title:{text:"Spot"}},yaxis:{title:{text:"Años restantes"}},zaxis:{title:{text:"Precio"}}},margin:{t:20,b:30,l:0,r:0}});
  }
  const rows=r.spot_scenarios||[];
  plot("warrant-research-greeks",[{x:rows.map(v=>v.spot),y:rows.map(v=>v.delta),type:"scatter",name:"Delta"},{x:rows.map(v=>v.spot),y:rows.map(v=>v.gamma),type:"scatter",name:"Gamma",yaxis:"y2"}],{xaxis:{title:{text:"Spot"}},yaxis:{title:{text:"Delta"}},yaxis2:{title:{text:"Gamma"},overlaying:"y",side:"right",showgrid:false},margin:{t:30,l:55,r:65,b:45}});
}

document.addEventListener("submit",event=>{if(event.target.id==="derivative-stock-form"){event.preventDefault();loadDerivativeStock(new FormData(event.target).get("ticker"));}});
document.addEventListener("click",async event=>{
  const el=event.target.closest("button");if(!el)return;
  if(el.dataset.derivativeManual){DR.manual=true;DR.asset=null;DR.ticker="";DR.contracts=[];S.warrant=null;S.warrantId=null;renderWarrants();}
  if(el.dataset.derivativeOptions)loadDerivativeStock(DR.ticker,true);
  if(el.dataset.openWarrant){try{S.warrant=await api(`/desk/warrants/${encodeURIComponent(el.dataset.openWarrant)}`);S.warrantId=el.dataset.openWarrant;renderWarrants();}catch(err){toast(err.message);}}
});

function independentGroups(n,k,start=0,base=[]){
  if(base.length===k)return [base];let groups=[];
  for(let i=start;i<n;i++)groups=groups.concat(independentGroups(n,k,i+1,[...base,i]));return groups;
}
renderMatrix=function(){
  oldMatrix();const form=$("#matrix-form");
  if(form&&!form.querySelector('[name="max_weight"]')){
    const control=document.createElement("label");control.className="field";control.innerHTML='<span>Máximo por activo (%) · opcional</span><input name="max_weight" type="number" min="1" max="100" step="any" placeholder="Sin límite configurado"><small>Limita la frontera. Los pesos actuales que lo superen se señalan; no se cambian en silencio.</small>';
    form.querySelector(".form-grid")?.append(control);
    control.querySelector("input").value=S.matrixMaxWeight||"";
    const hurdle=document.createElement("label");hurdle.className="field";hurdle.innerHTML='<span>Rf del Sharpe (% anual efectivo)</span><input name="rf" type="number" min="-9.99" max="50" step="any" value="3"><small>Umbral constante aplicado a toda la muestra; no una serie histórica de tipos.</small>';
    hurdle.querySelector("input").value=S.matrixRf||"3";form.querySelector(".form-grid")?.append(hurdle);
    if(S.matrixDays)form.elements.days.value=String(S.matrixDays);
  }
  const r=S.matrix;if(!r?.id)return;
  if(r.concentration?.status==="POLICY_BREACH"){const warning=document.createElement("div");warning.innerHTML=notice("Los pesos actuales superan el máximo configurado por activo. Revisa la asignación; la frontera sí respeta ese límite.","error");$("#main").append(warning);}
  if(r.concentration){const p=r.concentration,c=r.portfolio?.correlation_stress;const note=document.createElement("div");note.className="space-top";note.innerHTML=panel("Concentración y tensión de correlaciones",`<div class="panel-body"><div class="metric-strip">${metric("Mayor peso",pct(p.maximum_weight),p.configured_max_weight?"Límite configurado "+pct(p.configured_max_weight):"No se ha fijado un límite por activo")}${metric("Activos efectivos",n(p.effective_assets,2),"Inverso de la concentración de Herfindahl")}${metric("Vol. bajo tensión",pct(c?.annualized_volatility),"Escenario hipotético de mayor correlación")}${metric("Cambio de riesgo",n(c?.volatility_ratio,2)+"×","Frente a la covarianza histórica regularizada")}</div><p>${E(p.qualification||"")}</p><p>${E(c?.definition||"")}</p></div>`);$("#main").append(note);}
  const k=r.tickers.length<3?2:DR.dimension,groups=independentGroups(r.tickers.length,k);
  const pairCount=r.tickers.length*(r.tickers.length-1)/2,tripleCount=r.tickers.length*(r.tickers.length-1)*(r.tickers.length-2)/6;
  const html=`<div class="section-label">COMPARADOR DE MOVIMIENTOS CONJUNTOS</div><section class="panel"><div class="combo-controls"><label>Dimensión <select id="comparison-dimension"><option value="2" ${k===2?"selected":""}>2D · ${pairCount} parejas</option>${r.tickers.length>=3?`<option value="3" ${k===3?"selected":""}>3D · ${tripleCount} tríos</option>`:""}</select></label><label>Activos <select id="comparison-group">${groups.map(g=>`<option value="${g.join(",")}">${g.map(i=>E(r.tickers[i])).join(" / ")}</option>`).join("")}</select></label><a class="button small primary" download href="/desk/matrices/${encodeURIComponent(r.id)}/comparisons2d">↓ Todas las parejas · ZIP</a>${r.tickers.length>=3?`<a class="button small primary" download href="/desk/matrices/${encodeURIComponent(r.id)}/comparisons3d">↓ Todos los tríos · ZIP</a>`:""}</div><div id="comparison-observations" class="chart tall" style="height:580px"></div><div class="panel-foot">Retornos diarios centrados y precios normalizados; fechas comunes, ejes con nombres de activos. Las nubes y contornos describen la muestra, sin probabilidad futura garantizada. Cada ZIP incluye HTML interactivo, GeoGebra y CSV por combinación.</div></section>`;
  const node=document.createElement("div");node.innerHTML=html;$("#main").append(node);requestAnimationFrame(()=>drawComparison(groups[0]));
};
async function drawComparison(indices){
  if(!indices||!S.matrix)return;
  const holder=$("#comparison-observations");if(!holder)return;
  holder.innerHTML='<div class="chart-empty">Construyendo la comparación seleccionada…</div>';
  const serial=DR.viewSerial=(DR.viewSerial||0)+1;
  try{const figure=await api(`/desk/matrix-view/${encodeURIComponent(S.matrix.id)}?indices=${indices.join(",")}`);if(serial===DR.viewSerial)plot("comparison-observations",figure.data,figure.layout);}
  catch(error){if(serial===DR.viewSerial)holder.innerHTML=`<div class="chart-empty">${E(error.message)}</div>`;}
}
document.addEventListener("change",event=>{
  if(event.target.name==="auto_fx"){const form=event.target.closest("form");if(form?.elements.fx)form.elements.fx.disabled=event.target.value==="auto";}
  if(event.target.id==="comparison-dimension"){DR.dimension=Number(event.target.value);renderMatrix();}
  if(event.target.id==="comparison-group")drawComparison(event.target.value.split(",").map(Number));
});
valuationHTML=function(r){
  const base=oldValuation(r),ex=r.valuation_explanation;if(!ex)return base;
  const drivers=(ex.drivers||[]).map(v=>({...v,display:v.unit==="fraction"?pct(v.value):n(v.value,2)+(v.unit==="price"?" "+r.currency:"")}));
  return `<section class="panel"><div class="panel-head"><h3>Qué explica la distancia entre mercado y modelo</h3></div><div class="panel-body research-interpretation"><p>${E(ex.summary||"")}</p>${genericTable(drivers,[["label","Conductor"],["display","Valor"],["detail","Interpretación"]])}</div></section><div class="grid two space-top research-interpretation">${panel("Expectativas implícitas en el precio",genericTable(ex.implied_assumptions||[],[["label","Supuesto"],["status","Estado"],["value","Nivel",v=>typeof v==="number"?pct(v):E(v)],["detail","Lectura"]]))}${panel("Límites y fragilidad del modelo",genericTable(ex.model_risks||[],[["label","Aspecto"],["severity","Nivel"],["detail","Detalle"]]))}</div>`+base;
};
if(["warrants","equities","matrix"].includes(S.view))render();
