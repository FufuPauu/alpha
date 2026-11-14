"""Valuation package: DCF engine, extractors, n8n ingest and Excel export."""

from __future__ import annotations

from valuation.engine import value_model
from valuation.extractor import try_extract
from valuation.models import DCFAssumptions

__all__ = ["DCFAssumptions", "value_model", "build_dcf_workbook", "try_extract"]


def __getattr__(name: str):
    if name == "build_dcf_workbook":
        from valuation.excel_export import build_dcf_workbook

        return build_dcf_workbook
    raise AttributeError(name)
