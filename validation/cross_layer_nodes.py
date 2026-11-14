"""V-01..V-10 checks; missing dependencies are SKIPPED, never PASS."""
from dataclasses import dataclass, field
import math
from scipy.optimize import brentq
from layers.contracts import AnalysisContext

NODE_LAYERS = {"V-01": (1, 2), "V-02": (2, 3), "V-03": (2, 4), "V-04": (2, 6),
               "V-05": (2, 3, 5), "V-06": (0, 2, 7), "V-07": (2, 8),
               "V-08": (2, 7), "V-09": (2, 4), "V-10": (7, 8)}


@dataclass
class NodeResult:
    node: str
    status: str
    message: str
    magnitude: float | None = None
    metrics: dict = field(default_factory=dict)
    affected_layers: tuple[int, ...] = ()

    def __post_init__(self):
        if self.status not in {"PASS", "WARNING", "FAIL", "SKIPPED"}:
            raise ValueError("Unknown node state")
        self.affected_layers = NODE_LAYERS[self.node]


def validate(ctx: AnalysisContext) -> list[NodeResult]:
    r, price, cfg = ctx.results, ctx.assumptions.market_price, ctx.config
    def metrics(layer):
        return r[layer].metrics if layer in r and r[layer].status == "OK" else {}
    def target(layer):
        return r[layer].target_price if layer in r and r[layer].status == "OK" else None
    l0, l2, l3, l4, l5, l6, l7, l8 = [metrics(k) for k in (0, 2, 3, 4, 5, 6, 7, 8)]
    result = []
    def add(node, status, message, magnitude=None, **extra):
        result.append(NodeResult(node, status, message, magnitude, extra))
    def skip(node, reason):
        add(node, "SKIPPED", reason)

    if target(1) is not None and l2.get("base_price") is not None and target(1) > 0:
        gap = abs(l2["base_price"]/target(1)-1)
        extra = {}
        try:
            from layers.layer_2_fundamental import shock_price
            implied_g = brentq(lambda g: shock_price(ctx.assumptions, l2["wacc"], g)-target(1), -.5, l2["wacc"]-1e-5)
            extra = dict(implied_terminal_growth=implied_g, terminal_growth_gap=implied_g-l2["g_terminal"])
        except ValueError:
            extra = dict(implied_growth_reason="Sin raíz dentro del intervalo admisible")
        add("V-01", "WARNING" if gap > cfg.multiples_tolerance else "PASS", "Divergencia DCF base frente a múltiplos", gap, **extra)
    else:
        skip("V-01", "Falta valoración válida por múltiplos L1; DCF base "+("disponible" if l2.get("base_price") is not None else "no disponible"))

    if l3:
        wacc, kd, ke = l3["wacc"], l3["kd"], l3["ke"]
        after_tax = kd*(1-ctx.assumptions.tax_rate)
        invalid = not min(ke, after_tax)-1e-10 <= wacc <= max(ke, after_tax)+1e-10
        roic = l2.get("projected_roic", [])
        destruction = bool(roic[-1] < wacc) if roic and roic[-1] is not None and math.isfinite(roic[-1]) else None
        status = "FAIL" if invalid else "WARNING" if wacc < kd or wacc < l3["rf"] or destruction else "PASS"
        add("V-02", status, "WACC debe reconciliar con Ke y Kd después de impuestos; WACC<Kd puede ser válido por escudo fiscal",
            wacc-kd, value_destruction=destruction, after_tax_kd=after_tax, wacc=wacc, kd=kd)
    else:
        skip("V-02", "Falta coste de capital L3")

    if l4.get("percentiles") and l2.get("base_price", 0) > 0:
        gap = abs(l4["percentiles"]["p50"]/l2["base_price"]-1)
        scenarios = l2["scenarios"]
        add("V-03", "WARNING" if gap > cfg.mc_tolerance else "PASS", "Mediana Monte Carlo frente a DCF base", gap,
            mc_p05=l4["percentiles"]["p05"], mc_p95=l4["percentiles"]["p95"],
            bear=scenarios["bear"]["target_price"], bull=scenarios["bull"]["target_price"])
    else:
        skip("V-03", "Falta distribución MC o precio DCF positivo")

    if l6 and l2.get("projected_growth"):
        probability = l6.get("recession_probability")
        limit = l6.get("recession_sector_growth")
        if l6.get("regime") != "Recession":
            add("V-04", "PASS", "No se activa condición de recesión; escenario macro ya calculado")
        elif probability is None or limit is None:
            skip("V-04", "Recesión por reglas: falta probabilidad calibrada o crecimiento sectorial en recesiones")
        else:
            gap = l2["projected_growth"][0]-limit
            add("V-04", "FAIL" if probability > .6 and gap > 0 else "PASS", "Crecimiento DCF vs sector en recesión", gap,
                recession_probability=probability, adverse_recalculated_target=l6.get("adjusted_target"))
    else:
        skip("V-04", "Falta escenario macro L6 o crecimiento DCF")

    if all(key in l5 for key in ("atm_iv", "hist_vol_median", "hist_vol_p75")) and l5["hist_vol_median"] > 0:
        ratio = l5["atm_iv"]/l5["hist_vol_median"]-1
        alert = l5["atm_iv"] > l5["hist_vol_p75"]
        # Policy in bps avoids the ambiguous k=0.5 unit in the original brief.
        overlay = min(max(50*ratio, 0.), 200.) if alert else 0.
        extra = dict(proposed_wacc_overlay_bps=overlay, overlay_policy="50bps × exceso relativo IV; tope 200bps")
        if alert and "base_price" in l2:
            from layers.layer_2_fundamental import shock_price
            extra["overlay_scenario_price"] = shock_price(ctx.assumptions, l2["wacc"]+overlay/10000, l2["g_terminal"])
        add("V-05", "WARNING" if alert else "PASS", "IV ATM vs percentil histórico; overlay como escenario separado", ratio, **extra)
    else:
        skip("V-05", "Falta IV ATM y distribución histórica comparable de volatilidad")

    qualitative, sentiment = l0.get("qualitative_score"), l7.get("finbert_sentiment_score")
    if l2.get("base_price") is not None and (qualitative is not None or sentiment is not None):
        up = l2["base_price"]/price-1
        alert = (qualitative is not None and qualitative < .4 and up > 0) or (sentiment is not None and sentiment < -.3 and up > .2)
        add("V-06", "WARNING" if alert else "PASS", "Value/sentiment trap según evidencia disponible", up,
            qualitative_score=qualitative, sentiment_score=sentiment)
    else:
        skip("V-06", "Falta score cualitativo/NLP documentado o DCF")

    if l8 and l8.get("spread_trend") is not None and l2.get("base_price") is not None:
        up = l2["base_price"]/price-1
        add("V-07", "WARNING" if up > 0 and l8["spread_trend"] > 0 else "PASS", "Señal equity frente a variación del spread de crédito", l8["spread_trend"],
            equity_upside=up, merton=l8.get("merton"), implied_equity_comparison="No identificada solo desde spread; no se inventa un equity target")
    else:
        skip("V-07", "Falta serie/variación de spread del emisor o DCF")

    if "predicted_return_12m" in l7 and l2.get("base_price") is not None:
        up = l2["base_price"]/price-1
        alert = l7.get("signal") == "SELL" and l7.get("confidence", 0) > .7 and up > .2
        add("V-08", "WARNING" if alert else "PASS", "Divergencia ML frente a fundamental", up-l7["predicted_return_12m"])
    else:
        skip("V-08", "Falta predicción ML validada o DCF")

    if "shock_price" in l2:
        stress_up = l2["shock_price"]/price-1
        add("V-09", "WARNING" if stress_up <= 0 else "PASS", "Shock simultáneo +100bps WACC y −50bps g terminal", stress_up,
            shock_price=l2["shock_price"], fragility_mc=l4.get("fragility"))
    else:
        skip("V-09", "Falta DCF válido para recalcular sensibilidad")

    z, b = l7.get("altman_z"), l7.get("beneish_m")
    distress = (z is not None and z < 1.81) or (b is not None and b > -1.78)
    if distress:
        add("V-10", "FAIL", "Credit watch: distress o señal de manipulación; limitar rating máximo a HOLD", altman_z=z, beneish_m=b)
    elif z is None or b is None:
        skip("V-10", "Falta Altman aplicable y/o Beneish completo; ausencia no equivale a seguridad")
    else:
        add("V-10", "PASS", "Sin breach en los umbrales de screening contable", altman_z=z, beneish_m=b)
    return result
