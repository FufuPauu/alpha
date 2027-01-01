"""Bounded text extraction. Run in a short-lived child without database access."""

import csv
import re
import sys
from io import BytesIO, StringIO
from xml.etree import ElementTree as ET
from zipfile import ZipFile

MAX_BYTES = 8 * 1024 * 1024
MAX_TEXT = 600_000
KINDS = {"txt", "md", "csv", "pdf", "xlsx", "docx", "pptx"}


def office(raw, kind):
    with ZipFile(BytesIO(raw)) as z:
        members = z.infolist()
        if (
            len(members) > 1600
            or sum(m.file_size for m in members) > 40 * 1024 * 1024
            or len(set(z.namelist())) != len(members)
            or any(m.filename.lower().endswith("vbaproject.bin") for m in members)
        ):
            raise ValueError("Office incompatible")

        def tree(name):
            body = z.read(name)
            if b"<!DOCTYPE" in body.upper() or b"\0" in body:
                raise ValueError("XML no válido")
            return ET.fromstring(body)

        def parts(pattern):
            return sorted(
                (n for n in z.namelist() if re.fullmatch(pattern, n)),
                key=lambda n: int(re.search(r"(\d+)\.xml$", n)[1]),
            )

        if kind == "xlsx":
            strings = []
            if "xl/sharedStrings.xml" in z.namelist():
                strings = [
                    "".join(t.text or "" for t in s.iterfind(".//{*}t"))
                    for s in tree("xl/sharedStrings.xml").findall("{*}si")
                ]
            for sheet in parts(r"xl/worksheets/sheet\d+\.xml"):
                for row in tree(sheet).iterfind(".//{*}row"):
                    values = []
                    for cell in row.findall("{*}c"):
                        if cell.find("{*}f") is not None:
                            value = "[fórmula omitida]"
                        elif cell.get("t") == "inlineStr":
                            value = "".join(t.text or "" for t in cell.iterfind(".//{*}t"))
                        else:
                            value = cell.findtext("{*}v", "")
                            if cell.get("t") == "s":
                                if not value.isdigit():
                                    raise ValueError("Índice inválido")
                                value = strings[int(value)]
                        values.append(value)
                    yield sheet, " | ".join(values)
        else:
            names = ["word/document.xml"] if kind == "docx" else parts(r"ppt/slides/slide\d+\.xml")
            for name in names:
                for paragraph in tree(name).iterfind(".//{*}p"):
                    yield name, "".join(t.text or "" for t in paragraph.iterfind(".//{*}t"))


def extract(raw, kind):
    if not raw or len(raw) > MAX_BYTES or kind not in KINDS:
        raise ValueError("Formato o tamaño no admitido")
    if kind == "pdf":
        from pypdf import PdfReader

        pdf = PdfReader(BytesIO(raw))
        if pdf.is_encrypted or len(pdf.pages) > 400:
            raise ValueError("PDF protegido o demasiado extenso")
        chunks = ((f"p. {i}", page.extract_text()) for i, page in enumerate(pdf.pages, 1))
    elif kind in {"docx", "pptx", "xlsx"}:
        chunks = office(raw, kind)
    else:
        text = raw.decode("utf-8-sig")
        if kind == "csv":
            delim = max(",;\t", key=lambda d: text.partition("\n")[0].count(d))
            chunks = (
                (f"fila {i}", " | ".join(row))
                for i, row in enumerate(csv.reader(StringIO(text), delimiter=delim, strict=True), 1)
            )
        else:
            chunks = (("texto", text),)
    lines = []
    total = 0
    for part, body in chunks:
        for line in body.splitlines():
            if not line.strip():
                continue
            if "\0" in line or len(lines) >= 20000:
                raise ValueError("Contenido no válido o excesivo")
            total += len(line) + len(part) + 4
            if total > MAX_TEXT:
                raise ValueError("Texto demasiado extenso")
            lines.append(f"{part} · {line.strip()}")
    if not lines:
        raise ValueError("No hay texto legible")
    return "\n".join(lines)


if __name__ == "__main__":
    try:
        if sys.platform == "win32":
            import msvcrt
            import os

            msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
            msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
        sys.stdout.buffer.write(extract(sys.stdin.buffer.read(MAX_BYTES + 1), sys.argv[1]).encode())
    except Exception:
        sys.exit(2)
