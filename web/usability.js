/* User journeys and artifact downloads. This module contains no pricing math. */
"use strict";
const JOURNEYS={
 start:{title:"Qué quieres obtener",intro:"Elige el resultado y sigue su recorrido. Los datos, hipótesis y controles se revisan antes de interpretar una cifra.",view:"markets",steps:[]},
 equities:{title:"Valorar una empresa",intro:"Convierte datos publicados y supuestos explícitos en una valoración que puedas revisar y exportar.",view:"equities",steps:[
  ["Identifica la cotización","Escribe un ticker con mercado: AAPL, MSFT o SAN.MC. Dos empresas pueden compartir símbolo; revisa moneda, bolsa y fecha."],
  ["Revisa las hipótesis","Deja Rf y coste de deuda automáticos si hay fuente. La ERP es una hipótesis editable: 2% no significa acertar con un error del 2%. Los overrides de margen, Capex y circulante son tu criterio, no hechos publicados."],
  ["Lee el resultado condicionado","Compara el precio observado con el valor del modelo. Un valor inferior no demuestra que el mercado esté equivocado. Revisa qué crecimiento y margen justificarían la cotización en Valoración."],
  ["Comprueba qué falta","Fuentes y controles muestran fechas, definiciones, carencias y discrepancias. Cobertura de capas no es probabilidad de acertar. Los bancos usan RI; no se fuerza FCFF industrial."],
  ["Exporta y revisa","El PDF resume el análisis; el anexo contiene el detalle. Excel permite revisar fórmulas. Si el informe está marcado como investigación parcial, conserva esa limitación al compartirlo."]]},
 warrants:{title:"Investigar y tasar un warrant",intro:"Empieza por la acción o índice y después introduce las condiciones del producto. Un warrant del emisor no es una opción cotizada de Yahoo.",view:"warrants",steps:[
  ["Carga el subyacente","Busca TSLA, AAPL, SAN.MC o un índice. Aparecen precio, fecha, histórico y volatilidad realizada. La volatilidad realizada no es la volatilidad implícita de tu warrant."],
  ["Transcribe el contrato","Introduce strike, vencimiento y hora UTC, tipo call/put, ejercicio y paridad del folleto. Paridad 10 significa que un warrant representa 1/10 de unidad del subyacente."],
  ["Distingue moneda y prima","La moneda del spot y la del warrant pueden diferir. FX automático usa una referencia indicativa BCE. Bid y ask son precios del emisor: déjalos vacíos si no los conoces; no se inventan."],
  ["Interpreta tasación y escenarios","Compara precio teórico, prima de mercado y spread. Q es la medida del modelo de valoración; P histórico son escenarios bajo supuestos. Ninguna es una probabilidad real certificada de ganar."],
  ["Usa las sensibilidades","3D spot×volatilidad y spot×tiempo mantienen las demás hipótesis fijas. Delta, gamma y tick son exposiciones locales; no describen una trayectoria futura. Guarda el Excel para conservar contrato y supuestos."]]},
 matrix:{title:"Comparar activos y riesgo de cartera",intro:"La comparación usa retornos en fechas comunes. No confunde la geometría de covarianza con una predicción empresarial.",view:"matrix",steps:[
  ["Define el universo","Introduce entre 2 y 15 tickers separados por comas. Pesos opcionales en decimales: 0.25, 0.25, 0.50. Deben sumar 1 y tener un peso por activo."],
  ["Limita la concentración","Puedes fijar un máximo por activo. Un máximo del 20% exige al menos cinco activos. Si no hay un límite, la frontera puede concentrar el capital: revísalo antes de interpretar sus resultados."],
  ["Revisa muestra y divisas","Sin series FX no se agrega riesgo de una cartera entre monedas. Los retornos locales pueden compararse, pero eso no equivale a rentabilidad en tu divisa base. Un mismo día tampoco garantiza cierres simultáneos."],
  ["Lee los gráficos","Correlación muestra dependencia lineal histórica. La frontera usa medias históricas inestables. La nube 2D/3D muestra retornos centrados; el contorno no es una región de probabilidad garantizada."],
  ["Descarga todas las combinaciones","Con cuatro empresas hay seis parejas y cuatro tríos. Descomprime el ZIP completo antes de abrir los HTML; comparte un archivo Plotly. CSV contiene retornos decimales originales; gráficos, retornos centrados en porcentaje."]]},
 instruments:{title:"Opciones, bonos regulares y valor liquidativo",intro:"Calculadoras especializadas sobre el núcleo compartido. Los inputs de esta pantalla son manuales y no constituyen cotizaciones descargadas.",view:"instruments",steps:[
  ["Elige el modelo adecuado","Opciones: europeas vanilla. Bonos: calendario regular de cupones, sin amortizaciones o fechas irregulares. NAV: activos menos pasivos en una única moneda."],
  ["Comprueba unidades","Las tasas y volatilidades se introducen en porcentaje en el formulario; el plazo, en años. El tipo de la curva plana es anual efectivo; dividend yield es continuo."],
  ["Distingue mercado de modelo","En el bono, el precio dirty de mercado opcional determina YTM/duración; la curva calcula el precio teórico. Si no introduces precio de mercado, se analizan los flujos al precio del modelo."],
  ["Calcula y exporta","Revisa controles y sensibilidades. El Excel conserva hipótesis editables y cálculos; no añade curvas, crédito o condiciones contractuales que no hayas aportado."]]},
 capabilities:{title:"Entender controles y límites",intro:"Las comprobaciones verifican identidades y disponibilidad. No convierten un modelo en un sistema de ejecución validado.",view:"capabilities",steps:[
  ["Distingue los estados","Comprobado: pasó ese control. Revisar: existe una advertencia. Faltan datos: no se ejecutó el método. Bloqueado: no se emite una valoración utilizable."],
  ["Separa valoración y backtest","Una valoración actual puede usar cuentas reexpresadas disponibles hoy. Un backtest necesita datos publicados en cada fecha histórica; los datos actuales de Yahoo/Financial Hub no acreditan ese PIT."],
  ["Lee la auditoría","La lista de 100 puntos identifica correcciones, cobertura y límites. Ejecución, libro de órdenes, funding y reconciliación con bróker no se presentan como disponibles si no existen esas conexiones."],
  ["Investiga antes de operar","La aplicación produce análisis y escenarios; no envía órdenes. No se ha certificado ejecución real ni capacidad predictiva. La revisión local es comentario experimental sobre evidencias, no una auditoría independiente."]]}
};
const GLOSSARY=[
 ["FCFF","Caja libre para todos los financiadores: NOPAT + D&A − Capex − ΔNWC. No equivale automáticamente a CFO−Capex."],
 ["WACC / Ke / g","WACC descuenta FCFF; Ke descuenta equity/dividendos; g es crecimiento perpetuo. WACC debe superar g en Gordon."],
 ["Sharpe histórico","Relaciona exceso de retorno con riesgo observado. La versión IID asume independencia; la corrección HAC considera autocorrelación bajo hipótesis y no garantiza rentabilidad."],
 ["VaR / ES","VaR es un umbral de pérdida de la muestra. ES promedia la masa de cola. Una muestra de 252 sesiones deja solo 2,52 observaciones de masa al 99%."],
 ["Drawdown","Caída desde un máximo anterior. Aquí se mide con cierres disponibles, no con pérdidas intradía ni liquidaciones por margen."],
 ["Probabilidad Q frente a P","Q sirve para valorar bajo el modelo. P histórico cambia con ventana, muestreo y drift. Una probabilidad Q de 90% no significa 90% de probabilidad real de beneficio."],
 ["Paridad, delta y cobertura","La paridad define unidades por warrant. La delta es exposición; la cobertura tiene signo contrario. Una cobertura local puede dejar de neutralizarse al cambiar spot, volatilidad o tiempo."],
 ["PIT y sesgos históricos","Point-in-time exige conocer qué era público en cada instante. Un histórico descargado hoy no demuestra un universo sin supervivencia ni datos originales sin reexpresiones."]
];

const AUDIT={status:"IDLE",data:null,filter:"CORREGIDO"};
const AUDIT_LABELS={CORREGIDO:"Fallos corregidos",CUBIERTO:"Controles existentes",LIMITACION:"Limitaciones",NO_APLICA:"Fuera del alcance",REVISAR:"Pendientes de medición"};
function auditTable(){
 const rows=(AUDIT.data?.items||[]).filter(row=>AUDIT.filter==="ALL"||row.status===AUDIT.filter);
 return `<div class="audit-scroll"><table class="data-table"><thead><tr><th>Nº</th><th>Riesgo</th><th>Estado</th><th>Evidencia y límite</th></tr></thead><tbody>${rows.map(row=>`<tr><td>${row.number}</td><td>${E(row.risk)}</td><td>${E(AUDIT_LABELS[row.status]||row.status)}</td><td>${E(row.evidence)}</td></tr>`).join("")}</tbody></table></div>`;
}
function auditPanel(){
 if(!AUDIT.data)return `<p class="muted">${AUDIT.status==="ERROR"?"No se ha podido cargar el catálogo. Puedes descargar el documento completo.":"Cargando matriz de controles…"}</p>`;
 return `<p>${E(AUDIT.data.definition)}</p><div class="audit-counts">${Object.entries(AUDIT.data.counts).map(([key,count])=>`<span><strong>${count}</strong> ${E(AUDIT_LABELS[key])}</span>`).join("")}</div><details class="audit-explorer"><summary>Explorar los 100 puntos y sus evidencias</summary><label class="field"><span>Mostrar</span><select id="audit-filter"><option value="ALL">Todos</option>${Object.keys(AUDIT_LABELS).map(key=>`<option value="${key}" ${AUDIT.filter===key?"selected":""}>${E(AUDIT_LABELS[key])}</option>`).join("")}</select></label><div id="audit-table">${auditTable()}</div></details>`;
}
async function loadAudit(){
 if(AUDIT.status!=="IDLE")return;AUDIT.status="LOADING";
 try{const data=await api("/desk/audit-checklist/summary");if(data.total!==100||data.items?.length!==100||!data.counts)throw Error("Catálogo incompleto");AUDIT.data=data;AUDIT.status="OK";}catch{AUDIT.status="ERROR";}
 const target=$("#audit-panel");if(target)target.innerHTML=auditPanel();
}

function renderGuide(){
 cleanMainPlots();const topic=JOURNEYS[S.helpTopic]?S.helpTopic:"start",entry=JOURNEYS[topic];
 let html=pageHead("GUÍA DE TRABAJO",entry.title,entry.intro);
 if(topic==="start")html+=`<div class="journey-grid">${Object.entries(JOURNEYS).filter(([k])=>k!=="start").map(([key,j],i)=>`<button class="journey-card" data-guide="${key}"><span class="journey-number">0${i+1}</span><strong>${E(j.title)}</strong><span>${E(j.intro)}</span><em>Ver recorrido →</em></button>`).join("")}</div>`;
 else html+=`<div class="guide-actions"><button class="button primary" data-view="${E(entry.view)}">Ir a ${E(entry.title.toLowerCase())} ↗</button><button class="button quiet" data-guide="start">Todos los recorridos</button></div><ol class="workflow-steps">${entry.steps.map(([title,body],i)=>`<li><span class="step-number">${i+1}</span><div><h3>${E(title)}</h3><p>${E(body)}</p></div></li>`).join("")}</ol>`;
 html+=`<section class="panel space-top"><div class="panel-head"><h3>Cómo leer los resultados</h3></div><div class="guide-glossary">${GLOSSARY.map(([name,text])=>`<details><summary>${E(name)}</summary><p>${E(text)}</p></details>`).join("")}</div></section><section class="panel space-top"><div class="panel-head"><h3>Auditoría cuantitativa</h3></div><div class="panel-body"><div id="audit-panel">${auditPanel()}</div><a class="button quiet" href="/desk/audit-checklist" download>↓ Auditoría completa con evidencias</a></div></section>`;
 $("#main").innerHTML=html;
 loadAudit();
}

const ACTIVE_DOWNLOADS=new Set();
async function downloadArtifact(anchor){
 const href=localDownloadUrl(anchor.getAttribute("href"),false);if(!href)return;
 if(ACTIVE_DOWNLOADS.has(href)){toast("Esta descarga ya se está preparando.");return;}
 const label=anchor.textContent;ACTIVE_DOWNLOADS.add(href);anchor.setAttribute("aria-busy","true");anchor.textContent="Preparando archivo…";
 status("Preparando descarga…","EL RESULTADO GUARDADO NO SE REFRESCA AL EXPORTAR");
 try{
  const response=await fetch(href,{credentials:"same-origin"});
  if(!response.ok){let reason="No se pudo generar el archivo";try{const value=await response.json();reason=value.detail||value.error||reason;}catch{}throw Error(typeof reason==="string"?reason:JSON.stringify(reason));}
  const blob=await response.blob();if(!blob.size)throw Error("El archivo está vacío. El análisis original se conserva.");
  const disposition=response.headers?.get?.("content-disposition")||"";
  const filename=disposition.match(/filename="([^"]+)"/)?.[1]||anchor.getAttribute("download")||"Finding_Alphas_export";
  const objectURL=URL.createObjectURL(blob),temporary=document.createElement("a");temporary.href=objectURL;temporary.download=filename;document.body.append(temporary);temporary.click();temporary.remove();setTimeout(()=>URL.revokeObjectURL(objectURL),30000);
  status("Descarga preparada",filename);toast("Archivo preparado: "+filename);
 }catch(error){toast(error.message);status("Descarga no generada",error.message,true);}
 finally{ACTIVE_DOWNLOADS.delete(href);if(document.contains(anchor)){anchor.textContent=label;anchor.removeAttribute("aria-busy");}}
}

document.addEventListener("click",event=>{
 const el=event.target.closest("button,a");if(!el)return;
 if(el.dataset.guide){event.preventDefault();S.helpTopic=JOURNEYS[el.dataset.guide]?el.dataset.guide:"start";view("guide");}
});
document.addEventListener("click",event=>{
 const anchor=event.target.closest("a[download]");if(!anchor)return;
 if(!localDownloadUrl(anchor.getAttribute("href")))return;
 event.preventDefault();downloadArtifact(anchor);
},true);
document.addEventListener("change",event=>{if(event.target.id==="audit-filter"){AUDIT.filter=event.target.value;$("#audit-table").innerHTML=auditTable();}});
