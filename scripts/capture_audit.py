"""Freeze the dossier evidence set using local files and read-only database access."""

from argparse import ArgumentParser
from datetime import datetime, timezone
from hashlib import sha256
import json
import logging
from pathlib import Path
from urllib.parse import quote
import zlib

import psycopg
import pymupdf
import requests

from audit_analysis import issuer_inputs
from finding_alphas.adapters.parquet import HistoryStore
from finding_alphas.research.service import canonical


LOGGER = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[1]
FILING = "https://www.sec.gov/Archives/edgar/data/320193/000032019326000026/aapl-20260926.htm"
FILING_PDF = "https://s2.q4cdn.com/470004039/files/doc_financials/2026/_10-K-2026-As-Filed.pdf"
BLS = "https://api.bls.gov/publicAPI/v2/timeseries/data/CUUR0000SA0"
PDFS = {"AAPL": "output/pdf/Finding Alphas - AAPL.pdf", "MSFT": ".runtime/review/MSFT-final.pdf",
        "ITX.MC": ".runtime/review/ITX.MC-final.pdf"}


def extract_pdf(path: Path) -> dict:
    """Retain each complete page and its positioned text spans for cell-level tracing."""
    with pymupdf.open(path) as document:
        return {"path":str(path.relative_to(ROOT)), "sha256":sha256(path.read_bytes()).hexdigest(),
                "pages":[{"page":page.number+1, "text":page.get_text(sort=False).replace("\u00a0", " ").strip(),
                          "spans":[[round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2), text]
                                   for x0, y0, x1, y1, text, *_ in page.get_text("blocks") if text.strip()]}
                         for page in document]}


def cached_chart(connection, symbol: str) -> dict:
    """Read the original provider cache key, retaining only prices and session metadata."""
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(symbol, safe='')}"
    request = ["yahoo", url, {"range":"2y", "interval":"1d", "includePrePost":"false", "events":"div,splits"}]
    key = sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
    hit = connection.execute("SELECT body,retrieved_at FROM source_response WHERE cache_key=%s", (key,)).fetchone()
    if hit is None:
        raise FileNotFoundError(f"No se conserva la respuesta de histórico de {symbol}.")
    body = zlib.decompress(hit[0])
    row = json.loads(body)["chart"]["result"][0]
    meta = row["meta"]
    if meta["symbol"] != symbol:
        raise ValueError(f"Identidad inesperada en el histórico de {symbol}.")
    indicators = row["indicators"]
    raw = indicators["quote"][0]
    adjusted = indicators["adjclose"][0]["adjclose"]
    prices = [dict(at=datetime.fromtimestamp(timestamp, timezone.utc).isoformat(), close=close,
                   adjusted_close=adj, volume=volume)
              for timestamp, close, adj, volume in zip(row["timestamp"], raw["close"], adjusted, raw["volume"],
                                                       strict=True) if close is not None and close > 0]
    return {"retrieved_at":hit[1].isoformat(), "body_sha256":sha256(body).hexdigest(), "url":url,
            "meta":{key:meta.get(key) for key in ("symbol","exchangeTimezoneName","gmtoffset","currentTradingPeriod")},
            "prices":prices}


def external_evidence() -> dict:
    """Pin the issuer's filing and the same-month, unadjusted BLS CPI observations."""
    with requests.Session() as session:
        response = session.get(FILING_PDF, timeout=25)
        response.raise_for_status()
        raw = response.content
        with pymupdf.open(stream=raw, filetype="pdf") as document:
            pages = {str(number):document[number-1].get_text() for number in (2, 35, 37, 39, 42)}
        filing = issuer_inputs({"filing_pages":pages})
        cpi = {}
        for end in (2017, 2020, 2023, 2026):
            response = session.get(BLS, params={"startyear":end-2,"endyear":end}, timeout=20)
            response.raise_for_status()
            packet = response.json()
            if packet["status"] != "REQUEST_SUCCEEDED":
                raise ValueError(packet["message"])
            cpi.update({row["year"]:float(row["value"]) for row in packet["Results"]["series"][0]["data"]
                        if row["period"] == "M09"})
    return {"filing_url":FILING,"filing_pdf_url":FILING_PDF,"filing_pdf_sha256":sha256(raw).hexdigest(),
            "filing_inputs":filing,"filing_page_numbers":[2,35,37,39,42],"cpi_url":BLS,"cpi_september":cpi}


def capture() -> dict:
    runtime = ROOT / ".runtime"
    store = HistoryStore(runtime / "storage")
    evidence = {"dossiers":{},"charts":{}}
    with psycopg.connect((runtime / "database.url").read_text().strip(),
                         options="-c default_transaction_read_only=on", connect_timeout=5) as connection:
        for symbol, path in PDFS.items():
            pdf = extract_pdf(ROOT / path)
            identifier = next(line for line in pdf["pages"][-1]["text"].splitlines()
                              if len(line) == 36 and line.count("-") == 4)
            snapshot, checksum = connection.execute(
                "SELECT snapshot,snapshot_hash FROM analysis WHERE id=%s AND symbol=%s", (identifier,symbol)).fetchone()
            if sha256(canonical(snapshot).encode()).hexdigest() != checksum:
                raise ValueError(f"Firma del snapshot no coincide para {symbol}.")
            prices = store.read(snapshot["history_ref"])
            parquet_path = store.root / (snapshot["history_ref"] + ".parquet")
            evidence["dossiers"][symbol] = {"pdf":pdf,"snapshot":snapshot,"snapshot_sha256":checksum,
                "parquet_sha256":sha256(parquet_path.read_bytes()).hexdigest(),
                "prices":[row | {"at":row["at"].astimezone(timezone.utc).isoformat()} for row in prices]}
        for symbol in (*PDFS, "SPY", "^IBEX"):
            evidence["charts"][symbol] = cached_chart(connection, symbol)
        filters = connection.execute("SELECT value FROM app_config WHERE key='paper_filters'").fetchone()
        evidence["paper_filters_at_capture"] = filters[0] if filters else {}
    evidence["external"] = external_evidence()
    return evidence


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    target = parser.parse_args().output
    logging.basicConfig(level=logging.INFO)
    try:
        evidence = capture()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(evidence, ensure_ascii=False, allow_nan=False, separators=(",",":")), encoding="utf-8")
    except (OSError, ValueError, psycopg.Error, requests.RequestException):
        LOGGER.exception("Falló la captura de evidencia")
        raise SystemExit(1)
    LOGGER.info("Evidencia fijada en %s", target)


if __name__ == "__main__":
    main()
