"""Private evidence, isolated from authoritative valuations and order sizing."""

import os
import re
import subprocess
import sys
from datetime import date
from hashlib import sha256
from math import isclose, isfinite
from pathlib import Path
from threading import BoundedSemaphore

from ..db import Jsonb, now
from .hub_reader import KINDS, MAX_BYTES
from .service import RESEARCH_VERSION, canonical

READERS = BoundedSemaphore(2)
FIELDS = {
    "ventas": "revenue",
    "ingresos": "revenue",
    "revenue": "revenue",
    "beneficio neto": "net_income",
    "net income": "net_income",
    "net_income": "net_income",
    "ebit": "ebit",
    "cash": "cash",
    "efectivo": "cash",
    "deuda": "debt",
    "debt": "debt",
}
UNITS = {"1": 1, "k": 1000, "m": 1_000_000, "bn": 1_000_000_000}
TOPICS = {
    "Liquidez": r"cash flow|liquidity|liquidez|flujo de caja",
    "Deuda": r"deuda|debt|leverage|apalancamiento",
    "Banca": r"cet1|morosidad|depósitos|non.performing",
    "Farmacia": r"patent|ensayo|clinical trial|phase [123]",
    "Tecnología": r"semiconduct|r&d|i\+d|stock.based|diluci",
    "Riesgos": r"risk|riesgo|impairment|deterioro",
}
GUIDES = {
    "BANKS": ["CET1", "Morosidad", "Coste de depósitos"],
    "INSURANCE": ["Solvencia", "Ratio combinado", "Reservas"],
    "PHARMA": ["Caducidad de patentes", "Ensayos publicados", "Concentración de ingresos"],
    "TECH": ["Inversión en I+D", "Dilución", "Dependencia de clientes"],
}


def parse(raw, filename):
    kind = filename.rpartition(".")[-1].lower()
    if (
        kind not in KINDS
        or not 1 <= len(raw) <= MAX_BYTES
        or len(filename) > 180
        or re.search(r"[\\/\x00-\x1f]", filename)
    ):
        raise ValueError("Nombre, tamaño o formato no admitido")
    if not READERS.acquire(blocking=False):
        raise ValueError("Lectores ocupados. Inténtalo en unos segundos.")
    try:
        safe_env = {
            k: v
            for k, v in os.environ.items()
            if k.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG", "PATH", "SYSTEMDRIVE"}
        }
        result = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).with_name("hub_reader.py")), kind],
            input=raw,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=25,
            env=safe_env,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode or not result.stdout:
            raise ValueError(
                "No se pudo leer el archivo. Comprueba el formato, los límites y la capa de texto."
            )
        return result.stdout.decode("utf8")
    except subprocess.TimeoutExpired as exc:
        raise ValueError("El archivo excede el tiempo de lectura") from exc
    finally:
        READERS.release()


def facts(body, published):
    """Only explicit five-column rows can be reconciled. Never infer units."""
    result = []
    for line_no, line in enumerate(body.splitlines(), 1):
        part, _, text = line.partition(" · ")
        cells = [x.strip() for x in text.split("|")]
        metric = FIELDS.get(cells[0].lower())
        if not metric or len(cells) != 5:
            continue
        _, period, currency, unit, number = cells
        item = dict(metric=metric, period=period, currency=currency, unit=unit, location=part, line=line_no)
        try:
            if (
                not re.fullmatch(r"[A-Z]{3}", currency)
                or date.fromisoformat(period) > published
                or not re.fullmatch(r"-?\d+(?:\.\d+)?", number)
            ):
                raise ValueError
            value = float(number) * UNITS[unit.lower()]
            if not isfinite(value):
                raise ValueError
            item["value"] = value
        except (KeyError, ValueError, OverflowError):
            item["invalid"] = True
        result.append(item)
        if len(result) > 1000:
            raise ValueError("Máximo de 1.000 observaciones por documento")
    return result


def compare(rows, snapshot):
    years = {y["period_end"]: y for y in snapshot.get("annual", [])}
    output = []
    for row in rows:
        year = years.get(row["period"], {})
        expected = year.get("values", {}).get(row["metric"])
        if row.get("invalid"):
            status = "Inválido"
        elif not year or expected is None:
            status = "Sin referencia"
        elif row["currency"] != year.get("currency", snapshot["reporting_currency"]):
            status = "Divisa distinta"
        else:
            status = (
                "Coincide"
                if isclose(row["value"], expected, rel_tol=0.001, abs_tol=0.01)
                else "Contradicción"
            )
        output.append(row | dict(status=status, reference=expected))
    return output


def latest(db, symbol):
    row = db.one(
        """SELECT snapshot,snapshot_hash FROM analysis WHERE symbol=%s AND snapshot->>'version'=%s
        AND as_of<=now() ORDER BY as_of DESC,created_at DESC LIMIT 1""",
        (symbol, RESEARCH_VERSION),
    )
    if not row:
        return None
    s = row["snapshot"]
    if sha256(canonical(s).encode()).hexdigest() != row["snapshot_hash"]:
        raise ValueError("Informe modificado")
    return s


def ingest(services, raw, filename, symbol, published):
    db = services.db
    if published > now().date():
        raise ValueError("Fecha futura")
    s = latest(db, symbol) if symbol else None
    if symbol and (not s or not s.get("isin")):
        raise ValueError("Elige una empresa con informe e ISIN o guarda como lectura general")
    isin = s["isin"] if s else ""
    body = parse(raw, filename)
    explicit = set(re.findall(r"(?i)\bISIN\s*[:=]\s*([A-Z]{2}[A-Z0-9]{9}\d)\b", body.upper()))
    if isin and explicit and explicit != {isin}:
        raise ValueError("El ISIN indicado no corresponde a la empresa seleccionada")
    rows = facts(body, published)
    topics = [name for name, pattern in TOPICS.items() if re.search(pattern, body, re.IGNORECASE)]
    digest = sha256(raw).hexdigest()
    with db.transaction() as conn:
        added = conn.execute(
            """INSERT INTO hub_document(digest,filename,symbol,isin,published,body,facts,topics)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING digest""",
            (digest, filename, symbol, isin, published, body, Jsonb(rows), Jsonb(topics)),
        ).fetchone()
        queued = False
        if added and s and db.settings.launch_authority and not db.settings.offline_replay:
            active = conn.execute("""SELECT 1 FROM paper_account WHERE id=1 AND managed AND write_authority
                AND NOT EXISTS (SELECT 1 FROM app_config WHERE key='hub_autonomy' AND value->>'active'='false')""").fetchone()
            if active:
                services.queue.enqueue(
                    "research",
                    dict(symbol=symbol, automatic=True),
                    f"hub-document:{symbol}:{now().date()}",
                    priority=4,
                    connection=conn,
                )
                queued = True
    return dict(digest=digest, added=bool(added), queued=queued)


def inspect(db, digest):
    doc = db.one("SELECT * FROM hub_document WHERE digest=%s", (digest,))
    if not doc:
        return None
    s = latest(db, doc["symbol"]) if doc["symbol"] else None
    if not s or s.get("isin") != doc["isin"]:
        return doc | dict(facts=compare(doc["facts"], {}))
    sector = s["research_scope"]["sector_key"]
    if re.search(
        "pharm|biotech", (s.get("sector") or "") + " " + (s["company"].get("industry") or ""), re.IGNORECASE
    ):
        sector = "PHARMA"
    elif re.search(
        "tech|software|semicon",
        (s.get("sector") or "") + " " + (s["company"].get("industry") or ""),
        re.IGNORECASE,
    ):
        sector = "TECH"
    return doc | dict(
        facts=compare(doc["facts"], s),
        analysis=s["id"],
        as_of=s["as_of"],
        checklist=GUIDES.get(sector, ["Márgenes", "Deuda", "Conversión en caja"]),
    )


def verified_feature(conn, s, stamp):
    """One feature per fiscal period, independent of duplicate uploads."""
    years = s.get("annual") or []
    if not years or not s.get("isin"):
        return None
    rows = conn.execute(
        """SELECT digest,facts FROM hub_document WHERE isin=%s AND symbol=%s AND received<=%s
        AND published<=%s ORDER BY received DESC LIMIT 101""",
        (s["isin"], s["symbol"], stamp, stamp.date()),
    ).fetchall()
    if len(rows) > 100:
        return None
    period = years[0]["period_end"]
    selected = {}
    for doc in rows:
        for fact in compare(doc["facts"], s):
            if fact["period"] != period or fact["metric"] not in ("revenue", "net_income"):
                continue
            if fact["status"] != "Coincide":
                return None
            selected.setdefault(fact["metric"], (fact["reference"], doc["digest"]))
    if len(selected) == 2 and selected["revenue"][0] > 0:
        margin = selected["net_income"][0] / selected["revenue"][0]
        if isfinite(margin) and abs(margin) <= 1:
            return dict(margin=margin, period=period, documents=sorted({v[1] for v in selected.values()}))
    return None
