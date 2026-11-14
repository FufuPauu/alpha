"""Canonical visual synthesis and separate financial appendix exports."""
from reports.visual_research_report import build_layer_report as build_synthesis, build_financial_appendix

def build_layer_report(result):
    core=build_synthesis(result)
    # Partial diagnostics stay concise; legacy snapshots retain their original scope.
    if not result.get('business_quality') or result.get('status') in {'PARTIAL','BLOCKED'}:return core
    from io import BytesIO
    from pypdf import PdfReader,PdfWriter
    from reports.business_quality_report import supplement
    writer=PdfWriter()
    for content in (core,supplement(result)):
        for page in PdfReader(BytesIO(content)).pages:writer.add_page(page)
    if len(writer.pages)>30:raise ValueError('El informe supera 30 páginas; exporta el anexo de datos por separado')
    output=BytesIO();writer.write(output);return output.getvalue()

__all__ = ["build_layer_report","build_financial_appendix"]
