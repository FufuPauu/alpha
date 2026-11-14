"""Purged expanding-window regression and accounting distress diagnostics."""
import numpy as np
from layers.contracts import AnalysisContext, LayerResult


def accounting_scores(data):
    """Altman public manufacturing Z and full eight-variable Beneish M."""
    result = {}
    z = data.get("altman")
    if z and z.get("applicable_public_manufacturer"):
        if z["total_assets"] <= 0 or z["total_liabilities"] <= 0:
            raise ValueError("Positive assets/liabilities required for Altman")
        a, l = z["total_assets"], z["total_liabilities"]
        result["altman_z"] = (1.2*z["working_capital"]/a+1.4*z["retained_earnings"]/a
                              +3.3*z["ebit"]/a+.6*z["market_equity"]/l+z["sales"]/a)
    b = data.get("beneish_indices")
    if b:
        names = ("DSRI", "GMI", "AQI", "SGI", "DEPI", "SGAI", "TATA", "LVGI")
        if any(k not in b or not np.isfinite(b[k]) for k in names):
            raise ValueError("Eight finite Beneish indices required")
        result["beneish_m"] = (-4.84+.920*b["DSRI"]+.528*b["GMI"]+.404*b["AQI"]+.892*b["SGI"]
                               +.115*b["DEPI"]-.172*b["SGAI"]+4.679*b["TATA"]-.327*b["LVGI"])
    return result


def walk_forward_ml(dataset):
    """Each target end date must precede the next prediction date.

    Features are precomputed PIT inputs; historical fundamental snapshots must
    never be rebuilt from today's Yahoo snapshot. Targets are simple 12m returns.
    """
    from sklearn.ensemble import HistGradientBoostingRegressor
    x, y = np.asarray(dataset["features"], dtype=float), np.asarray(dataset["targets"], dtype=float)
    dates = np.asarray(dataset["feature_dates"], dtype="datetime64[D]")
    ends = np.asarray(dataset["target_end_dates"], dtype="datetime64[D]")
    if x.ndim != 2 or x.shape[0] != len(y) or len(dates) != len(y) or len(ends) != len(y) or len(y) < 100:
        raise ValueError("ML requires >=100 features/targets/date pairs")
    if not np.all(np.isfinite(x)) or not np.all(np.isfinite(y)) or np.any(np.diff(dates) <= np.timedelta64(0, "D")) or np.any(ends <= dates):
        raise ValueError("ML requires finite data, sorted unique dates and forward target ends")
    predictions, actual, folds, baselines = [], [], [], []
    edges = np.linspace(max(60,len(y)//2),len(y),6,dtype=int)
    for idx,end in zip(edges,edges[1:]):
        train = (ends < dates[idx]) & (np.arange(len(y)) < idx)
        if train.sum() < 40:
            continue
        model = HistGradientBoostingRegressor(max_iter=80, max_leaf_nodes=7, l2_regularization=1., random_state=42)
        model.fit(x[train], y[train])
        predictions.extend(model.predict(x[idx:end]).astype(float).tolist())
        actual.extend(y[idx:end].tolist())
        baselines.extend([float(y[train].mean())]*(end-idx))
        folds.append(dict(prediction_date=str(dates[idx]),test_end=str(dates[end-1]),test_count=end-idx,
                          train_count=int(train.sum()),max_target_end=str(ends[train].max())))
    if len(folds) < 3:
        raise ValueError("Insufficient purged walk-forward folds")
    current_date = np.datetime64(dataset["prediction_date"], "D")
    train = ends < current_date
    if train.sum() < 40 or current_date <= dates[-1]:
        raise ValueError("Prediction date must follow historical features with >=40 resolved labels")
    model.fit(x[train], y[train])
    current = np.asarray(dataset["current_features"], dtype=float).reshape(1, -1)
    if current.shape[1]!=x.shape[1] or not np.isfinite(current).all():
        raise ValueError("Current features must match training features and be finite")
    prediction = float(model.predict(current)[0])
    rmse = float(np.sqrt(np.mean((np.array(predictions)-actual)**2)))
    ic = float(np.corrcoef(predictions, actual)[0, 1]) if np.std(predictions) > 0 and np.std(actual) > 0 else None
    from validation.predictive_quality import predictive_quality
    spacing = float(np.median(np.diff(dates).astype("timedelta64[D]").astype(int)))
    horizon = float(np.median((ends-dates).astype("timedelta64[D]").astype(int)))
    validation = predictive_quality(actual,predictions,baselines,block_length=max(1,int(np.ceil(horizon/spacing))))
    return dict(predicted_return_12m=prediction, rmse=rmse, ic=ic, folds=folds,predictive_validation=validation,
                validation_predictions=predictions, validation_actual=actual,
                confidence=min(.7, 1/(1+5*rmse)), signal="SELL" if prediction < -.1 else "BUY" if prediction > .1 else "HOLD")


def run(ctx: AnalysisContext) -> LayerResult:
    metrics = accounting_scores(ctx.data.get("accounting", {}))
    metrics.update({k:v for k,v in ctx.data.get("diagnostics",{}).get("metrics",{}).items()
                    if k in {"altman_z","beneish_m","piotroski_f_proxy","accruals_ni_minus_cfo_to_assets"} and v is not None})
    target, confidence = None, .5*ctx.data_quality
    if ctx.data.get("ml_dataset"):
        dataset = ctx.data["ml_dataset"]
        prediction_date = np.datetime64(dataset["prediction_date"], "D")
        if prediction_date > np.datetime64(ctx.observed_at[:10], "D") or np.any(np.asarray(dataset["target_end_dates"], dtype="datetime64[D]") >= prediction_date):
            raise ValueError("ML labels must be resolved before prediction_date, which cannot exceed observation date")
        metrics.update(walk_forward_ml(ctx.data["ml_dataset"]))
        qualified = metrics["predictive_validation"]["status"]=="OOS_CANDIDATE" and metrics["predicted_return_12m"] > -1
        target = ctx.assumptions.market_price*(1+metrics["predicted_return_12m"]) if qualified else None
        metrics["price_vote_eligible"] = qualified
        confidence = metrics["confidence"]*ctx.data_quality if qualified else .25*ctx.data_quality
    if not metrics:
        return LayerResult.skipped(7, "ML y calidad contable", "Falta dataset point-in-time etiquetado o datos contables para Z/M")
    warnings=["Z solo aplicable a manufactureras cotizadas; M es señal de screening, no prueba de fraude.",
              "Walk-forward interno no sustituye validación externa; sin FinBERT/SHAP si no se aportan."]
    if metrics.get("price_vote_eligible") is False:
        warnings.append("ML no aporta precio: no demuestra mejora frente a referencias simples con suficientes bloques independientes.")
    return LayerResult(7, "ML y calidad contable", confidence=confidence, target_price=target, metrics=metrics,
                       warnings=warnings,
                       methodology="Gradient boosting con purga por fin de etiqueta; Altman Z público industrial y Beneish 8 índices")
