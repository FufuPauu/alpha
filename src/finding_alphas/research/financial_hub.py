"""Financial Hub references and dated report material supplied under license."""

from base64 import b64decode
from datetime import date, datetime
from io import BytesIO
import json
from math import isfinite
import re
from urllib.parse import urlsplit


PRO = "https://pro.financial-hub.es/"
PUBLIC = "https://financial-hub.es"
ASSET_PATHS = {"EQUITY": "stock", "ETF": "etf", "MUTUALFUND": "fund"}
STATUS_LABELS = {
    "LINKS_ONLY": "Enlaces a la fuente. Sin datos importados para esta captura.",
    "IMPORTED": "Material de Financial Hub incorporado a esta captura.",
    "IMPORT_ERROR": "No se pudo incorporar el material de Financial Hub.",
}
ISIN_LINK_NOTE = "La ficha por ISIN puede abrir la cotización principal. Selecciona la bolsa del informe en Financial Hub."
TERMINAL_NOTE = "Busca el instrumento por nombre o ticker en Financial Hub Pro y abre GP para ver su gráfico técnico."
MAX_PACKET_BYTES = 2_000_000


def _text(value, label, limit=200):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"{label} no válido.")
    return value.strip()


def _url(value):
    value = _text(value, "Enlace de origen", 500)
    url = urlsplit(value)
    if (url.scheme != "https"
            or url.netloc not in {"financial-hub.es", "pro.financial-hub.es"}
            or any(char.isspace() or ord(char) < 32 or char == "\\" for char in value)):
        raise ValueError("El enlace de origen debe pertenecer a Financial Hub.")
    return value


def _items(value, label, minimum, maximum):
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        raise ValueError(f"{label} debe contener entre {minimum} y {maximum} elementos.")
    return value


def _cell(value):
    if value is None or type(value) is bool:
        return value
    if type(value) in {int, float} and abs(value) <= 1e100 and isfinite(value):
        return value
    if isinstance(value, str) and len(value) <= 1000:
        return value
    raise ValueError("Hay un valor no válido en una tabla.")


def _table(section):
    columns = [_text(label, "Columna", 60)
               for label in _items(section["columns"], "Columnas", 1, 8)]
    rows = [[_cell(value) for value in _items(row, "Fila", len(columns), len(columns))]
            for row in _items(section["rows"], "Filas", 1, 500)]
    return dict(title=_text(section["title"], "Título"), source=_url(section["source"]),
                columns=columns, rows=rows)


def _chart(section, cutoff):
    chart = dict(title=_text(section["title"], "Título"), source=_url(section["source"]))
    if "png_base64" in section:
        from PIL import Image

        image_data = b64decode(_text(section["png_base64"], "PNG", MAX_PACKET_BYTES), validate=True)
        if not image_data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("El gráfico original debe ser PNG.")
        try:
            with Image.open(BytesIO(image_data)) as image:
                width, height = image.size
                if width > 4000 or height > 3000:
                    raise ValueError("El PNG supera 4000 × 3000 píxeles.")
                dpi = image.info.get("dpi", (96, 96))
                image.load()
        except Image.DecompressionBombError as exc:
            raise ValueError("El PNG supera 4000 × 3000 píxeles.") from exc
        return chart | dict(png_base64=section["png_base64"], width=width, height=height,
                            dpi=[axis or 96 for axis in dpi],
                            credit=_text(section["credit"], "Atribución del gráfico"))
    points = []
    for row in _items(section["points"], "Puntos del gráfico", 2, 5000):
        stamp, value = _items(row, "Punto del gráfico", 2, 2)
        day = date.fromisoformat(stamp)
        if day > cutoff or (points and day.isoformat() <= points[-1][0]):
            raise ValueError("Fechas de la serie futuras, duplicadas o desordenadas.")
        if type(value) not in {int, float}:
            raise ValueError("Se esperaba un valor numérico en la serie.")
        points.append([day.isoformat(), _cell(value)])
    return chart | dict(unit=_text(section["unit"], "Unidad", 50), points=points)


def capture_financial_hub(snapshot, directory, as_of):
    symbol = snapshot["symbol"]
    asset_type = snapshot["research_scope"]["asset_type"]
    isin = snapshot.get("isin")
    links = [["Terminal Financial Hub Pro", PRO]]
    route = ASSET_PATHS.get(asset_type)
    context = dict(status="LINKS_ONLY", links=links, link_note=TERMINAL_NOTE if asset_type in ASSET_PATHS else None)
    if route and isinstance(isin, str) and re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", isin):
        links.insert(0, ["Ficha y gráfico por ISIN", f"{PUBLIC}/{route}/{isin}"])
        context["link_note"] = ISIN_LINK_NOTE
    if asset_type == "EQUITY":
        links.append(["Buscador de documentos", f"{PUBLIC}/documentos"])
    if directory is None:
        return context

    try:
        with (directory / ("instrument-" + symbol + ".json")).open("rb") as packet:
            raw = packet.read(MAX_PACKET_BYTES + 1)
        if len(raw) > MAX_PACKET_BYTES:
            raise ValueError("El fichero supera 2 MB.")
        data = json.loads(raw)
        if data.get("symbol") != symbol or data.get("isin") != isin:
            raise ValueError("El símbolo o ISIN del fichero no coincide con la captura.")
        observed_at = datetime.fromisoformat(data["observed_at"].replace("Z", "+00:00"))
        if observed_at.tzinfo is None or observed_at > as_of:
            raise ValueError("La fecha requiere zona horaria y debe preceder a la captura.")
        tables = [_table(table) for table in _items(data.get("tables", []), "Tablas", 0, 20)]
        charts = [_chart(chart, observed_at.date())
                  for chart in _items(data.get("charts", []), "Gráficos", 0, 20)]
        if not tables and not charts:
            raise ValueError("El fichero no contiene tablas ni gráficos.")
    except FileNotFoundError:
        return context
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, SyntaxError, RecursionError):
        return context | dict(status="IMPORT_ERROR",
                              issue="Revisar el formato, la identidad y la fecha del fichero de importación.")
    return context | dict(status="IMPORTED", observed_at=observed_at.isoformat(), tables=tables, charts=charts)
