"""FRED series with observation dates. Latest snapshots are never PIT histories."""
import os
import requests


class MacroFetcher:
    def __init__(self, api_key=None):
        self.api_key = api_key or os.getenv("FRED_API_KEY")

    def series(self, series_id, limit=120):
        if not self.api_key:
            return dict(status="SKIPPED", reason="Falta FRED_API_KEY", observations=[])
        if not 1 <= limit <= 5000:
            raise ValueError("FRED limit 1..5000")
        try:
            response = requests.get("https://api.stlouisfed.org/fred/series/observations",
                params=dict(api_key=self.api_key, series_id=series_id, file_type="json", sort_order="desc", limit=limit), timeout=15)
            response.raise_for_status()
            observations = [dict(date=r["date"], value=float(r["value"])) for r in response.json()["observations"] if r["value"] != "."]
            return dict(status="OK", source="FRED "+series_id, observations=observations,
                        limitation="Revised latest vintage; use ALFRED release-aware vintages for historical decisions")
        except (requests.RequestException, ValueError, KeyError):
            return dict(status="ERROR", reason="FRED no disponible o respuesta inválida", observations=[])
