import { useState } from "react";
import { num, pc, valuationGap, type Snapshot } from "./api";
import { Panel } from "./components";
import "./valuation-review.css";

export type Thesis = {
  historical_price?:number; consensus?:OutlookYear[];
  objective:number; subjective:number; combined:number; combined_upside:number; objective_weight:number;
  weights:Record<string,number>; rate:number; anchor_rate:number|null; anchor_limitation:string|null;
  anchor_price:number|null; stress_price:number|null; relief_price:number|null; terminal_share:number|null;
  drivers:{title:string;score:number;reason:string}[]; risks:string[]; readout:string[];
};
type Estimate = {value:number;count:number;date:string};
type OutlookYear = {fiscal_year:number;revenue?:Estimate;ebit?:Estimate;net_income?:Estimate};
export type Macro = {
  currency:string; cut:string; missing:string[]; status:string;
  curve:{code:string;date:string;ten_year:number;two_year:number|null;move_bp:number|null;slope_bp:number|null;prior_date:string|null}|null;
  indicators:{label:string;value:number;date:string;vintage:string;basis:string;provisional:boolean;move_bp:number|null;prior_date:string|null}[];
};
const bp=(value:number|null)=>value==null?"—":(value>0?"+":"")+num(value)+" pb";

export function MacroPanel({macro,readout=[]}:{macro:Macro;readout?:string[]}) {
  const c=macro.curve;
  return <Panel title={"Entorno macro · "+macro.currency} meta={<span className="quiet">Financial Hub MCP · {macro.cut}</span>}>
    <div className="panel-body">
      {c&&<><dl className="metrics">
        <div><dt>2 años</dt><dd>{pc(c.two_year)}</dd></div><div><dt>10 años</dt><dd>{pc(c.ten_year)}</dd></div>
        <div><dt>Pendiente 10 – 2</dt><dd>{bp(c.slope_bp)}</dd></div><div><dt>Variación a 10 años · 30 d</dt><dd>{bp(c.move_bp)}</dd></div>
      </dl><small className="quiet">{c.code} · {c.date}{c.prior_date&&" · referencia anterior "+c.prior_date}</small></>}
      {macro.missing.length>0&&<p>Sin cobertura vigente para {macro.missing.join(" · ")}</p>}
      {macro.indicators.length>0&&<><div className="table-scroll"><table><thead><tr><th>Indicador</th><th>Último</th><th>Variación</th><th>Periodo</th><th>Disponible desde</th></tr></thead>
        <tbody>{macro.indicators.map(i=><tr key={i.label}><td>{i.label}{i.provisional?" · provisional":""}</td><td>{pc(i.value)}</td><td>{bp(i.move_bp)}<small className="cell-sub">{i.prior_date&&"desde "+i.prior_date}</small></td>
          <td>{i.date}</td><td>{i.vintage}{i.basis==="assumed_lag"?" · estimada":""}</td></tr>)}</tbody></table></div>
        <small className="quiet">Las fechas estimadas aplican un desfase de publicación. Las cifras pueden revisarse.</small></>}
      {readout.map(line=><p key={line}>{line}</p>)}
    </div>
  </Panel>;
}

export function ValuationReview({data}:{data:Snapshot}) {
  const [mix,setMix]=useState(70);
  const t=data.thesis, q=Number(data.quote?.price);
  if(!t||!q)return null;
  const price=(v:number|null)=>v==null?"—":num(v)+" "+data.reporting_currency;
  const scenarios=data.valuation.scenarios;
  const bounds=scenarios ? Object.values(scenarios).map(s=>s.price) : [];
  const low=Math.min(...bounds), high=Math.max(...bounds);
  const a=data.valuation.assumptions, base=scenarios?.BASE;
  const cases=a.terminal_margin_cases as Record<"lower"|"higher"|"latest",{margin:number;price:number}>|undefined;
  const capital=a.capital_budget as {basis:string;ratio:number|null}|undefined;
  const lastSales=data.valuation.projections?.at(-1)?.revenue;
  const rate=Number(a.discount_rate), g=Number(a.terminal_growth);
  const years=Number(a.years), shares=Number(a.shares);
  // Convert the difference per share into the extra terminal cash margin at unchanged explicit flows.
  const scale=(1+rate)**years*(rate-g)/(Number(lastSales)*(1+g));
  const terminalMargin=Number(base?.terminal_pv)*scale;
  const requiredMargin=terminalMargin+(q-t.objective)*shares*scale;
  const custom=mix/100*t.objective+(1-mix/100)*t.subjective;
  const rows:[string,number|null,number|null][]=[["−100 pb",t.rate-.01,t.relief_price],["Base",t.rate,t.objective],
    ["+100 pb",t.rate+.01,t.stress_price],["Curva local",t.anchor_rate,t.anchor_price]];
  return <>
    <Panel title="Valoración por acción" meta={<strong>Mercado · {price(q)}</strong>}>
      <div className="panel-body">
        <div className="lens-grid">{([["Objetiva",t.objective,"Base · "+data.valuation.method],["Subjetiva",t.subjective,"Escenarios ponderados"],
            ["Conjunta",t.combined,"70 % objetiva · 30 % subjetiva"]] as const).map(([label,value,note])=>
          <div key={label}><span>{label}</span><strong>{price(value)}</strong><span>{valuationGap(value/q-1)}{value>0 && " frente al mercado"}</span><small>{note}</small></div>)}</div>
        {data.valuation.method==="FCFF" && base?.ev!=null && base.terminal_pv!=null &&
          typeof a.net_debt==="number" && typeof a.non_common_claims==="number" && shares>0 &&
          <details open={t.objective<=0}>
            <summary>Cómo se calcula el valor por acción</summary>
            <p>Importes en millones de {data.reporting_currency}. Las acciones también se expresan en millones.</p>
            <dl className="list-metrics">
              <div><dt>Flujos descontados de los primeros {years} años</dt><dd>{num((base.ev-base.terminal_pv)/1e6)}</dd></div>
              <div><dt>Valor terminal descontado</dt><dd>{num(base.terminal_pv/1e6)}</dd></div>
              <div><dt>Valor de empresa</dt><dd>{num(base.ev/1e6)}</dd></div>
              <div><dt>Menos deuda neta</dt><dd>{num(a.net_debt/1e6)}</dd></div>
              <div><dt>Menos intereses minoritarios y preferentes</dt><dd>{num(a.non_common_claims/1e6)}</dd></div>
              <div><dt>Patrimonio ordinario estimado</dt><dd>{num((base.ev-a.net_debt-a.non_common_claims)/1e6)}</dd></div>
              <div><dt>Dividido entre acciones en circulación</dt><dd>{num(shares/1e6)}</dd></div>
              <div><dt>Resultado por acción</dt><dd>{price(t.objective)}</dd></div>
            </dl>
            {typeof a.terminal_margin==="number" && <p>Margen operativo terminal {pc(a.terminal_margin)} · Crecimiento perpetuo {pc(g)} · Descuento {pc(rate)}</p>}
            {capital && <p>{capital.basis==="TRADE_PROXY"?"Circulante comercial aproximado":capital.basis==="NONCASH"?"Circulante operativo":"Circulante sin historial suficiente"} · {pc(capital.ratio)} sobre ventas. {String(a.reinvestment_basis)}</p>}
            {cases && <><h3>Sensibilidad al margen terminal</h3>
              <p>Se conservan los años de consenso, el descuento y el crecimiento.</p>
              <table><thead><tr><th>Supuesto</th><th>Margen</th><th>Resultado por acción</th></tr></thead>
                <tbody>{([["Un punto menos",cases.lower],["Un punto más",cases.higher],["Último ejercicio",cases.latest]] as const).map(([label,row])=>
                  <tr key={label}><td>{label}</td><td>{pc(row.margin)}</td><td>{price(row.price)}</td></tr>)}</tbody></table></>}
            {base.terminal_pv<0 && <p>El modelo prolonga flujos negativos a perpetuidad. Revisa la hipótesis de margen antes de interpretar el resultado.</p>}
          </details>}
        {bounds.length>0&&<p>Los escenarios valoran la acción entre <strong>{price(low)} y {price(high)}</strong>.
          {" "}{q>=low && q<=high ? "La cotización está dentro de ese intervalo. La conclusión depende del escenario." :
            q>high ? "Incluso el valor más alto queda por debajo de la cotización." : "Incluso el valor más bajo supera la cotización."}</p>}
        {t.consensus && <section><h3>Qué cambia con el consenso de analistas</h3>
          {t.consensus.length ? <><p>Con las cuentas históricas, el modelo estima <strong>{price(t.historical_price ?? null)}</strong> por acción.
            Al incorporar el consenso de analistas de {t.consensus[0].fiscal_year} a {t.consensus[t.consensus.length-1].fiscal_year}, el caso base vale <strong>{price(t.objective)}</strong>.</p>
            <div className="table-scroll"><table><thead><tr><th>Ejercicio</th><th>Magnitud</th><th>Consenso (M {data.reporting_currency})</th><th>Analistas</th><th>Fecha</th></tr></thead>
            <tbody>{t.consensus.flatMap(y=>([["Ventas",y.revenue],["Resultado operativo",y.ebit],["Beneficio neto",y.net_income]] as const).map(([label,p])=>p &&
              <tr key={y.fiscal_year+label}><td>{y.fiscal_year}</td><td>{label}</td><td>{num(p.value/1e6)}</td><td>{p.count}</td><td>{p.date}</td></tr>))}</tbody></table></div></> :
            <p>Sin consenso anual utilizable. El caso base se apoya en las cuentas históricas.</p>}
          <small>Los flujos se descuentan en periodos anuales desde el cierre fiscal de partida.</small></section>}
        <p>La diferencia frente a la cotización mide cuánto vale la acción bajo estos supuestos. El comité estima el retorno de precio a 63 sesiones por separado.</p>
        {data.valuation.method==="FCFF" && lastSales && Number.isFinite(requiredMargin) &&
          <p>El modelo convierte el <strong>{pc(terminalMargin)}</strong> de las ventas terminales en flujo libre para la empresa.
            Para justificar la cotización necesitaría convertir el <strong>{pc(requiredMargin)}</strong>, manteniendo las ventas, los flujos de los primeros {years} años, el descuento y el crecimiento perpetuo.</p>}
        <div className="thesis-grid"><section><h3>Qué inclina los escenarios</h3>
          {t.drivers.map(d=><p key={d.title}><strong>{d.title} · {d.score>0?"favorable":d.score<0?"adverso":"neutro"}</strong><br/>{d.reason}</p>)}
          <small className="quiet">Cada señal desplaza 5 puntos entre los extremos desde un reparto 25 / 50 / 25. Los pesos expresan juicio de modelo.</small>
          {["BAJISTA","BASE","ALCISTA"].map(k=><div key={k} className="lens-bar"><span>{k.toLowerCase()}</span>
            <div><i style={{width:100*t.weights[k]+"%"}}/></div><b>{pc(t.weights[k])}</b></div>)}
        </section><section><h3>Sensibilidad a los tipos</h3>
          <table><thead><tr><th>Caso</th><th>Tasa</th><th>Valor</th></tr></thead><tbody>
            {rows.map(([name,rate,value])=><tr key={name}><td>{name}</td><td>{pc(rate)}</td><td>{price(value)}</td></tr>)}</tbody></table>
          <p className="quiet">{t.anchor_limitation||"Curva local a 10 años con beta unitaria supuesta. Las primas se detallan en Supuestos."}</p>
          {t.risks.map(r=><p key={r}>{r}</p>)}
        </section></div>
        <details><summary>Probar otra ponderación</summary>
          <label>Peso de la valoración objetiva · {mix} %<input type="range" min="0" max="100" step="5" value={mix} onChange={e=>setMix(Number(e.target.value))}/></label>
          <p><strong>{price(custom)} · {valuationGap(custom/q-1)}</strong>. Esta simulación local conserva los pesos del gestor y del informe.</p>
        </details>
      </div>
    </Panel>
    {data.macro&&<MacroPanel macro={data.macro} readout={t.readout}/>}
  </>;
}
