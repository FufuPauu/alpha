import { useState } from "react";
import { date, eur, num, pc } from "./api";
import { Empty, Panel } from "./components";

type Row = {
  symbol: string;
  cohort: "CANDIDATE" | "HELD";
  status: string;
  through?: string;
  reference_date?: string;
  remaining_sessions?: number;
  distance_from_reference?: number;
  probability_above_reference?: number;
  probability_below_reference?: number;
  probability_net_gain?: number;
  expected_net_return?: number;
  stress_loss_fraction?: number;
  sizing?: {
    loss_budget_cents: number;
    stress_exposure_cap_cents: number;
    modeled_loss_cents: number;
    reduction_to_cap_cents: number;
  } | null;
  validation?: { status: string; blocks: number; brier: number | null; baseline_brier: number | null };
};
export type MarkovReport = {
  as_of: string;
  rows: Row[];
  round_trip_cost: number;
  min_stress_drop: number;
  max_nav_loss_budget: number;
};

const pending: Record<string, string> = {
  STALE_OR_MISSING_CLOSE: "Cierres recientes pendientes",
  INSUFFICIENT_CLOSES: "Histórico insuficiente",
  INSUFFICIENT_STATE_SUPPORT: "Pocas transiciones desde el rango actual",
};
const validationStatus: Record<string, string> = {
  LOWER_BRIER: "Menor error que la referencia",
  BASELINE_MATCHES_OR_WINS: "La referencia iguala o mejora el modelo",
  INSUFFICIENT_BLOCKS: "Pocos bloques independientes",
};

export function MarkovSelection({report}: {report?:MarkovReport}) {
  const [cohort, setCohort] = useState<Row["cohort"]>("CANDIDATE");
  const rows = report?.rows.filter(row => row.cohort === cohort) ?? [];
  return <Panel title="Selección Markov" meta={<span className="quiet">En investigación</span>}>
    {report ? <>
      <div className="panel-body">
        <p>Estima la dirección a partir de cierres en EUR. Las candidatas con estimación se ordenan por el retorno neto estimado por sesión.</p>
        <div className="position-switch" role="group" aria-label="Acciones en evaluación Markov">
          <button type="button" className={cohort === "CANDIDATE" ? "selected" : ""} aria-pressed={cohort === "CANDIDATE"}
            onClick={() => setCohort("CANDIDATE")}>Candidatas</button>
          <button type="button" className={cohort === "HELD" ? "selected" : ""} aria-pressed={cohort === "HELD"}
            onClick={() => setCohort("HELD")}>En cartera</button>
        </div>
      </div>
      {rows.length ? <div className="table-scroll"><table><thead><tr>
        <th>Acción</th><th>Horizonte</th><th>Probabilidad estimada</th><th>Retorno neto estimado</th>
        <th>{cohort === "HELD" ? "Estrés y exposición" : "Techo de exposición por estrés"}</th><th>Validación temporal</th>
      </tr></thead><tbody>
        {rows.map(row => <tr key={row.symbol}>
          <td><strong>{row.symbol}</strong>{row.through && <small className="cell-sub">Cierre {date(row.through)}</small>}</td>
          {row.status !== "RESEARCH_ESTIMATE" ? <td colSpan={5}>{pending[row.status] ?? row.status}</td> : <>
            <td>{row.remaining_sessions} sesiones restantes
              <small className="cell-sub">Referencia {date(row.reference_date)} · distancia {pc(row.distance_from_reference)}</small></td>
            <td>{pc(row.probability_net_gain)} de ganancia tras costes
              <small className="cell-sub">Sobre la referencia {pc(row.probability_above_reference)} · por debajo {pc(row.probability_below_reference)}</small></td>
            <td className={(row.expected_net_return ?? 0) > 0 ? "positive" : "negative"}>{pc(row.expected_net_return)}</td>
            <td>{eur(row.sizing?.stress_exposure_cap_cents)}
              {row.sizing && <small className="cell-sub">
                {cohort === "HELD" ? `Pérdida de estrés ${eur(row.sizing.modeled_loss_cents)} · reducción indicativa ${eur(row.sizing.reduction_to_cap_cents)}`
                  : `Presupuesto de pérdida ${eur(row.sizing.loss_budget_cents)}`}
              </small>}
              <small className="cell-sub">Pérdida de estrés por euro invertido {pc(row.stress_loss_fraction)}</small></td>
            <td>{row.validation && <>
              {validationStatus[row.validation.status] ?? row.validation.status}
              <small className="cell-sub">{row.validation.blocks} bloques · Brier {num(row.validation.brier)} / {num(row.validation.baseline_brier)}</small>
            </>}</td>
          </>}
        </tr>)}
      </tbody></table></div> : <Empty>Sin acciones de este grupo en la última revisión.</Empty>}
      <div className="panel-body"><details><summary>Supuestos y alcance</summary>
        <p>La referencia se fija al primer cierre observado del mes. El modelo actualiza el rango y las sesiones restantes a medida que llegan nuevos cierres.
          La validación avanza por bloques sin solapar los periodos evaluados y compara el error Brier con la frecuencia histórica de ganancias.</p>
        <p>Coste de ida y vuelta de referencia {pc(report.round_trip_cost)}. Caída mínima de estrés {pc(report.min_stress_drop)}.
          El presupuesto por acción baja según se reduce el retorno neto estimado, hasta la mitad de su máximo del {pc(report.max_nav_loss_budget)} del patrimonio.
          Los importes son escenarios de investigación; el cálculo no coloca órdenes.</p>
      </details></div>
    </> : <Empty>Las estimaciones aparecerán tras la siguiente revisión del gestor.</Empty>}
  </Panel>;
}
