/** DOM unit integration, not a browser or screenshot test. LinkeDOM is dev-only. */
export async function checkResearch(root){
 const fs=await import('node:fs/promises'),vm=await import('node:vm');
 const {parseHTML,HTMLElement,HTMLSelectElement}=await import(new URL('../.cache/dev/linkedom.mjs',import.meta.url));
 const {document}=parseHTML(await fs.readFile(root+'/web/index.html','utf8'));
 if(!Object.getOwnPropertyDescriptor(HTMLElement.prototype,'elements'))Object.defineProperty(HTMLElement.prototype,'elements',{get(){if(this.localName!=='form')return undefined;return new Proxy({}, {get:(_,key)=>this.querySelector(`[name="${String(key)}"]`)});}});
 const select=Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype,'value');
 if(select&&!select.set)Object.defineProperty(HTMLSelectElement.prototype,'value',{get(){return select.get.call(this)??this.querySelector('option')?.value??'';},set(value){for(const o of this.querySelectorAll('option')){if(o.value===String(value))o.setAttribute('selected','');else o.removeAttribute('selected');}}});
 const fixture=JSON.parse(await fs.readFile(root+'/reports/verification/tsla_warrant_research.json','utf8'));
 fixture.envelope.research=fixture.research;fixture.envelope.id='a'.repeat(32);
 const asset=JSON.parse(await fs.readFile(root+'/.cache/research-test-underlying.json','utf8'));
 const discovery=(JSON.parse(await fs.readFile(root+'/reports/verification/discovery_v3_live.json','utf8')));
 const quality=JSON.parse(await fs.readFile(root+'/.cache/quality_ui_fixture.json','utf8'));
 const auditItems=(await fs.readFile(root+'/docs/AUDITORIA_100_PUNTOS.md','utf8')).split('\n').map(line=>line.split('|').map(x=>x.trim())).filter(c=>/^\d+$/.test(c[1]||'')).map(c=>({number:Number(c[1]),risk:c[2],status:c[3],evidence:c[4]}));
 const auditCounts=Object.fromEntries(['CORREGIDO','CUBIERTO','LIMITACION','NO_APLICA','REVISAR'].map(status=>[status,auditItems.filter(x=>x.status===status).length]));
 const calls=[],plots=[],createdURLs=[];
 class LocalURL extends URL{static createObjectURL(blob){createdURLs.push(blob);return 'blob:http://127.0.0.1:8517/qa';}static revokeObjectURL(){}}
 class FormData{constructor(form){this.entries=new Map();for(const el of form.querySelectorAll('[name]')){if(el.type==='checkbox'&&!el.hasAttribute('checked'))continue;this.entries.set(el.name,el.value);}}get(key){return this.entries.get(key)??null;}}
 const plotly={newPlot(el,traces,layout){plots.push({traces,layout});el.data=traces;return Promise.resolve();},purge(){},downloadImage(){}};
 const context={document,window:{Plotly:plotly,addEventListener(){}},Plotly:plotly,FormData,Intl,Date,URL:LocalURL,Math,JSON,Number,String,Array,Object,Promise,Map,Set,BigInt,
  location:{hash:'',origin:'http://127.0.0.1:8517'},setInterval(){},setTimeout(){return 0;},clearTimeout(){},requestAnimationFrame(fn){fn();},
  fetch:async(path,options={})=>{calls.push({path,body:options.body?JSON.parse(options.body):null});let body={items:[]};
   if(path.includes('/desk/export-test'))return context.downloadFailure?{ok:false,status:409,json:async()=>({detail:'Recalcular snapshot antiguo'})}:{ok:true,blob:async()=>({size:256}),headers:{get:()=> 'attachment; filename="analisis.xlsx"'}};
   if(path.startsWith('/desk/markets'))body={status:'OK',indices:[],stocks:[]};
   if(path==='/desk/audit-checklist/summary')body={total:100,items:auditItems,counts:auditCounts,definition:'Alcance documentado'};
   if(path.startsWith('/desk/derivatives/underlying'))body=asset;
   if(path==='/desk/warrants')body=fixture.envelope;
   if(path==='/desk/matrix')body=context.matrixFixture;
   if(path==='/desk/manager/discover'&&options.method==='POST')body={id:'d'.repeat(32),status:'running'};
   if(path==='/desk/manager/discover/'+'d'.repeat(32))body={...discovery,status:'complete',id:'d'.repeat(32)};
   if(path.startsWith('/desk/matrix-view/'))body={data:[{type:'scatter3d',x:[0],y:[0],z:[0]}],layout:{}};
   return {ok:true,status:200,json:async()=>body};}};
 vm.createContext(context);
 const scripts=[...document.querySelectorAll('script[src]')].map(s=>s.getAttribute('src').split('/').pop()).filter(name=>name!=='plotly.min.js');
 for(const name of scripts)vm.runInContext(await fs.readFile(root+'/web/'+name,'utf8'),context,{filename:name});
 const run=code=>vm.runInContext(code,context),assert=(condition,text)=>{if(!condition)throw Error(text);};
 for(const screen of ['markets','equities','warrants','matrix','instruments','capabilities','guide','manager']){
  context.screen=screen;run('view(screen)');
  assert(document.querySelector('#main').textContent.trim().length>30,'Empty screen: '+screen);
  assert(!document.querySelector('#main').textContent.includes('undefined'),'Undefined in screen: '+screen);
 }
 run("S.helpTopic='warrants';view('guide')");
 assert(document.querySelectorAll('.workflow-steps li').length===5,'Warrant journey missing steps');
 assert(document.querySelector('#main').textContent.includes('Paridad 10'),'Parity example missing');
 assert(document.querySelector('[href="/desk/audit-checklist"]'),'Audit download missing');
 for(let i=0;i<15;i++)await Promise.resolve();
 assert(document.querySelectorAll('#audit-table tbody tr').length===auditCounts.CORREGIDO,'Corrected audit risks not rendered');
 run("AUDIT.filter='LIMITACION';document.querySelector('#audit-table').innerHTML=auditTable()");
 assert(document.querySelectorAll('#audit-table tbody tr').length===auditCounts.LIMITACION,'Audit filter lost limitations');
 await run("loadDerivativeStock('TSLA')");
 assert(document.querySelector('.research-asset'),'Underlying identity missing');
 assert(document.querySelector('.contract-designer'),'Contract designer missing');
 let form=document.querySelector('#warrant-form');
 assert(form.elements.ticker.value==='TSLA','Wrong underlying ticker');
 assert(form.elements.underlying_currency.value===asset.currency,'Wrong currency');
 form.elements.expiry.value='2028-10-26';form.elements.strike.value='90';form.elements.exercise_style.value='american';
 await run("submitWarrant(document.querySelector('#warrant-form'))");
 const posted=calls.findLast(c=>c.path==='/desk/warrants');
 assert(posted?.body.include_research,'Advanced research not requested');
 assert(posted.body.auto_fx===true,'FX automation lost');
 assert(posted.body.contract.strike===90,'Strike changed unexpectedly');
 assert(document.querySelector('#warrant-research-surface'),'Price surface missing');
 assert(document.querySelector('#warrant-research-time'),'Term surface missing');
 assert(document.querySelector('#warrant-research-map'),'Relative pricing heatmap missing');
 assert(document.querySelector('#main').textContent.includes('Medida neutral al riesgo'),'Q probability qualification missing');
 const p=plots.findLast(p=>p.traces.some(t=>t.type==='surface'));
 assert(p,'No surface chart was requested');
 context.matrixFixture={id:'b'.repeat(32),tickers:['A','B','C','D'],weights:[.25,.25,.25,.25],covariance:[[.1,0,0,0],[0,.1,0,0],[0,0,.1,0],[0,0,0,.1]],correlation:[[1,0,0,0],[0,1,0,0],[0,0,1,0],[0,0,0,1]],eigenvalues:[.1,.1,.1,.1],portfolio:null,frontier:[]};
 run("S.matrix=matrixFixture;view('matrix')");
 assert(document.querySelector('#comparison-group').children.length===4,'Four assets must expose all four triples');
 run("DR.dimension=2;renderMatrix()");
 assert(document.querySelector('#comparison-group').children.length===6,'Four assets must expose all six pairs');
 assert(document.querySelector('[href$="comparisons2d"]'),'Pair bundle missing');
 assert(document.querySelector('[href$="comparisons3d"]'),'Triple bundle missing');
 assert(document.querySelector('[name="max_weight"]'),'Portfolio cap input missing');
 run(`var matrixForm=document.querySelector('#matrix-form');matrixForm.elements.tickers.value='A, B, C, D';matrixForm.elements.weights.value='0.25,0.25,0.25,0.25';matrixForm.elements.days.value='1260';matrixForm.elements.max_weight.value='30';matrixForm.elements.rf.value='4';`);
 await run('submitMatrix(matrixForm)');
 const matrixPost=calls.findLast(c=>c.path==='/desk/matrix');
 assert(matrixPost.body.max_weight===.3&&matrixPost.body.rf===.04,'Matrix policy or rate units lost in POST');
 assert(document.querySelector('[name="rf"]').value==='4','Matrix Rf reset after calculation');
 run(`var downloadAnchor=document.createElement('a');downloadAnchor.href='/desk/export-test/excel';downloadAnchor.setAttribute('download','');downloadAnchor.textContent='Excel';document.body.append(downloadAnchor);`);
 await run('downloadArtifact(downloadAnchor)');
 assert(createdURLs.length===1,'Artifact blob not prepared');
 assert(run('downloadAnchor.textContent')==='Excel','Download label not restored');
 context.downloadFailure=true;await run('downloadArtifact(downloadAnchor)');
 assert(document.querySelector('#toast').textContent.includes('Recalcular snapshot antiguo'),'Export failure reason lost');
 assert(createdURLs.length===1&&run('ACTIVE_DOWNLOADS.size')===0,'Failed download leaked busy state');
 assert(run("localDownloadUrl('https://foreign.example/file')")===null,'Foreign download intercepted');
 assert(run("localDownloadUrl('blob:http://127.0.0.1:8517/qa')")===null,'Blob recursively intercepted');
 assert(run("localDownloadUrl('/desk/export-test/excel?a=1&b=2',false)")==='http://127.0.0.1:8517/desk/export-test/excel?a=1&b=2','Download query was HTML-encoded in the request');
 context.discoveryFixture=discovery;context.qualityFixture=quality;
 run("PM.scan=discoveryFixture;PM.quality=qualityFixture;PM.qualityId='x';view('manager')");
 assert(document.querySelectorAll('[data-manager-tab]').length===4,'Manager must separate discovery, evidence, portfolio and monitoring');
 assert(!document.querySelector('#watch-form'),'Monitoring must not clutter the discovery workspace');
 assert(document.querySelector('#discovery-form [name="rf_by_currency"]'),'Missing per-currency assumptions');
 assert(document.querySelector('#discovery-form [name="research_budget"]'),'Research budget must be distinct from finalists');
 assert(document.querySelector('#discovery-form [name="min_roiic_5y"]'),'Canonical ROIIC filter missing');
 assert(document.querySelector('#company-discovery [href$="/excel"]'),'Discovery rows must expose individual Excel');
 assert(document.querySelector('#discovery-form [name="min_quick_ratio"]'),'Strict balance liquidity filter missing');
 assert(document.querySelector('#discovery-form [name="min_average_daily_volume_20d"]'),'Trading volume filter missing');
 assert(run('discoverySelectable(discoveryFixture.result.deep_analyses[0])')===false,'An old shortlist bypasses the 29-PASS gate');
 run("var screeningForm=document.querySelector('#discovery-form');screeningForm.elements.min_roiic_3y.value='12';screeningForm.elements.max_net_debt_to_ebitda.value='1.5';screeningForm.elements.min_roe.value='';screeningForm.elements.countries.value='es, us';");
 const settings=run('discoveryPayload(screeningForm)');
 assert(settings.filters.min_roiic_3y===.12&&settings.filters.max_net_debt_to_ebitda===1.5&&settings.filters.min_roe===null,'Percent, ratio or optional filter units changed');
 assert(settings.filters.countries.join(',')==='ES,US','Country inputs must normalize ISO codes');
 assert(settings.restart_universe===true,'Broad search must restart from the beginning by default');
 context.screeningSettings=settings;run('PM.discoverySettings=screeningSettings;renderManager();');
 assert(document.querySelector('#discovery-form [name="min_roiic_3y"]').value==='12','Filter values reset after render');
 assert(settings.filters.min_passed_criteria===3,'The evidence minimum must not be weakened');
 run("PM.tab='evidence';renderManager();");
 assert(document.querySelectorAll('#quality-review tbody tr').length===62,'The evidence view omits criteria');
 assert(document.querySelector('#quality-evidence-form [name="counterevidence"]'),'Subjective evidence has no falsifier');
 const editor=document.querySelector('#quality-evidence-form [name="claim"]');editor.value='Unsaved analyst text';
 Object.defineProperty(document,'activeElement',{value:editor,configurable:true});
 await run("PM.scanId='d'.repeat(32);pollDiscovery()");
 assert(document.querySelector('#quality-evidence-form [name="claim"]').value==='Unsaved analyst text','Polling erased subjective work');
 Object.defineProperty(document,'activeElement',{value:document.body,configurable:true});
 let savedViews=0;
 for(const file of (await fs.readdir(root+'/.cache/terminal')).filter(name=>name.endsWith('.json'))){
  const saved=JSON.parse(await fs.readFile(root+'/.cache/terminal/'+file,'utf8'));context.savedResult=saved.result;
  if(saved.kind==='equity')for(const tab of ['overview','financials','valuation','risk','scenarios','sources']){
   context.currentTab=tab;run('S.analysis=savedResult;S.analysisId=savedResult.id;S.tab=currentTab;view("equities");');
   assert(!document.querySelector('#main').textContent.includes('undefined'),file+': undefined in '+tab);savedViews++;
  }
 }
 context.capitalFixture={layers:{'3':{metrics:{kd:.05,sensitivity_scenarios:[{driver:'risk_free_rate',shock:.01,wacc:.1,delta_wacc:.008}],cost_of_debt_input:{mode:'SYNTHETIC_COVERAGE_PROXY'},capital_benchmarks:{sector:{status:'CONTRAST',industry:'Semiconductor',firms:100,beta_unlevered:1.2,wacc:.1,source:'https://pages.stern.nyu.edu/adamodar/New_Home_Page/datafile/BetasGlobal.html',publication_date:'2026-01-01',date_precision:'month'}}}},'4':{metrics:{fragility_sampling_ci95:[.2,.3],calibration_diagnostics:{numerical_convergence:true,driver_calibration:{status:'INSUFFICIENT_HISTORY'}}}}}};
 run('document.querySelector("#main").innerHTML=capitalEvidenceHTML(capitalFixture)+stochasticEvidenceHTML(capitalFixture)');
 assert(document.querySelector('#main').textContent.includes('Semiconductor'),'Sector contrast absent');
 assert(document.querySelector('#main').textContent.includes('No establecida'),'Predictive validation qualification absent');
 assert(!document.querySelector('#main').textContent.includes('undefined'),'Undefined in capital audit');
 return {checks:'PASS',scripts,views:8,saved_equity_views:savedViews,guided_warrant_steps:5,audit_rows:auditItems.length,quality_criteria:62,discovery_and_unsaved_evidence:true,matrix_policy_and_rate_units:true,download_success_and_recovery:true,capital_and_calibration_evidence:true,underlying:asset.ticker,models:fixture.research.model_comparison.length,plot_calls:plots.length,all_pairs:6,all_triples:4,browser_verified:false};
}
