/**
 * Node-only integration checks for the buildless workbench.
 * Exercises real saved response schemas in a minimal DOM, not a browser.
 * Run: import this module and call runTerminalViewChecks(workspaceRoot).
 * This does not establish visual correctness or simulate user input in a browser.
 */
export async function runTerminalViewChecks(root, {marketSnapshot = null, instrumentFixtures = null} = {}) {
  const fs = await import("node:fs/promises");
  const vm = await import("node:vm");
  const path = await import("node:path");
  const source = await fs.readFile(path.join(root, "web", "app.js"), "utf8");
  new vm.Script(source, {filename: "web/app.js"});
  const labSource = await fs.readFile(path.join(root, "web", "instruments.js"), "utf8");
  new vm.Script(labSource, {filename: "web/instruments.js"});
  const index = await fs.readFile(path.join(root, "web", "index.html"), "utf8");
  const scripts=[...index.matchAll(/<script\s+src="([^"]+)"[^>]*><\/script>/g)].map(match=>match[1]);
  const elements = new Map();
  const chartCalls = [];
  const purged = [];
  const requests = [];
  const frames = [];
  const events = new Map();
  const marketData = marketSnapshot || {status: "OK", indices: [{name: "Market", p: 100, chg: 1}], stocks: [{region: "ES", name: "Sample", ticker: "SAMPLE", price: 100, currency: "EUR", change_pct: 2, weekly_return: .0309, date: "2025-01-01"}]};
  if(!instrumentFixtures){try{instrumentFixtures=JSON.parse(await fs.readFile(path.join(root,".cache","terminal-ui-instruments.json"),"utf8"));}catch{}}
  const element = () => ({
    innerHTML: "", textContent: "", value: "", className: "", dataset: {},
    classList: {add() {}, remove() {}, toggle() {}},
    attributes: {},
    setAttribute(name,value) {this.attributes[name]=value;}, addEventListener() {}, focus() {}, blur() {},
    querySelector() { return null; },querySelectorAll() {return [];}
  });
  const get = selector => {
    if (!elements.has(selector)) elements.set(selector, element());
    return elements.get(selector);
  };
  const plotly = {
    newPlot(el, traces, layout) {
      chartCalls.push({traces, layout});
      return Promise.resolve();
    },
    downloadImage() {},purge(el) {purged.push(el);}
  };
  class ViewFormData {
    constructor(form){this.values=new Map(Object.entries(form?.values||{}));}
    get(name){return this.values.has(name)?this.values.get(name):null;}
    entries(){return this.values.entries();}
  }
  const context = {
    Intl, Date, URL, Math, JSON, Number, String, Array, Object, Promise, Map, Set,
    FormData: ViewFormData,
    location: {hash: "", origin: "http://127.0.0.1:8517"},
    document: {
      activeElement: {tagName: "BODY"}, querySelector: get,
      querySelectorAll: () => [], getElementById: get,
      addEventListener(name,handler) {if(!events.has(name))events.set(name,[]);events.get(name).push(handler);}, contains() { return false; }
    },
    setTimeout: () => 0, clearTimeout() {}, setInterval: () => 0,
    requestAnimationFrame: handler => {frames.push(handler);return frames.length;},
    fetch: async (url,options={}) => {
      requests.push({url,options});
      let body={items:[]};
      if(url==="/desk/markets")body=marketData;
      if(url==="/desk/capabilities")body={features:["Instrumentos del núcleo compartido"],limits:[]};
      if(url==="/desk/instruments"){
        const input=JSON.parse(options.body);
        if(!instrumentFixtures?.[input.kind])throw Error("Missing instrument fixture for "+input.kind);
        body=instrumentFixtures[input.kind];
      }
      return {ok:true,status:200,json:async()=>body};
    },
    window: {Plotly: plotly,addEventListener() {}}, Plotly: plotly
  };
  vm.createContext(context);
  // Base-controller regressions. qa_research.mjs executes ALL HTML scripts with
  // LinkeDOM; this minimal fake deliberately excludes the research extension.
  for(const script of scripts){
    if(script.endsWith("/plotly.min.js"))continue;
    if(script.endsWith("/instruments.js"))vm.runInContext(labSource,context);
    else if(script.endsWith("/usability.js"))vm.runInContext(await fs.readFile(path.join(root,"web","usability.js"),"utf8"),context);
    else if(script.endsWith("/app.js"))vm.runInContext(source,context);
    else if(script.endsWith("/research.js"))new vm.Script(await fs.readFile(path.join(root,"web","research.js"),"utf8"));
    else if(script.endsWith("/manager.js"))new vm.Script(await fs.readFile(path.join(root,"web","manager.js"),"utf8"));
    else throw Error("Unrecognized application script: "+script);
  }
  const flush=async()=>{for(let i=0;i<12;i++){await Promise.resolve();while(frames.length)frames.shift()();}};
  await flush();
  const evaluate = code => vm.runInContext(code, context);
  const assert = (condition, message) => {if (!condition) throw new Error(message);};
  const html = () => get("#main").innerHTML;
  const records = [{check: "Base controller assets execute; research extension covered by qa_research.mjs", status: "PASS"}];
  assert(requests.some(r=>r.url==="/desk/markets")&&requests.some(r=>r.url==="/desk/history")&&requests.some(r=>r.url==="/desk/capabilities"),"Full startup did not initialize its three data sources");
  records.push({check:"Full startup data initialization",status:"PASS"});
  for(const screen of ["markets","equities","warrants","matrix","instruments","capabilities"]){
    context.screen=screen;evaluate("view(screen)");await flush();
    assert(html().length>100,screen+": empty view");
    assert(!html().includes("undefined"),screen+": undefined leaked into view");
  }
  records.push({check:"All six navigation screens execute",status:"PASS"});
  const cache = path.join(root, ".cache", "terminal");
  let files = [];
  try { files = await fs.readdir(cache); } catch {}
  for (const file of files.filter(name => name.endsWith(".json"))) {
    const payload = JSON.parse(await fs.readFile(path.join(cache, file), "utf8"));
    context.savedResult = payload.result;
    if (payload.kind === "equity") {
      evaluate('S.analysis=savedResult;S.analysisId=savedResult.id;');
      for (const tab of ["overview", "financials", "valuation", "risk", "scenarios", "sources"]) {
        context.currentTab = tab;
        evaluate("S.tab=currentTab;renderEquity();");
        assert(html().includes('class="tabs"'), `${file}: ${tab} lost tab navigation`);
      }
      evaluate("drawOverview(savedResult);drawFinancials(savedResult);drawValuation(savedResult);drawRisk(savedResult);drawScenarios(savedResult);");
      records.push({check: "Six equity tabs and chart schemas", ticker: payload.result.ticker, status: "PASS"});
    } else if (payload.kind === "matrix") {
      evaluate("S.matrix=savedResult;renderMatrix();drawMatrix(savedResult);");
      assert(html().includes("Covarianza") || html().includes("COVARIANZA"), "Matrix table missing");
      records.push({check: "Saved matrix and chart schemas", status: "PASS"});
    } else if (payload.kind === "warrant") {
      evaluate("S.warrant=savedResult;S.warrantId=savedResult.id;renderWarrants();drawWarrant(savedResult);");
      assert(html().includes("Greeks"), "Warrant Greeks missing");
      records.push({check: "Saved warrant envelope and chart schemas", status: "PASS"});
    }
  }
  context.partialResult = {id: "0".repeat(32), status: "PARTIAL", ticker: "MISSING", price: 10, currency: "EUR", reason: "Missing reporting inputs", data: {}, layers: {}, checkpoints: [], nodes: [], final: {status: "INCOMPLETE_DATA"}};
  evaluate('S.analysis=partialResult;S.analysisId=partialResult.id;for(var t of ["overview","financials","valuation","risk","scenarios","sources"]){S.tab=t;renderEquity();}');
  assert(!html().includes("undefined"), "Partial data leaked undefined into the view");
  records.push({check: "Partial analysis remains usable across all six tabs", status: "PASS"});

  context.marketData = marketSnapshot || {status: "OK", indices: [{name: "Market", p: 100, chg: 1}], stocks: [{region: "ES", name: "Sample", ticker: "SAMPLE", price: 100, currency: "EUR", change_pct: 2, weekly_return: .0309, date: "2025-01-01"}]};
  evaluate('S.markets=marketData;S.marketRegion="all";renderMarkets();');
  if (!marketSnapshot) assert(html().includes("3,09%"), "Weekly fractional return was formatted as percentage points");
  records.push({check: "Market snapshot field and return units", status: "PASS"});

  evaluate('S.analysis={ticker:"X",name:"<img src=x onerror=alert(1)>",price:10,currency:"EUR",data:{},final:{},layers:{}};S.tab="overview";renderEquity();');
  assert(html().includes("&lt;img"), "External name not escaped");
  assert(!html().includes("<img src=x"), "External markup injected into the view");
  assert(evaluate('url("javascript:alert(1)")') === "#", "Unsafe source URL accepted");
  records.push({check: "External text escaping and URL protocol guard", status: "PASS"});

  context.perShareResult = {currency: "USD", data: {statements: [{period: "2025-01-01", values: {}}], financial_hub_bundle: {statements_raw: {IS: {periods: [{periodEnd: "2025-01-01", valueCurrency: "USD"}], rows: [{code: "statement_eps_basic", labelEn: "EPS basic", unit: "money", values: [7.8]}]}}}}};
  const perShareHTML = evaluate('S.financialStatement="IS";S.financialScale=1000000;financialsHTML(perShareResult);');
  assert(perShareHTML.includes(">7,8</td>"), "EPS was incorrectly scaled by millions");
  records.push({check: "Per-share financial values retain units", status: "PASS"});

  context.noFx = {id: "1".repeat(32), tickers: ["A", "B"], weights: [.5, .5], status: "LOCAL_CURRENCY_ONLY", reason: "FX series required", observations: 252, correlation: [[1, .2], [.2, 1]], covariance: [[.04, .01], [.01, .09]], eigenvalues: [.038, .092], portfolio: null, frontier: []};
  evaluate("S.matrix=noFx;renderMatrix();drawMatrix(noFx);");
  assert(html().includes("FX series required"), "Missing FX restriction hidden");
  assert(!html().includes("geogebra3d"), "3D geometry offered for only two assets");
  records.push({check: "Mixed currency restriction and geometry dimension guard", status: "PASS"});
  evaluate("S.warrant=null;renderWarrants();S.capabilities=null;renderCapabilities();");
  assert(html().includes("Bloomberg"), "Coverage limits omitted");
  const unavailable = evaluate('analystReviewHTML({status:"UNAVAILABLE",reason:"Local model not installed",sections:[]});');
  assert(unavailable.includes("Local model not installed"), "Unavailable local review replaced or hidden");
  records.push({check: "Warrant form, method documentation and review absence", status: "PASS"});

  context.coverageResult={status:"PARTIAL",coverage:{status:"INCOMPLETE",calculated_layers:2,total_layers:9,summary:"Reporting inputs missing",quote_status:"OBSERVED",missing_sources:["SEC"],layers:[{layer:2,name:"Fundamental",status:"SKIPPED",reason:"Revenue missing"}]}};
  const coverage=evaluate("coverageHTML(coverageResult)");
  assert(coverage.includes("2 / 9")&&coverage.includes("Revenue missing")&&coverage.includes("SEC"),"Coverage counts/reasons missing");
  const restricted=evaluate('downloadLinks({status:"BLOCKED",downloads:{json:"/desk/analyses/test/json",excel:"/desk/analyses/test/excel",pdf:"/desk/analyses/test/pdf",geogebra3d:"/desk/analyses/test/geogebra3d"}})');
  assert(restricted.includes("Excel de datos")&&!restricted.includes("pdf")&&!restricted.includes("geogebra3d"),"Blocked result offered unrestricted valuation exports");
  assert(!evaluate('downloadLinks({downloads:{excel:"https://evil.example/file"}})').includes("evil.example"),"Foreign download destination accepted");
  assert(!evaluate('downloadLinks({downloads:{json:"/desk/analyses/test/json"}})').includes("excel"),"Missing export capability fabricated");
  records.push({check:"Coverage and server-defined export capabilities",status:"PASS"});

  const graph={id:"old-plot"};get("#main").querySelectorAll=()=>[graph];
  evaluate("cleanMainPlots()");get("#main").querySelectorAll=()=>[];
  assert(purged.includes(graph),"Plotly resources not purged before removing views");
  const before=chartCalls.length;evaluate('S.job={id:"QA",ticker:"QA",progress:.5,message:"Calculating"};updateJobProgress();S.job=null;');
  assert(chartCalls.length===before&&get("job-progress").outerHTML.includes("50"),"Polling rebuilt charts or failed to update progress");
  records.push({check:"Plot resource cleanup and progress-only polling",status:"PASS"});

  if(instrumentFixtures){
    for(const kind of ["option","bond","fund"]){
      const fixture=instrumentFixtures[kind];
      assert(fixture?.kind===kind,"Missing actual core-result instrument fixture: "+kind);
      const input=fixture.inputs;
      const values={currency:input.currency};
      if(kind==="option")Object.assign(values,{spot:String(input.spot),strike:String(input.strike),time_years:String(input.time_years),volatility:String(input.volatility*100),zero_rate:String(input.zero_rate*100),dividend_yield:String(input.dividend_yield*100),option_type:input.option_type,market_price:input.market_price===null?"":String(input.market_price)});
      else if(kind==="bond")Object.assign(values,{face:String(input.face),coupon_rate:String(input.coupon_rate*100),maturity_years:String(input.maturity_years),frequency:String(input.frequency),settlement_fraction:String(input.settlement_fraction),zero_rate:String(input.zero_rate*100),market_dirty_price:input.market_dirty_price===null?"":String(input.market_dirty_price)});
      else Object.assign(values,{assets:input.assets.join("\n"),liabilities:input.liabilities.join("\n")||"0",units:String(input.units)});
      context.form={id:"instrument-form",values};context.kind=kind;
      evaluate('LAB.kind=kind;S.view="instruments";renderInstruments();');
      await evaluate("submitInstrument(form)");await flush();
      const submitted=JSON.parse(requests.filter(r=>r.url==="/desk/instruments").at(-1).options.body);
      assert(submitted.kind===kind&&submitted.currency===input.currency,kind+": wrong request discriminator/currency");
      if(kind==="option")assert(submitted.volatility===input.volatility&&submitted.zero_rate===input.zero_rate&&submitted.dividend_yield===input.dividend_yield,"Option percentages were not converted exactly once");
      if(kind==="bond")assert(submitted.coupon_rate===input.coupon_rate&&submitted.settlement_fraction===input.settlement_fraction&&submitted.frequency===input.frequency,"Bond conventions changed in form serialization");
      if(kind==="fund")assert(JSON.stringify(submitted.assets)===JSON.stringify(input.assets)&&submitted.units===String(input.units),"Decimal NAV inputs lost precision in JavaScript");
      assert(html().includes("INPUTS MANUALES")&&html().includes("VERIFICACIÓN DEL CÁLCULO"),kind+": source scope or checks missing");
      assert(html().includes("Excel con fórmulas")&&html().includes("JSON de cálculo"),kind+": matching snapshot exports missing");
      assert(!html().includes("undefined"),kind+": undefined leaked into result");
      records.push({check:"Instrument form, request, result, graphs and exports",kind,status:"PASS"});
    }
    assert(evaluate('labAmounts("999999999999999999.99;0,01")[0]')==="999999999999999999.99","NAV text was rounded before the server");
    assert(evaluate('decimalNumber("999999999999999999.99",2)')==="999.999.999.999.999.999,99","NAV amount lost cents in visual formatting");
    records.push({check:"NAV decimal text preserves cents above Number precision",status:"PASS"});
  }else records.push({check:"Instrument forms with actual core fixtures",status:"SKIPPED",reason:"Pass instrumentFixtures or create .cache/terminal-ui-instruments.json"});
  return {checks: records, charts_exercised: chartCalls.length, startup_requests:requests.slice(0,3).map(r=>r.url), browser_verified: false};
}
