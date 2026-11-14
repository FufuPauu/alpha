"""Validate generated XLSX structure and cached formula errors before delivery."""
from io import BytesIO
import math
from zipfile import ZipFile, BadZipFile
import xml.etree.ElementTree as ET


def validate_xlsx(content,required_sheets):
    ns={"s":"http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    try:
        with ZipFile(BytesIO(content)) as archive:
            if archive.testzip() is not None:
                raise ValueError("Excel corrupto: CRC")
            book=ET.fromstring(archive.read("xl/workbook.xml"))
            names={s.attrib["name"] for s in book.findall("s:sheets/s:sheet",ns)}
            if not set(required_sheets)<=names:
                raise ValueError("Faltan hojas requeridas en el Excel")
            for item in archive.namelist():
                if not item.startswith("xl/worksheets/sheet") or not item.endswith(".xml"):
                    continue
                sheet=ET.fromstring(archive.read(item))
                for cell in sheet.findall(".//s:c",ns):
                    if cell.attrib.get("t")=="e":
                        raise ValueError("Excel contiene error cacheado en "+item+"!"+cell.attrib.get("r","?"))
                    value=cell.find("s:v",ns)
                    if cell.attrib.get("t","n")=="n" and value is not None and value.text and not math.isfinite(float(value.text)):
                        raise ValueError("Excel contiene número no finito")
    except (BadZipFile,ET.ParseError,KeyError) as exc:
        raise ValueError("Estructura Excel inválida") from exc
    return content
