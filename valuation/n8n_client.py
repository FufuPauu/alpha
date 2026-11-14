"""Webhook client for self-hosted n8n (free)."""

from __future__ import annotations

from typing import Any

import httpx

from valuation.extractor import assumptions_from_mapping
from valuation.models import DCFAssumptions


def trigger_n8n_webhook(url: str, ticker: str, timeout: float = 20.0) -> DCFAssumptions:
    """POST ticker to a local/free n8n webhook and map the JSON response into assumptions."""

    if not url.startswith(("http://", "https://")):
        raise ValueError("La URL del webhook n8n debe empezar por http:// o https://")
    with httpx.Client(timeout=timeout) as client:
        response = client.post(url, json={"ticker": ticker.upper(), "source": "finding-alphas"})
        response.raise_for_status()
        payload = response.json()
    if isinstance(payload, list) and payload:
        payload = payload[0]
    if not isinstance(payload, dict):
        raise ValueError("n8n no devolvió un objeto JSON.")
    inner: Any = payload.get("data") if "data" in payload else payload
    if isinstance(inner, list) and inner:
        inner = inner[0]
    if not isinstance(inner, dict):
        inner = payload
    return assumptions_from_mapping(inner)
