"""Stable export entry point; one company workbook implementation."""
from reports.company_workbook import build_company_workbook


def build_layer_workbook(result):
    return build_company_workbook(result)
