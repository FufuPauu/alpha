/* Simulated research manager. No broker connection. */
"use strict";
const PM={state:null,candidates:null,busy:false,drug:null,watch:null,tab:'discover',resultsTab:'research'};
const managerPreviousRender=render;
render=function(){document.body.classList.toggle('manager-mode',S.view==='manager');if(S.view==='manager')renderManager();else managerPreviousRender();};
async function loadManager(){
 PM.busy=true;
 try{
  const [state,candidates,watch,scan]=await Promise.all([api('/desk/manager'),api('/desk/manager/candidates'),api('/desk/manager/watch'),api('/desk/manager/discover')]);
  Object.assign(PM,{state,candidates,watch});
  if(scan.id){PM.scan=scan;reconcileThesisRevisions();PM.scanId=scan.id;if(scan.status==='running'&&!PM.polling)pollDiscovery();}
 }catch(error){toast(error.message);}
 finally{PM.busy=false;if(S.view==='manager'&&!['INPUT','TEXTAREA','SELECT'].includes(document.activeElement?.tagName))renderManager();}
}
function renderManager(){
 cleanMainPlots();
 const tabs=[['discover','Descubrir'],['evidence','Evidencia y tesis'],['portfolio','Cartera'],['monitor','Seguimiento']];
 $('#main').innerHTML=`<div class="manager-workspace">
  <header class="manager-heading"><div><span class="manager-eyebrow">GESTOR DE INVESTIGACIÓN · SIMULACIÓN</span><h1>Encontrar. Contrastar. Decidir.</h1><p>Datos fechados, cálculos conciliados y un mínimo de <strong>criterios sólidos y documentados</strong>.</p></div><button class="button quiet" data-manager="refresh">Actualizar datos</button></header>
  <nav class="manager-tabs" aria-label="Áreas del gestor">${tabs.map(([id,label])=>`<button type="button" data-manager-tab="${id}" aria-pressed="${PM.tab===id}">${label}</button>`).join('')}</nav>
  <div id="manager-content"></div></div>`;
 const content=$('#manager-content');
 if(PM.tab==='discover'){
  content.append(renderDiscoveryPanel(PM.scan));plotDiscovery(PM.scan?.result);
 }else if(PM.tab==='evidence'){
  content.innerHTML=panel('Una tesis necesita pruebas',`<div class="panel-body"><p>Selecciona «Evidencia» en una empresa investigada. Cada criterio muestra estado, fuente y periodo. Los diagnósticos calculados y las opiniones pendientes no cuentan como criterios superados.</p><p>La selección exige evidencia coherente, no alcanzar 29 criterios. Un juicio cualitativo no se deduce del PER, del margen ni de un ETF.</p></div>`);
  if(PM.quality)renderQualityTable(PM.quality);
 }else if(PM.tab==='portfolio')renderManagerPortfolio(content);
 else renderManagerMonitor(content);
 if(!PM.state&&!PM.busy)loadManager();
}
function renderManagerPortfolio(content){
 const s=PM.state,m=s?.marks;
 if(!s){content.innerHTML='<div class="manager-empty">Cargando el libro de la cartera…</div>';return;}
 content.innerHTML=`<div class="manager-kpis">${metric('Efectivo',n(s.cash_eur)+' €')}${metric('Reserva fiscal',n(s.tax_reserve_eur)+' €','Estimación segregada')}${metric('Disponible',n(s.available_eur)+' €')}${metric('P&L realizado',n(s.realized_pnl_eur)+' €')}</div>
 ${m?`<div class="manager-kpis">${metric('Valor bruto',m.complete?n(m.nav_eur)+' €':'Sin dato completo')}${metric('Tras reserva fiscal',m.complete?n(m.nav_after_reserve_eur)+' €':'Sin dato completo')}${metric('P&L latente',m.complete?n(m.unrealized_pnl_eur)+' €':'Sin dato completo','No es efectivo disponible')}</div>`:''}
 <div class="grid two">${panel('Política de la cartera','<div class="panel-body"><p>25.000 € iniciales. Europa 60% · EE. UU. 30% · emergentes 10%.</p><p>Value 60% · grandes 20% · small/mid 20%, categorías excluyentes.</p><p>Máximo inicial por empresa: 10% del coste. El efectivo se conserva si faltan tesis válidas. Las cuotas de investigación no son pesos de compra.</p></div>')}${panel('Libro y resultados',`<div class="panel-body"><p>Simulación con lotes FIFO, comisiones, pérdidas y ganancias. Los datos de mercado ausentes impiden publicar un NAV completo.</p><a class="button quiet" href="/desk/manager/journal" download>Descargar diario JSON</a><p class="manager-muted">Diario de compras simuladas automaticas y tickets manuales. No hay conexion a un broker.</p></div>`)}</div>
 ${panel('Posiciones',genericTable(s.lots||[],[['ticker','Empresa'],['remaining','Unidades'],['cost','Coste pendiente (céntimos €)'],['region','Región'],['style','Estilo'],['execution_policy','Modalidad',v=>v==='PROVISIONAL_PAPER_V1'?'Provisional':'Documentada']]))}${(s.lots||[]).filter(l=>l.execution_policy==='PROVISIONAL_PAPER_V1').map(l=>panel('Riesgos pendientes: '+E(l.ticker),'<div class="panel-body"><ul>'+l.unverified_risks.map(r=>'<li>'+E(r)+'</li>').join('')+'</ul></div>')).join('')}
 <p class="manager-muted">${E(s.tax_definition||'')}</p>`;
}
function renderManagerMonitor(content){
 const w=PM.watch;
 content.innerHTML=panel('Seguimiento de empresas',`<div class="panel-body"><div class="manager-status"><span class="manager-badge ${w?.alive?'ok':''}">${w?.alive?'Monitor activo':'Monitor detenido'}</span><span>Recalcula y registra alertas; no ejecuta operaciones.</span></div><form id="watch-form" class="form-grid"><label class="field"><span>Empresas a vigilar</span><input name="tickers" required placeholder="AAPL, SAN.MC" value="${E((w?.tickers||[]).join(', '))}"><small>Hasta 15 tickers, separados por comas.</small></label><label class="field"><span>Intervalo (minutos)</span><input name="minutes" type="number" value="${n((w?.interval_seconds||1800)/60,0)}" min="15" max="1440" required></label><div class="manager-actions"><button class="button primary" type="submit">Activar seguimiento</button><button class="button quiet" type="button" data-manager="stop">Detener</button></div></form><p class="manager-muted">Última ronda: ${E(w?.cycles?.at(-1)?.at||'No ejecutada')}. Requiere el ordenador y el servidor encendidos.</p></div>`);
 const auto=w?.autonomy||{};
 content.innerHTML=panel(auto.execution_location==='GITHUB_ACTIONS'?'Gestor cloud':'Gestor simulado en segundo plano',`<div class="panel-body"><p>Compras provisionales: ${auto.allow_provisional?'permitidas con limites':'desactivadas'}</p><p>${auto.execution_location==='GITHUB_ACTIONS'?'GitHub cloud: ':''}${auto.enabled?'Activado':'Pausado'} · ${E(auto.phase||'Iniciando')} · ${E(auto.current_job||'')}</p>${auto.execution_location==='GITHUB_ACTIONS'?'<a class="button quiet" href="https://github.com/FufuPauu/alpha/actions/workflows/paper-cloud.yml" target="_blank" rel="noopener">Ver ejecuciones en GitHub</a>':''}<p>Explora cada 6 horas, prioriza empresas menos investigadas y permite compras simuladas provisionales tras superar los controles cuantitativos, sin aprobar las carencias cualitativas. Límites: 500 EUR/entrada, 20% agregado provisional y 10% de efectivo disponible. ${auto.execution_location==='GITHUB_ACTIONS'?'Se ejecuta en GitHub aunque tu PC este apagado. La pausa afecta a las proximas rondas.':'Requiere PC encendido y sesion de Windows iniciada.'} Las ventas automáticas no están implementadas.</p><button class="button" id="toggle-autonomy">${auto.enabled?'Pausar gestor':'Activar gestor'}</button><ul>${(auto.cycles?.at(-1)?.decisions||[]).slice(0,30).map(d=>`<li>${E(d.ticker)}: ${E(d.action)} · ${E(d.reason||'')}${d.execution_policy==='PROVISIONAL_PAPER_V1'?'<strong> Compra provisional</strong>':''}<ul>${(d.unverified_risks||[]).map(r=>`<li>${E(r)}</li>`).join('')}</ul></li>`).join('')}</ul><p>${E(auto.cycles?.at(-1)?.error||'')}</p></div>`)+content.innerHTML;
 content.querySelector('#toggle-autonomy').onclick=async()=>{try{await post('/desk/manager/autonomy',{enabled:!auto.enabled});await loadManager();}catch(e){toast(e.message);}};
 const saved=PM.candidates?.items||[];
 content.innerHTML+=panel('Análisis guardados',`<div class="manager-table-wrap"><table class="data-table"><thead><tr><th>Empresa</th><th>Método sectorial</th><th>Evidencia</th><th>Abrir</th></tr></thead><tbody>${saved.map(r=>`<tr><td><strong>${E(r.ticker)}</strong></td><td>${E(r.sector?.method||'Sin método')}</td><td>${n(r.quality?.documented_passes||0,0)}  documentados criterios</td><td><button class="button small" data-analysis="${E(r.id)}">Análisis</button></td></tr>`).join('')||'<tr><td colspan="4">Todavía no hay análisis guardados.</td></tr>'}</tbody></table></div>`);
 content.innerHTML+=panel('Investigación de fármacos',`<div class="panel-body"><p>Nombre genérico concreto. Fuentes: ClinicalTrials.gov, PubChem y FDA. No se infiere la propiedad del fármaco por coincidencia de nombre.</p><form id="drug-form" class="manager-search-bar"><label class="field"><span>Principio activo</span><input name="drug" required minlength="2" maxlength="100" placeholder="Nombre genérico exacto"></label><button type="submit" class="button primary">Investigar</button></form>${PM.drug?`<p>${E(PM.drug.research.drug)} · ${PM.drug.research.studies.length} ensayos</p><a class="button quiet" href="${E(PM.drug.pdf)}" download>Descargar dossier</a>`:''}</div>`);
}
document.addEventListener('click',async event=>{
 const tab=event.target.closest('[data-manager-tab]');
 if(tab){PM.tab=tab.dataset.managerTab;renderManager();return;}
 const target=event.target.closest('[data-manager]');
 if(target?.dataset.manager==='refresh')loadManager();
 if(target?.dataset.manager==='stop')try{await post('/desk/manager/watch',{enabled:false,tickers:[]});await loadManager();}catch(error){toast(error.message);}
});
document.addEventListener('submit',async event=>{
 if(event.target.id==='watch-form'){
  event.preventDefault();const fd=new FormData(event.target);
  try{await post('/desk/manager/watch',{enabled:true,tickers:String(fd.get('tickers')).split(/[,;\s]+/).filter(Boolean),interval_seconds:Number(fd.get('minutes'))*60});await loadManager();}catch(error){toast(error.message);}
 }
 if(event.target.id==='drug-form'){
  event.preventDefault();const button=event.target.querySelector('button');button.disabled=true;
  try{PM.drug=await api('/desk/manager/drug?name='+encodeURIComponent(new FormData(event.target).get('drug')));renderManager();}catch(error){toast(error.message);}finally{button.disabled=false;}
 }
});

function renderQualityTable(quality){
 const prior=$('#quality-review');if(prior)prior.remove();
 const node=document.createElement('section');node.id='quality-review';node.className='panel space-top';
 const labels={PASS:'Supera umbral',FAIL:'No supera umbral',UNKNOWN:'Sin evidencia',REVIEW:'Revisar',COMPUTED:'Cálculo parcial',NOT_APPLICABLE:'No aplicable'};
 node.innerHTML=`<div class="panel-head"><h3>32 criterios de negocio + 15 cuantitativos + 15 subjetivos</h3></div><div class="panel-body"><p><strong>${quality.summary.documented_passes||0}  documentados criterios superados con evidencia.</strong> ${quality.summary.known}/${quality.summary.applicable} con cálculo disponible; estos no sustituyen los PASS. ${E(quality.decision)}. No es una probabilidad de acertar.</p><p>${E(quality.definitions.join(' '))}</p><div class="audit-scroll"><table class="data-table"><thead><tr><th>ID / criterio</th><th>Estado</th><th>Dato</th><th>Definición y límite</th></tr></thead><tbody>${quality.criteria.map(r=>`<tr><td>${E(r.id)} · ${E(r.label)}</td><td>${E(labels[r.status])}</td><td>${E(r.value===null?'N/D':typeof r.value==='number'?n(r.value,4):JSON.stringify(r.value))}</td><td>${E(r.definition)}${r.analyst_evidence?'<p>'+E(r.analyst_evidence.claim)+'</p><p>Contraevidencia: '+E(r.analyst_evidence.counterevidence)+'</p>':''}<br>${r.sources.slice(0,2).map(s=>link(s,'Fuente')).join(' ')}</td></tr>`).join('')}</tbody></table></div><details><summary>Aportar evidencia y una interpretación contrastable</summary><form id="quality-evidence-form" class="form-grid"><label class="field"><span>Criterio</span><select name="criterion">${quality.criteria.map(r=>`<option value="${E(r.id)}">${E(r.id+' · '+r.label)}</option>`).join('')}</select></label><label class="field"><span>Fuente URL</span><input type="url" name="source" required></label><label class="field"><span>Fecha publicada ISO con zona horaria</span><input name="date" required placeholder="AAAA-MM-DDTHH:MM:SS+00:00"></label><label class="field"><span>Hecho observado e interpretación (mín. 10 caracteres)</span><textarea name="claim" minlength="10" maxlength="3000" required></textarea></label><label class="field"><span>Contraevidencia / qué invalidaría la tesis</span><textarea name="counterevidence" minlength="10" maxlength="3000" required></textarea></label><button class="button primary" type="submit">Guardar revisión y conservar original</button></form><p>Opinión atribuida al analista, no hecho verificado ni aprobación automática. Crea otro snapshot y PDF.</p></details></div>`;
 ($('#manager-content')||$('#main')).append(node);
 const inputs=document.createElement('details');inputs.className='panel-body';inputs.innerHTML='<summary>Diagnósticos avanzados con inputs explícitos</summary><p>Claves admitidas: ff6, intangibles, operating_leverage y covenants. Especificación y fórmulas en la guía de calidad del repositorio. Rechaza periodos/unidades incompatibles y no cambia el DCF original.</p><form id="business-quant-form" class="form-grid"><label class="field"><span>Inputs JSON de los modelos</span><textarea name="inputs" required placeholder="{}"></textarea></label><label class="field"><span>Fuentes JSON por modelo (opcional)</span><textarea name="sources" placeholder="{}"></textarea></label><button class="button primary" type="submit">Calcular y guardar revisión</button></form>';node.append(inputs);
 const review=document.createElement('details');review.className='panel-body';
 review.innerHTML='<summary>Contraste documental final de la tesis</summary><p>Declaraci?n del revisor identificado. No modifica ratios, no convierte desconocidos en PASS y no elude controles matem?ticos. Dos fuentes distintas con fecha, extracto y notas de contraste; l?mites aceptados con justificaci?n.</p><form id="thesis-review-form" class="form-grid"><label class="field"><span>Revisor</span><input name="reviewer" required minlength="3"></label><label class="field"><span>Contrastes de fuentes (JSON)</span><textarea name="source_checks" required placeholder="[]"></textarea></label><label class="field"><span>L?mites aceptados (JSON: pendiente ? justificaci?n)</span><textarea name="accepted_limits" placeholder="{}"></textarea></label><button class="button primary" type="submit">Guardar revisi?n en una nueva captura</button></form>';node.append(review);
}
async function pollDiscovery(){
 const identifier=PM.scanId;if(!identifier)return;PM.polling=true;
 try{const scan=await api('/desk/manager/discover/'+identifier);if(PM.scanId!==identifier)return;PM.scan=scan;if(S.view==='manager'&&!['INPUT','TEXTAREA','SELECT'].includes(document.activeElement?.tagName))renderManager();if(scan.status==='running')setTimeout(pollDiscovery,1500);else await loadManager();}
 catch(error){toast(error.message);PM.scan={status:'error',message:error.message};if(S.view==='manager')renderManager();}
 finally{if(PM.scan?.status!=='running')PM.polling=false;}
}
document.addEventListener('submit',async event=>{
 if(event.target.id!=='discovery-form')return;event.preventDefault();const fd=new FormData(event.target);
 try{const settings=discoveryPayload(event.target);const submitted=await post('/desk/manager/discover',settings);PM.discoverySettings=settings;PM.scanId=submitted.id;PM.scan={id:submitted.id,status:'running',progress:0,message:'Descubriendo empresas…'};renderManager();pollDiscovery();}catch(error){toast(error.message);}
});
document.addEventListener('click',async event=>{const el=event.target.closest('[data-quality]');if(!el)return;try{PM.qualityId=el.dataset.quality;PM.quality=await api('/desk/manager/quality/'+PM.qualityId);PM.tab='evidence';if(S.view==='manager')renderManager();}catch(error){toast(error.message);}});
document.addEventListener('click',async event=>{const el=event.target.closest('[data-open-quality]');if(!el)return;try{PM.qualityId=el.dataset.openQuality;PM.quality=await api('/desk/manager/quality/'+PM.qualityId);PM.tab='evidence';view('manager');}catch(error){toast(error.message);}});
document.addEventListener('submit',async event=>{if(event.target.id!=='quality-evidence-form')return;event.preventDefault();const fd=new FormData(event.target);try{const reviewed=await post('/desk/manager/evidence/'+PM.qualityId,Object.fromEntries(['criterion','claim','counterevidence','source','date'].map(k=>[k,fd.get(k)])));PM.qualityId=reviewed.id;PM.quality=reviewed.quality;toast('Revisión guardada; original conservado. Abre el nuevo análisis '+reviewed.id.slice(0,8));renderManager();loadHistory();}catch(error){toast(error.message);}});
document.addEventListener('submit',async event=>{if(event.target.id!=='business-quant-form')return;event.preventDefault();const fd=new FormData(event.target);try{const revised=await post('/desk/manager/quant/'+PM.qualityId,{inputs:JSON.parse(String(fd.get('inputs'))),sources:JSON.parse(String(fd.get('sources')||'{}'))});PM.qualityId=revised.id;PM.quality=revised.quality;renderManager();loadHistory();toast('Cálculo guardado en nueva revisión; originales conservados.');}catch(error){toast(error.message);}});

if(location.hash==='#manager')view('manager');

document.addEventListener('submit',async event=>{if(event.target.id!=='thesis-review-form')return;event.preventDefault();const fd=new FormData(event.target);try{const review=await post('/desk/manager/thesis_review/'+PM.qualityId,{reviewer:String(fd.get('reviewer')),source_checks:JSON.parse(String(fd.get('source_checks'))),accepted_limits:JSON.parse(String(fd.get('accepted_limits')||'{}'))});toast('Revisi?n guardada: '+review.research_validation.status);PM.qualityId=review.id;PM.quality=await api('/desk/manager/quality/'+review.id);await loadManager();renderManager();}catch(error){toast(error.message);}});

function reconcileThesisRevisions(){
 const result=PM.scan?.result;if(!result)return;
 const revisions=(PM.candidates?.items||[]).filter(r=>r.root_analysis_id);
 for(const row of result.deep_analyses||[]){
  const revision=revisions.find(r=>r.root_analysis_id===(row.root_analysis_id||row.analysis_id));if(!revision)continue;
  row.root_analysis_id=revision.root_analysis_id;row.analysis_id=revision.id;row.research_validation=revision.research_validation;
  row.quality_summary=revision.quality;row.pdf=revision.downloads?.pdf;row.excel=revision.downloads?.excel;
 }
 const list=result.shortlist;if(list){
  list.items=(list.items||[]).map(r=>(result.deep_analyses||[]).find(d=>d.ticker===r.ticker)||r);
  list.validated_items=list.items.filter(r=>r.research_validation?.status==='VALIDATED');
  list.provisional_items=list.items.filter(r=>r.research_validation?.status!=='VALIDATED');
 }
 result.ranked_analyses=(result.ranked_analyses||[]).map(r=>(result.deep_analyses||[]).find(d=>d.ticker===r.ticker)||r);
}
