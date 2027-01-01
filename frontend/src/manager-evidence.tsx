import { date, integer, pc } from "./api";
import { Empty, ErrorBox, Loading, Panel, useQuery } from "./components";

export type ShadowPortfolio = {
  coverage_complete:boolean; equity_weight:number;
  scenarios:{name:string;nav_loss:number}[];
  sector_weights:Record<string,number>; quotation_currency_weights:Record<string,number>;
  issuer_domicile_weights:Record<string,number>;
};
type Evidence = {
  status:string;as_of:string;horizon_sessions:number;observations:number;
  archive_coverage:{legacy_signals_not_reconstructed:number;eligible_frozen_signals:number;outcome_captures:number};
  cohorts:{model_version:string;policy_version:string;filters_hash:string;observations:number;entry_months:number;
    mean_net_return:number|null;benchmark_matched_observations:number}[];
  benchmark:{symbol:string;status:string};
  portfolio:{status:string;start?:string;end?:string;portfolio_return?:number;benchmark_return?:number;
    exposure_matched_return?:number;observations:number};
};
const stressLabels:Record<string,string> = {
  EQUITY_MINUS_25_PERCENT:"Bolsa −25 %",
  FOREIGN_CURRENCY_MINUS_10_PERCENT:"Divisas extranjeras −10 %",
  EQUITY_MINUS_35_AND_FOREIGN_FX_MINUS_10:"Bolsa −35 % y divisas extranjeras −10 %",
};

export function ManagerEvidence({shadow,reviewedAt}:{shadow?:ShadowPortfolio;reviewedAt?:string}) {
  const query = useQuery<Evidence|null>("/portfolio/evaluation?cached=true",60);
  const data = query.data;
  return <>
    <Panel title="Evidencia de resultados" meta={<a className="text-link" href="/api/portfolio/evaluation/download">Descargar evaluación</a>}>
      {query.error && <ErrorBox error={query.error}/>}
      {!data ? !query.error && (data===null ? <Empty>La evaluación de resultados se está preparando en segundo plano.</Empty> : <Loading/>) : <div className="panel-body">
        <p><strong>{data.status === "DESCRIPTIVE_SAMPLE_AVAILABLE" ? "Muestra descriptiva disponible" : "Evidencia futura todavía insuficiente"}</strong></p>
        <p className="muted">Cada versión conserva su señal y sus filtros. Los resultados se siguen aunque cambie el modelo. No hay una probabilidad de éxito estimada.</p>
        <dl className="metrics">
          <div><dt>Señales elegibles guardadas</dt><dd>{integer.format(data.archive_coverage.eligible_frozen_signals)}</dd></div>
          <div><dt>Resultados a {data.horizon_sessions} sesiones</dt><dd>{integer.format(data.observations)}</dd></div>
          <div><dt>Históricos de seguimiento</dt><dd>{integer.format(data.archive_coverage.outcome_captures)}</dd></div>
        </dl>
        <p className="muted">{integer.format(data.archive_coverage.legacy_signals_not_reconstructed)} análisis anteriores conservados. Si no guardaron su señal, no se reconstruye una con las reglas actuales.</p>
        {!!data.cohorts.length && <div className="table-scroll"><table><thead><tr><th>Versión</th><th>Política</th><th>Resultados maduros</th><th>Meses de entrada</th><th>Retorno medio orientativo</th></tr></thead><tbody>
          {data.cohorts.map(row=><tr key={row.model_version+row.policy_version+row.filters_hash}>
            <td>{row.model_version}</td><td>{row.policy_version}</td><td>{row.observations}</td><td>{row.entry_months}</td><td>{pc(row.mean_net_return)}</td>
          </tr>)}</tbody></table></div>}
        {data.portfolio.status === "DESCRIPTIVE_SAMPLE_AVAILABLE" ? <>
          <p>Libro registrado · {data.portfolio.start} a {data.portfolio.end} · referencia {data.benchmark.symbol} en EUR</p>
          <dl className="metrics"><div><dt>Cartera</dt><dd>{pc(data.portfolio.portfolio_return)}</dd></div>
            <div><dt>Referencia totalmente invertida</dt><dd>{pc(data.portfolio.benchmark_return)}</dd></div>
            <div><dt>Referencia con exposición anterior</dt><dd>{pc(data.portfolio.exposure_matched_return)}</dd></div></dl>
          <p className="muted">La comparación incluye diferencias de efectivo, costes y fiscalidad. La referencia usa efectivo sin intereses y no descuenta fiscalidad personal. No acredita alpha.</p>
        </> : <Empty>Faltan fechas comunes fiables para comparar la cartera con {data.benchmark.symbol} en EUR.</Empty>}
        <small className="muted">Evaluación: {date(data.as_of)}</small>
      </div>}
    </Panel>
    {shadow && <Panel title="Escenarios conjuntos de riesgo" meta={<span className="quiet">Comparación sin órdenes</span>}>
      <div className="panel-body">
        <p className="muted">Pesos observados antes de las órdenes de la revisión del {date(reviewedAt)}. Incluye posiciones inmóviles. Estos escenarios no tienen una probabilidad asignada.</p>
        {shadow.coverage_complete ? <>
          <dl className="metrics">{shadow.scenarios.map(row=><div key={row.name}><dt>{stressLabels[row.name] ?? row.name}</dt><dd>{pc(row.nav_loss)} del NAV</dd></div>)}</dl>
          <details><summary>Concentración observada</summary>
            {[["Sectores",shadow.sector_weights],["Divisas de cotización",shadow.quotation_currency_weights],["Domicilios",shadow.issuer_domicile_weights]].map(([label,weights])=>
              <p key={String(label)}><strong>{String(label)}</strong> · {Object.entries(weights as Record<string,number>).map(([name,weight])=>name+" "+pc(weight)).join(" · ")}</p>)}
            <p className="muted">Cotización y domicilio no sustituyen la exposición económica por ingresos. La liquidez de salida requiere una comprobación adicional.</p>
          </details>
        </> : <Empty>La cobertura de posiciones o de series está incompleta; no se muestra un estrés total de cartera.</Empty>}
      </div>
    </Panel>}
  </>;
}
