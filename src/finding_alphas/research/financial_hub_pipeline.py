"""Raw Financial Hub MCP capture and pre-model filtering stages.

Collection preserves the complete MCP result. Validation and denoising return new
objects and never rewrite the source packet.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
from math import isfinite, sqrt
from pathlib import Path
import os
import statistics
import uuid


SOURCE_ID = "financial-hub-mcp"
READ_TOOLS = frozenset({
    "fetch", "get_asset", "get_derivatives", "get_documents", "get_financials", "get_funds",
    "get_markets", "get_pension_and_managed_portfolios", "get_positioning", "get_prediction_markets",
    "get_prices", "get_rates_macro", "screen", "search",
})
FILTER_VERSION = "causal-hampel-median-1"
# The primary-equity path is independent of the legacy multi-provider jobs.
EQUITY_RESEARCH_READY = True
# Do not release unported scheduling, order settlement or third-party jobs.
MODEL_PIPELINE_READY = False


def canonical(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def capture_tool_call(client, tool: str, arguments: dict, *, captured_at=None) -> dict:
    """Return a provenance envelope around the untouched read-only tool result."""
    if tool not in READ_TOOLS or not isinstance(arguments, dict):
        raise ValueError("Solo se admiten herramientas Financial Hub de lectura.")
    result = client.call_tool(tool, deepcopy(arguments))
    packet = {"source": SOURCE_ID, "tool": tool, "arguments": deepcopy(arguments),
              "captured_at": (captured_at or datetime.now(timezone.utc)).isoformat(),
              "raw_result": result}
    packet["raw_sha256"] = sha256(canonical(packet)).hexdigest()
    return packet


def capture_daily_history(client, listing):
    """Retry oversized MCP histories with an explicit, fully archived date window."""
    from datetime import timedelta
    from ..adapters.financial_hub_mcp import FinancialHubMCPError

    end = datetime.now(timezone.utc).date()
    for days in (None, 1461, 1278):
        params = dict(resolution="1d", pageSize=1500)
        if days is None:
            params["range"] = "5y"
        else:
            params.update({"from": (end-timedelta(days=days)).isoformat(), "to": end.isoformat()})
        try:
            return capture_tool_call(client, "get_prices", dict(kind="bars", listingId=listing, params=params))
        except FinancialHubMCPError as exc:
            if days == 1278 or "RESPUESTA_DEMASIADO_GRANDE" not in str(exc):
                raise


def persist_capture(directory: Path, packet: dict) -> dict:
    """Write an immutable raw capture atomically and return its path and digest."""
    if packet.get("source") != SOURCE_ID or not isinstance(packet.get("raw_result"), dict):
        raise ValueError("La captura no procede del MCP de Financial Hub.")
    digest = sha256(canonical({k:v for k,v in packet.items() if k!="raw_sha256"})).hexdigest()
    if packet.get("raw_sha256")!=digest:
        raise ValueError("Captura modificada antes de archivar.")
    target_dir = Path(directory) / "raw"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / (digest + ".json")
    if not target.exists():
        temporary = target.with_name(target.name + "." + uuid.uuid4().hex + ".tmp")
        temporary.write_bytes(canonical(packet))
        try:
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
    return {"source": SOURCE_ID, "sha256": digest, "path": str(target),
            "captured_at": packet.get("captured_at"), "tool": packet.get("tool")}


def verify_capture(reference: dict) -> bool:
    """Verify the archived raw payload against its immutable capture digest."""
    try:
        path = Path(reference["path"])
        packet = json.loads(path.read_bytes())
        if packet.get("source") != SOURCE_ID or packet.get("raw_sha256") != reference.get("sha256"):
            return False
        if (packet.get("tool") not in READ_TOOLS or packet["tool"]!=reference.get("tool")
                or packet.get("captured_at")!=reference.get("captured_at")):
            return False
        claimed = packet.pop("raw_sha256")
        return sha256(canonical(packet)).hexdigest() == claimed
    except (OSError, ValueError, TypeError, KeyError):
        return False


def causal_noise_filter(points, *, window=9, threshold=4.0):
    """Build a causal Hampel/median model view while preserving every raw point.

    Each input row is `{date, value}`. Large moves are flagged for a separate
    event/tail path and replaced only in the denoised view; the original row is
    retained verbatim in `raw_points`.
    """
    if type(threshold) not in (int, float) or not 0 < threshold < float("inf"):
        raise ValueError("El umbral de Hampel debe ser positivo y finito.")
    if isinstance(window, bool) or not isinstance(window, int) or not 3 <= window <= 61:
        raise ValueError("La ventana de filtrado debe estar entre 3 y 61.")
    if not isinstance(points, list) or not points:
        raise ValueError("La serie de Financial Hub está vacía.")
    raw = deepcopy(points)
    dates, values = [], []
    for row in raw:
        if not isinstance(row, dict) or not isinstance(row.get("date"), str):
            raise ValueError("La serie requiere fecha y valor numérico en cada punto.")
        value = row.get("value")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
            raise ValueError("La serie contiene un valor no finito o no numérico.")
        if dates and row["date"] <= dates[-1]:
            raise ValueError("La serie debe estar ordenada y no puede repetir fechas.")
        dates.append(row["date"])
        values.append(float(value))

    filtered, flags, diagnostics = [], [], []
    for index, value in enumerate(values):
        prior = values[max(0, index-window):index]
        replacement = value
        flagged = False
        center = spread = None
        if len(prior) >= 3:
            center = statistics.median(prior)
            mad = statistics.median(abs(item-center) for item in prior)
            spread = 1.4826 * mad
            deviation = abs(value-center)
            flagged = deviation > threshold * spread if spread > 0 else deviation > 0
            if flagged:
                replacement = center
        filtered.append(replacement)
        flags.append(flagged)
        diagnostics.append({"date": dates[index], "center": center, "robust_scale": spread,
                           "flagged_as_outlier": flagged,
                           "event_path_keeps_raw": flagged})
    return {"version": FILTER_VERSION, "window": window, "threshold": threshold,
            "dates": dates, "model_values": filtered, "raw_points": raw,
            "diagnostics": diagnostics, "outlier_count": sum(flags),
            "interpretation": "El suavizado es una vista derivada causal; los extremos originales siguen disponibles para riesgo y eventos."}


def run_independent_models(filtered_input: dict, models: dict[str, callable], *, max_workers=8) -> dict:
    """Run each registered model on its own copy; capture outputs and failures separately."""
    if not isinstance(filtered_input, dict) or filtered_input.get("version") != FILTER_VERSION:
        raise ValueError("Los modelos requieren la salida de la etapa de filtrado.")
    outputs = {}
    with ThreadPoolExecutor(max_workers=max(1, min(int(max_workers), 16))) as pool:
        futures = {pool.submit(model, deepcopy(filtered_input)): name for name, model in models.items()}
        for future in as_completed(futures):
            name = futures[future]
            try:
                outputs[name] = {"status": "COMPLETED", "result": future.result()}
            except Exception as exc:
                outputs[name] = {"status": "MODEL_ERROR", "error": type(exc).__name__}
    return {"version": "independent-model-batch-1", "filter_version": FILTER_VERSION,
            "model_count": len(models), "outputs": outputs}


def agent_ensemble(model_batch: dict) -> dict:
    """Collect independent model conclusions without averaging incompatible outputs."""
    outputs = model_batch.get("outputs") or {}
    completed = {name: row["result"] for name, row in outputs.items() if row.get("status") == "COMPLETED"}
    failed = sorted(name for name, row in outputs.items() if row.get("status") != "COMPLETED")
    return {"version": "research-agent-ensemble-1", "individual_results": completed,
            "failed_models": failed, "models_completed": len(completed),
            "status": "REQUIRES_MATHEMATICAL_APPROVAL" if completed and not failed else "INCOMPLETE_MODEL_BATCH",
            "aggregation_rule": "Preserve per-model conclusions; a downstream typed aggregator must reconcile only commensurate horizons, units, and return bases."}

