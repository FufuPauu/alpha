"use strict";
/* View model only. Every ratio and selection gate is computed on the server. */
const DISCOVERY_PERCENT_FIELDS=['min_roe','min_revenue_growth','min_observed_coverage','value_min_margin_of_safety','min_margin_of_safety','max_model_fragility','max_mc_rejection','min_business_coverage','max_annual_volatility','min_roic_spread','min_roiic_3y','min_roiic_5y','max_terminal_ev_share','max_debt_to_assets','min_cfo_margin','min_fcf_margin','min_operating_margin','min_net_margin','max_capex_to_sales'];
const DISCOVERY_GROUPS=[
 ['Empresa y rentabilidad',[
  ['min_cap_eur','Capitalización mínima (€)',50000000],['max_cap_eur','Capitalización máxima (€)'],
  ['min_roe','ROE mínimo (%)'],['min_revenue_growth','Crecimiento ingresos mínimo (%)'],
  ['min_operating_margin','Margen EBIT mínimo (%)'],['min_net_margin','Margen neto mínimo (%)'],
  ['min_roic_spread','ROIC−WACC mínimo en 5 FY (pp)'],['min_roiic_3y','ROIIC 3 años mínimo (%)'],['min_roiic_5y','ROIIC 5 años mínimo (%)']]],
 ['Caja, solvencia y liquidez de balance',[
  ['min_current_ratio','Activo/pasivo corriente mínimo (x)'],['min_quick_ratio','Quick ratio estricto mínimo (x)'],
  ['min_cash_only_ratio','Caja/pasivo corriente mínimo (x)'],['min_cfo_to_current_liabilities','CFO/pasivo corriente mínimo (x)'],
  ['max_debt_to_assets','Deuda/activos máximo (%)'],['max_debt_to_equity','Deuda/patrimonio máximo (x)'],
  ['max_net_debt_to_ebitda','Deuda neta/EBITDA máximo (x)'],['min_interest_coverage','EBIT/intereses mínimo (x)'],
  ['min_cfo_margin','Margen CFO mínimo (%)'],['min_fcf_margin','Margen CFO−Capex mínimo (%)'],
  ['min_fcf_conversion','Caja tras Capex/beneficio 5 FY mínimo (x)'],['max_capex_to_sales','Capex/ingresos máximo (%)']]],
 ['Valoración y escenarios',[
  ['max_price_earnings','PER sobre beneficio común FY máximo (x)'],['max_price_book','Capitalización/patrimonio común máximo (x)'],
  ['value_min_margin_of_safety','Margen de seguridad para VALUE (%)',30],['min_margin_of_safety','Margen de seguridad mínimo global (%)'],
  ['max_model_fragility','Máx. valores DCF bajo spot (%)',65],['max_terminal_ev_share','Peso máximo del terminal en EV (%)']]],
 ['Mercado y controles de datos',[
  ['min_average_daily_volume_20d','Volumen medio mínimo, 20 sesiones (acciones/día)'],['max_annual_volatility','Volatilidad anual máxima (%)'],
  ['max_mc_rejection','Máx. trayectorias rechazadas (%)',5],['min_observed_coverage','Cobertura mínima del prefiltro (%)',45],
  ['min_business_coverage','Cobertura empresarial mínima (%)',15]]]
];
const SCREEN_FAILURE_LABELS={
 INSUFFICIENT_SOLID_EVIDENCE:'Menos de criterios sólidos y documentados',ACCOUNTING_BALANCE_MISMATCH:'Balance sin conciliar',
 SEVERE_CASH_CONVERSION_DETERIORATION:'Deterioro grave de conversión a caja',YEAR1_FORECAST_REVIEW:'Año 1 sin conciliación suficiente',
 STALE_FINANCIAL_REPORT:'Estados financieros antiguos',VALUATION_INCOMPLETE:'Valoración incompleta',VALUATION_MC_UNAVAILABLE:'Sin Monte Carlo de valoración',
 MC_NOT_CONVERGED:'Monte Carlo sin convergencia',MC_QUANTILE_ORDER:'Cuantiles inconsistentes',MC_REJECTION:'Exceso de trayectorias rechazadas',
 MODEL_FRAGILITY:'Fragilidad superior al límite',KNOWN_CRITICAL_BUSINESS_FAIL:'Criterio crítico fallido',BUSINESS_COVERAGE:'Faltan cálculos empresariales',
 HISTORICAL_RISK_UNAVAILABLE:'Riesgo histórico no verificable',MATH_CHECKPOINT_FAIL:'Control matemático fallido',CROSS_LAYER_FAIL:'Contraste entre capas fallido',
 ANALYSIS_UNAVAILABLE:'Análisis no disponible',MARGIN_OF_SAFETY:'Margen de seguridad insuficiente',OBSERVED_COVERAGE:'Ratios preliminares insuficientes',
 CAP_MIN_OR_MISSING:'Capitalización insuficiente o ausente',CAP_MAX:'Capitalización máxima',SECTOR_FILTER:'Sector excluido',COUNTRY_FILTER:'País excluido'
};
for(const [,fields] of DISCOVERY_GROUPS)for(const [key,label] of fields)SCREEN_FAILURE_LABELS[key.toUpperCase()]=label+' · no supera o falta el dato';
function discoveryAccess(r){
 return `<div class="manager-row-actions">${r.analysis_id?`<button class="button small quiet" data-analysis="${E(r.analysis_id)}">Análisis</button><button class="button small quiet" data-quality="${E(r.analysis_id)}">Evidencia</button>`:''}
 ${r.pdf?`<a href="${E(r.pdf)}" class="manager-download" download>PDF ↓</a>`:''}${r.excel?`<a href="${E(r.excel)}" class="manager-download" download>Excel ↓</a>`:''}</div>`;
}
function discoveryPasses(r){return r.evidence_gate?.documented_passes??r.quality_summary?.documented_passes??0;}
function discoverySelectable(r){return r.quantitative_eligible&&discoveryPasses(r)>=3&&r.evidence_gate?.status==='PASS';}
function discoveryRows(rows){
 return `<div class="manager-table-wrap"><table class="data-table manager-research-table"><thead><tr><th>Empresa</th><th>Evidencia</th><th>Valoración</th><th>Qué exige revisión</th><th>Acciones</th></tr></thead><tbody>
 ${rows.map((r,i)=>{
  const v=r.valuation||{},pass=discoveryPasses(r),cash=r.financial_facts?.cash_conversion?.status;
  const reasons=r.filter_failures||[];
  return `<tr><td><strong>${E(r.ticker)}</strong><span>${E(r.name||'')}</span><small>${E(r.sector||'Sin sector')} · ${E(r.region)}</small></td>
   <td><b>${n(pass,0)}  documentados</b><span class="manager-badge ${discoverySelectable(r)?'ok':'pending'}">${r.research_validation?.status==='VALIDATED'?'Tesis validada':discoverySelectable(r)?'Candidata provisional':r.unmeasured_filters?.length?'Datos insuficientes':'No seleccionable'}</span><small>${n(r.quality_summary?.known||0,0)} cálculos disponibles; no son PASS</small></td>
   <td><span>Spot <b>${n(v.spot)}</b> · modelo <b>${n(v.base_price)}</b> ${E(r.currency||'')}</span><small>Margen de seguridad ${pct(v.margin_of_safety)}</small><small>Índice de prioridad ${r.rank_score==null?'—':n(r.rank_score,1)+'/100'}</small></td>
   <td>${cash==='SEVERE'?'<span class="manager-badge danger">Caja: deterioro grave</span>':''}<span>${E(reasons.length?SCREEN_FAILURE_LABELS[reasons[0]]||reasons[0]:'Revisar tesis y fuentes')}</span><small>${E(r.reason||'Sin aprobación automática de compra')}</small><button type="button" class="text-button" data-discovery-detail="${i}">Ver cálculos y ${n(reasons.length,0)} controles</button></td>
   <td>${discoveryAccess(r)}</td></tr>`;
 }).join('')||'<tr><td colspan="5"><div class="manager-empty">No hay empresas en esta vista. Los requisitos no se rebajan para completar una lista.</div></td></tr>'}</tbody></table></div>`;
}
function renderDiscoveryPanel(scan){
 const result=scan?.result,legacy=result&&(!String(result.screen_version||'').startsWith('discovery-v6')||(result.request?.filters?.min_passed_criteria||0)>=29),f=result?.funnel;
 const section=document.createElement('section');section.id='company-discovery';
 section.innerHTML=`<section class="manager-card"><div class="manager-card-head"><div><h2>Buscar empresas</h2><p>Universo público de Financial Hub. Investigación con cuentas, escenarios y riesgo del núcleo compartido.</p></div><span class="manager-badge">Evidencia sólida · controles obligatorios</span></div>
  <form id="discovery-form"><div class="manager-search-bar">
   <label class="field"><span>Amplitud</span><select name="pages"><option value="0" selected>Recorrido completo por país (hasta límite del proveedor)</option><option value="1">Rápida · hasta 1.500 filas</option><option value="2">Amplia · hasta 3.000 filas</option><option value="5">Extensa · hasta 7.500 filas</option><option value="10">Intensiva · hasta 15.000 filas</option></select></label>
   <label class="field"><span>Empresas a investigar</span><input name="research_budget" type="number" min="0" max="60" value="30" required></label>
   <label class="field"><span>Lista objetivo</span><input name="deep_count" type="number" min="0" max="15" value="10" required></label>
   <label class="field"><span>Trayectorias iniciales</span><select name="simulations"><option value="1000">1.000</option><option value="5000" selected>5.000</option><option value="20000">20.000</option><option value="50000">50.000</option></select></label>
   <button class="button primary" type="submit" ${scan?.status==='running'?'disabled':''}>${scan?.status==='running'?'Investigando…':'Buscar e investigar'}</button>
  </div><input type="hidden" name="min_passed_criteria" value="3">
  <details class="manager-filters"><summary>Filtros de ratios, liquidez y riesgo <span>Opcionales · un dato ausente no supera el filtro</span></summary>
   ${DISCOVERY_GROUPS.map(([title,fields])=>`<fieldset><legend>${title}</legend><div class="manager-filter-grid">${fields.map(([key,label,value])=>`<label class="field"><span>${label}</span><input type="number" step="any" name="${key}" value="${value??''}" placeholder="Sin filtro"></label>`).join('')}</div></fieldset>`).join('')}
   <fieldset><legend>Mercados y supuestos</legend><div class="manager-filter-grid"><label class="field"><span>Países del emisor (ISO)</span><input name="countries" placeholder="ES, FR, DE, US"></label><label class="field"><span>Sectores exactos, separados por coma</span><input name="sectors" placeholder="Todos los sectores"></label><label class="field"><span>Reutilizar cálculos compatibles</span><select name="reuse_recent"><option value="true">Mismo código e inputs, hasta 6 h</option><option value="false">Recalcular</option></select></label><label class="field"><span>Recorrido del universo</span><select name="restart_universe"><option value="false">Continuar desde las páginas guardadas</option><option value="true" selected>Amplia desde cero (predeterminado)</option></select></label><label class="field"><span>ERP manual (%), opcional</span><input name="erp" type="number" step="0.1" placeholder="Documentado por país; manual: 2"><small>Vacío: fuente y fecha automáticas. 2 significa supuesto manual del 2%.</small></label><label class="field manager-wide"><span>Rf por divisa (JSON, tasas en decimales)</span><textarea name="rf_by_currency" placeholder="{}" rows="2"></textarea><small>USD/EUR automáticos. Otras divisas necesitan una referencia documentada; no se usa la tasa de otro país.</small></label></div></fieldset>
   <p class="manager-muted">Quick ratio exige efectivo, inversiones CP y clientes. No se inventa un componente ausente. El volumen bursátil no acredita spread ni profundidad. Las financieras necesitan sus ratios regulatorios propios.</p>
  </details></form>
  <div class="manager-source-line"><span>Europa 60% · EE. UU. 30% · emergentes 10%</span><span>Value 60% · grandes 20% · small/mid 20%</span><span>Objetivos de investigación; no órdenes ni pesos ejecutados</span></div></section>
  ${scan?`<section class="manager-progress" role="status"><strong>${E(scan.message||'Preparando búsqueda')}</strong><span>${pct(scan.progress,0)}</span><progress max="1" value="${scan.progress||0}"></progress></section>`:''}
  ${legacy?'<div class="manager-callout">Esta búsqueda es anterior al política de evidencia anterior y al nuevo diagnóstico de caja. Repite la investigación; sus antiguas finalistas no se consideran aprobadas.</div>':''}
  ${f?`<div class="manager-funnel">${[['Universo',f.discovered],['Prefiltro',f.prefilter_passed],['Investigadas',f.attempted],['Valoración completa',f.valued],['Candidatas',legacy?0:f.finalists]].map(([label,value])=>`<div><b>${n(value,0)}</b><span>${label}</span></div>`).join('')}</div>`:''}
  <div id="discovery-results"></div>`;
 const form=section.querySelector('#discovery-form'),settings=PM.discoverySettings||scan?.request||result?.request||{};
 for(const key of ['pages','deep_count','research_budget','simulations','reuse_recent','restart_universe'])if(settings[key]!==undefined)form.elements[key].value=String(settings[key]);
 form.elements.rf_by_currency.value=JSON.stringify(settings.rf_by_currency||{});if(settings.erp!=null)form.elements.erp.value=String(settings.erp*100);
 for(const [key,value] of Object.entries(settings.filters||{}))if(form.elements[key]&&key!=='min_passed_criteria')form.elements[key].value=value==null?'':Array.isArray(value)?value.join(', '):String(DISCOVERY_PERCENT_FIELDS.includes(key)?value*100:value);
 if(legacy&&!PM.discoverySettings){form.elements.restart_universe.value='true';form.elements.pages.value='0';}
 const target=section.querySelector('#discovery-results');
 if(result){
  const rows=PM.resultsTab==='validated'?(result.shortlist?.validated_items||[]):PM.resultsTab==='final'?(legacy?[]:(result.shortlist?.provisional_items||result.shortlist?.items||[]).filter(discoverySelectable)):result.ranked_analyses||result.deep_analyses||[];
  PM.visibleResearchRows=rows;
  target.innerHTML=discoveryCoverageHTML(result)+`<section class="manager-card"><div class="manager-card-head"><div><h2>Resultados de investigación</h2><p>El índice ordena la revisión. Ni su puntuación ni los cálculos disponibles sustituyen la solidez de la evidencia.</p></div><a class="manager-download" href="/desk/manager/discover/${E(scan.id)}" download>Auditoría JSON ↓</a></div>
    <div class="manager-result-tabs">${[['research','Investigadas'],['final','Candidatas provisionales'],['validated','Tesis validadas'],['universe','Universo']].map(([key,label])=>`<button type="button" data-discovery-view="${key}" aria-pressed="${PM.resultsTab===key}">${label}</button>`).join('')}</div>
    ${PM.resultsTab==='universe'?'<div class="manager-universe"><label class="field"><span>Buscar en todo el universo descargado</span><input id="discovery-universe-query" placeholder="Empresa, ticker, país o sector"></label><div id="manager-universe-rows"></div></div>':discoveryRows(rows)}
    ${result.shortlist?`<details class="manager-method"><summary>Cuotas pendientes y alcance de la búsqueda</summary><p>${E(result.universe_definition)}</p><p>Déficit por región: ${E(JSON.stringify(result.shortlist.region_shortfall))}. Por estilo: ${E(JSON.stringify(result.shortlist.style_shortfall))}.</p><p>${n(result.research_sample?.blocked_currency?.length||0,0)} empresas sin Rf de su divisa. La muestra es parcial y ordenada por capitalización en origen.</p></details>`:''}</section><div id="discovery-inspector"></div>`;
  if(PM.resultsTab==='universe')renderUniverseRows(target.querySelector('#manager-universe-rows'),result.items||[]);
  if(PM.detailTicker){const row=rows.find(r=>r.ticker===PM.detailTicker);if(row)target.querySelector('#discovery-inspector').innerHTML=discoveryInspector(row);}
 }
 return section;
}
function renderUniverseRows(target,items){
 const query=(PM.universeQuery||'').toLocaleLowerCase(),matches=items.filter(r=>[r.ticker,r.name,r.country,r.sector].join(' ').toLocaleLowerCase().includes(query));
 target.innerHTML=`<p class="manager-muted">${n(matches.length,0)} coincidencias. Se muestran las primeras 100; la búsqueda consulta todas las filas descargadas.</p><div class="manager-table-wrap"><table class="data-table"><thead><tr><th>Empresa</th><th>Región / país</th><th>Sector</th><th>Fecha / prefiltro</th></tr></thead><tbody>${matches.slice(0,100).map(r=>`<tr><td><button class="text-button" data-ticker="${E(r.ticker)}">${E(r.ticker)} · ${E(r.name)}</button></td><td>${E(r.region)} / ${E(r.country)}</td><td>${E(r.sector||'Sin sector')}</td><td>${E(r.as_of)} · ${n(r.preliminary_score,1)}</td></tr>`).join('')}</tbody></table></div>`;
}
function discoveryInspector(row){
 const facts=row.financial_facts||{},cash=facts.cash_conversion||{},forecast=row.forecast_reconciliation||{},v=row.valuation||{},p=v.percentiles||{};
 const cashLabels={SEVERE:'Deterioro grave',REVIEW:'Revisar deterioro',NO_RULE_ALERT:'Sin alerta de estas reglas',INSUFFICIENT_DATA:'Historia insuficiente',NOT_MEANINGFUL_WITH_LOSS_OR_MISSING:'No interpretable con pérdidas o datos ausentes',NOT_APPLICABLE:'Método industrial no aplicable'};
 return `<section class="manager-card manager-inspector"><div class="manager-card-head"><div><h2>${E(row.ticker)} · pruebas y diagnóstico</h2><p>${E(row.research_assessment?.conclusion||'Snapshot antiguo: recalcula para aplicar la nueva política.')}</p></div><button class="button quiet" data-close-inspector>Cerrar</button></div>
  <details class="manager-method"><summary>Perfil completo de la empresa y procedencia</summary><p>${E(row.company_profile?.description||row.company_profile?.longBusinessSummary||'Perfil no disponible: no se reconstruye con frases gen?ricas.')}</p><p>${E(row.company_profile?.source||'Sin fuente de perfil')}</p></details><div class="manager-inspector-grid"><section><h3>Conversión a caja</h3><span class="manager-badge ${cash.status==='SEVERE'?'danger':'pending'}">${E(cashLabels[cash.status]||'Sin diagnóstico actualizado')}</span><dl><dt>CFO / beneficio del último FY</dt><dd>${n(cash.latest_conversion,2)}x</dd><dt>Referencia agregada de 3 FY</dt><dd>${n(cash.baseline_conversion,2)}x</dd><dt>Cambio de conversión</dt><dd>${pct(cash.conversion_change)}</dd><dt>Cambio del margen CFO</dt><dd>${pct(cash.cfo_margin_change)}</dd></dl><p>${E(cash.definition||'No hay cohorte suficiente para establecer deterioro.')}</p><p>Causa del circulante: <strong>no demostrada</strong>. No se atribuye una caída de caja a clientes, inventarios o fraude sin conciliación.</p></section>
  <section><h3>Ingresos: FY → Año 1</h3><dl><dt>Ingresos FY reportados</dt><dd>${n(forecast.reported_revenue)}</dd><dt>Base del modelo</dt><dd>${n(forecast.model_revenue0)}</dd><dt>Año 1 proyectado</dt><dd>${n(forecast.projected_year1_revenue)}</dd><dt>Crecimiento Año 1</dt><dd>${pct(forecast.year1_growth)}</dd><dt>Referencia histórica</dt><dd>${pct(forecast.historical_growth_reference)}</dd></dl><p>${forecast.status==='PASS'?'Conciliación numérica superada; el forecast sigue siendo una hipótesis.':'Requiere conciliación antes de seleccionar.'}</p><p>${E(forecast.definition||'Sin conciliación actualizada.')}</p><p>Consensos rechazados: ${n(forecast.rejected_estimates?.length||0,0)}.</p></section>
  <section><h3>Coste de capital y escenarios</h3><p>ERP maduro: ${pct(row.equity_premium_input?.mature_erp)}. Prima país: ${pct(row.equity_premium_input?.country_risk_premium)}. Fuente: ${E(row.equity_premium_input?.source||'Sin metadatos de ERP')}. Publicación: ${E(row.equity_premium_input?.publication_date||'Supuesto manual / sin fecha')}.</p><dl><dt>DCF P10 / P50 / P90</dt><dd>${n(p.p10)} / ${n(p.p50)} / ${n(p.p90)}</dd><dt>Valores DCF bajo spot</dt><dd>${pct(v.model_fragility)}</dd><dt>Convergencia</dt><dd>${v.numerical?.converged?'Sí':'No acreditada'}</dd><dt>Trayectorias rechazadas</dt><dd>${pct(v.rejected_fraction)}</dd></dl><p>Distribución condicionada a los supuestos; no probabilidad real de pérdida. El macro de referencia no demuestra impacto sobre la empresa.</p></section></div>
  ${(cash.history||[]).length?'<div class="manager-chart-grid"><div id="manager-cash-history" class="chart"></div><div id="manager-revenue-bridge" class="chart"></div></div>':''}
  <details class="manager-method"><summary>Ratios con fórmula, periodo y fuentes</summary><div class="manager-table-wrap"><table class="data-table"><thead><tr><th>Ratio</th><th>Valor</th><th>Fórmula / periodo</th><th>Fuente de operandos</th></tr></thead><tbody>${Object.values(facts.metrics||{}).map(m=>`<tr><td>${E(m.label)}</td><td>${m.value==null?'N/D':n(m.value,3)}<small>${E(m.status)}</small></td><td>${E(m.formula)}<small>${E(m.period||'')}</small></td><td>${[...new Set((m.inputs||[]).map(c=>c.source).filter(Boolean))].map(E).join('<br>')||E(m.source||'Sin fuente suficiente')}</td></tr>`).join('')}</tbody></table></div></details>
  <div class="manager-findings"><h3>Estado de tesis: ${E(row.research_validation?.status||'PROVISIONAL')}</h3><ul>${(row.research_validation?.pending||[]).map(v=>`<li>${E(v)}</li>`).join('')}</ul><h3>Filtros sin medir</h3><p>${(row.unmeasured_filters||[]).map(k=>E(SCREEN_FAILURE_LABELS[k]||k)).join(', ')||'Sin carencias identificadas en estos filtros'}</p><h3>Controles de selección</h3><ul>${(row.filter_failures||[]).map(k=>`<li>${E(SCREEN_FAILURE_LABELS[k]||k)}</li>`).join('')||'<li>Filtros superados; revisión de tesis pendiente.</li>'}</ul></div>${discoveryAccess(row)}</section>`;
}
function discoveryCoverageHTML(result){const counts=result.filter_diagnostics||{},coverage=result.coverage||[];return `<section class="manager-card"><h3>Cobertura y motivos de exclusión</h3>${result.progress_universe_truncated?'<p>Durante la investigacion se muestran las primeras 200 cotizaciones para no bloquear la interfaz. El universo completo se publica al terminar.</p>':''}<p>${n(coverage.filter(x=>x.complete).length,0)} de ${n(coverage.length,0)} segmentos completos. Datos pendientes del prefiltro: ${n(counts.pending_prefilter||0,0)}. Los límites no se relajan.</p><p>${E(result.primary_source_failure||result.universe_definition||'')}</p><ul>${Object.entries(counts.annual_exclusions||counts.prefilter_exclusions||{}).sort((a,b)=>b[1]-a[1]).slice(0,12).map(([key,value])=>`<li>${E(SCREEN_FAILURE_LABELS[key]||key)}: ${n(value,0)}</li>`).join('')}</ul><details><summary>Países y segmentos recorridos</summary>${coverage.map(c=>`<p>${E((c.countries||[]).join(', '))}: ${n(c.fetched_rows,0)} filas / ${n(c.total_reported,0)} declaradas · ${c.complete?'Completo':'Parcial / no disponible'} ${E(c.reason||'')}</p>`).join('')}</details></section>`;}
function discoveryPayload(form){
 const fd=new FormData(form),filters={min_passed_criteria:3};
 for(const [,fields] of DISCOVERY_GROUPS)for(const [key] of fields){const value=String(fd.get(key)||'').trim();filters[key]=value===''?null:parseDiscoveryNumber(value)/(DISCOVERY_PERCENT_FIELDS.includes(key)?100:1);}
 filters.countries=String(fd.get('countries')||'').toUpperCase().split(/[,;\s]+/).filter(Boolean);
 filters.sectors=String(fd.get('sectors')||'').split(',').map(v=>v.trim()).filter(Boolean);
 return {pages:Number(fd.get('pages')),research_budget:Number(fd.get('research_budget')),deep_count:Number(fd.get('deep_count')),simulations:Number(fd.get('simulations')),reuse_recent:fd.get('reuse_recent')!=='false',restart_universe:fd.get('restart_universe')!=='false',erp:String(fd.get('erp')||'').trim()===''?null:parseDiscoveryNumber(fd.get('erp'))/100,rf_by_currency:JSON.parse(String(fd.get('rf_by_currency')||'{}')),filters};
}
function plotDiscovery(){
 const row=PM.visibleResearchRows?.find(r=>r.ticker===PM.detailTicker);if(!row)return;
 const history=row.financial_facts?.cash_conversion?.history||[],fy=row.forecast_reconciliation||{};
 if(history.length)plot('manager-cash-history',[
  {type:'bar',name:'Beneficio neto FY',x:history.map(r=>r.period),y:history.map(r=>r.net_income)},
  {type:'bar',name:'CFO FY',x:history.map(r=>r.period),y:history.map(r=>r.cfo)},
  {type:'scatter',mode:'lines+markers',name:'CFO − Capex',x:history.map(r=>r.period),y:history.map(r=>r.fcf)}
 ],{title:{text:'Beneficio y caja · periodos comparables'},barmode:'group',yaxis:{title:row.financial_facts?.currency||'Moneda FY'},margin:{t:70,r:20,b:60,l:70},legend:{orientation:'h',y:1.05},hovermode:'x unified'});
 if(Number.isFinite(fy.reported_revenue)&&Number.isFinite(fy.projected_year1_revenue))plot('manager-revenue-bridge',[
  {type:'bar',x:['FY reportado','Año 1 proyectado'],y:[fy.reported_revenue,fy.projected_year1_revenue],name:'Ingresos',marker:{color:['#80a9ff','#dfbc75']}}
 ],{title:{text:'Ingresos: observación y proyección'},yaxis:{title:fy.base_currency||'Moneda FY'},margin:{t:70,r:20,b:60,l:70},showlegend:false});
}
document.addEventListener('click',event=>{
 const view=event.target.closest('[data-discovery-view]');if(view){PM.resultsTab=view.dataset.discoveryView;PM.detailTicker=null;renderManager();return;}
 const detail=event.target.closest('[data-discovery-detail]');if(detail){const row=PM.visibleResearchRows?.[Number(detail.dataset.discoveryDetail)];if(row){PM.detailTicker=row.ticker;$('#discovery-inspector').innerHTML=discoveryInspector(row);plotDiscovery();$('#discovery-inspector').scrollIntoView?.({behavior:'smooth',block:'start'});}return;}
 if(event.target.closest('[data-close-inspector]')){PM.detailTicker=null;$('#discovery-inspector').innerHTML='';}
});
document.addEventListener('input',event=>{if(event.target.id!=='discovery-universe-query')return;PM.universeQuery=event.target.value;renderUniverseRows($('#manager-universe-rows'),PM.scan?.result?.items||[]);});

function parseDiscoveryNumber(value){const raw=String(value).trim();if(!/^[+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+)$/.test(raw))throw new Error("Número no válido: "+raw+". Usa 1,35 o 1.35 sin separador de miles.");const number=Number(raw.replace(',','.'));if(!Number.isFinite(number))throw new Error("Número no finito");return number;}
