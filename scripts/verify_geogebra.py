"""Optional developer QA against the vendor XSD (requires lxml).

Downloads schemas only from the documented GeoGebra XSD directory, as data.
Does not launch GeoGebra or claim that visual rendering has been verified.
"""
from io import BytesIO
from pathlib import Path
import sys
from urllib.parse import urljoin, urlsplit
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def main():
    import requests
    from lxml import etree
    from config.valuation import ValuationConfig
    from financial_core.matrix_analytics import evaluate_matrix
    from reports.geogebra_export import build_geogebra,build_matrix_geogebra
    from tests.test_export_math_coherence import industrial_result,bank_result
    from tests.test_terminal_quant import histories
    folder=ROOT/".cache"/"geogebra-schema";folder.mkdir(parents=True,exist_ok=True)
    base="https://www.geogebra.org/apps/xsd/"
    def fetch(name,seen=None):
        seen=seen or set()
        if name in seen:return
        if len(seen)>10 or not name.endswith(".xsd") or "/" in name or "\\" in name:raise ValueError("Unexpected schema include")
        seen.add(name);path=folder/name
        if not path.exists():
            r=requests.get(urljoin(base,name),timeout=15,allow_redirects=False)
            r.raise_for_status()
            if len(r.content)>2_000_000:raise ValueError("Schema too large")
            path.write_bytes(r.content)
        root=etree.fromstring(path.read_bytes())
        for node in root.findall("{http://www.w3.org/2001/XMLSchema}include"):
            location=node.get("schemaLocation")
            if location:fetch(location,seen)
    fetch("ggb.xsd")
    schema=etree.XMLSchema(etree.parse(str(folder/"ggb.xsd")))
    matrix=evaluate_matrix(histories(),currencies={t:"USD" for t in histories()})
    cases=[]
    for name,result in [("FCFF",industrial_result()),("RI",bank_result())]:
        cases.extend((name+str(d),build_geogebra(result,d)) for d in (2,3))
    cases.extend(("Matrix"+str(d),build_matrix_geogebra(matrix,d)) for d in (2,3))
    for name,content in cases:
        with ZipFile(BytesIO(content)) as archive:
            document=etree.fromstring(archive.read("geogebra.xml"))
            if not schema.validate(document):
                raise ValueError(name+": "+str(schema.error_log))
        print(name+": vendor XSD PASS")


if __name__=="__main__":main()
