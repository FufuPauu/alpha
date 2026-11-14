"""Reconstruct a complete analysis from exported JSON without network requests."""
from config.valuation import ValuationConfig
from financial_core.conventions import DiscountCurve
from layers.contracts import AnalysisContext
from valuation.models import (DCFAssumptions, ModelType, Scenario, DiscountConvention, ValuationMethod, DataSource, NicheSegment)


def context_from_payload(payload):
    p = payload.get("snapshot", payload)
    assumptions = dict(p["assumptions"])
    for name, cls in dict(model_type=ModelType, scenario=Scenario, discount=DiscountConvention,
                          method=ValuationMethod, source=DataSource).items():
        if name in assumptions:
            assumptions[name] = cls(assumptions[name])
    assumptions["segments"] = [NicheSegment(**s) for s in assumptions.get("segments", [])]
    config = dict(p.get("config", {}))
    if "layer_weights" in config:
        config["layer_weights"] = {int(k): v for k, v in config["layer_weights"].items()}
    if "bot_weights" in config:
        config["bot_weights"] = tuple(config["bot_weights"])
    data = dict(p.get("data", {}))
    if isinstance(data.get("discount_curve"), dict):
        curve = dict(data["discount_curve"])
        curve["times"], curve["factors"] = tuple(curve["times"]), tuple(curve["factors"])
        data["discount_curve"] = DiscountCurve(**curve)
    metadata = {k: p[k] for k in ("observed_at", "source", "mode", "data_quality") if k in p}
    return AnalysisContext(DCFAssumptions(**assumptions), ValuationConfig(**config), data=data, **metadata)
