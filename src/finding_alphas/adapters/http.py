from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
import json
import threading
import time
from urllib.parse import urlsplit
import zlib

import requests

from finding_alphas.db import Database, now


ORIGINS = {
    "clinicaltrials": {"clinicaltrials.gov"},
    "openfda": {"api.fda.gov"},
    "sec": {"data.sec.gov"},
    "sec_directory": {"www.sec.gov"},
    "nasdaq": {"www.nasdaqtrader.com"},
    "yahoo": {"query1.finance.yahoo.com", "query2.finance.yahoo.com"},
    "ecb": {"www.ecb.europa.eu", "data-api.ecb.europa.eu"},
    "openfigi": {"api.openfigi.com"},
    "gleif": {"api.gleif.org"},
    "french": {"mba.tuck.dartmouth.edu"},
    "fred": {"api.stlouisfed.org"},
    "fred_public": {"fred.stlouisfed.org"},
    "issuer_docs": set(),
}


class SourceError(Exception):
    def __init__(self, provider: str, reason: str, *, retry_after: int | None = None):
        super().__init__(f"{provider.upper()} · {reason}")
        self.provider = provider
        self.retry_after = retry_after


class ModelBusy(SourceError):
    """Local capacity limit. No inference was attempted on this engine."""
    def __init__(self):
        super().__init__("financial_models","Motor ocupado. Reintento pendiente.",retry_after=45)


@dataclass(frozen=True)
class Packet:
    body: bytes
    retrieved_at: datetime

    def json(self):
        return json.loads(self.body)


def retry_seconds(value: str | None, default: int) -> int:
    if value:
        try:
            return max(1, min(86400, int(value)))
        except ValueError:
            try:
                timestamp = parsedate_to_datetime(value)
                if timestamp.tzinfo is None:
                    timestamp = timestamp.replace(tzinfo=timezone.utc)
                return max(1, min(86400, int((timestamp - now()).total_seconds())))
            except (TypeError, ValueError, OverflowError):
                pass
    return default


class Http:
    def __init__(self, db: Database):
        self.db = db
        self.local = threading.local()

    def _session(self):
        if not hasattr(self.local, "session"):
            self.local.session = requests.Session()
        return self.local.session

    def _reserve(self, provider):
        if not provider.startswith("sec") and provider!="openfigi":
            return 0
        with self.db.transaction() as conn:
            conn.execute("INSERT INTO source_health(provider) VALUES (%s) ON CONFLICT DO NOTHING", (provider,))
            row = conn.execute("SELECT next_request_at,cooldown_until FROM source_health WHERE provider=%s FOR UPDATE",
                               (provider,)).fetchone()
            stamp = now()
            if row["cooldown_until"] and row["cooldown_until"] > stamp:
                raise SourceError(provider, "acceso temporalmente pausado",
                                  retry_after=1 + int((row["cooldown_until"] - stamp).total_seconds()))
            start = max(stamp, row["next_request_at"] or stamp)
            spacing = 2600 if provider=="openfigi" else 400
            conn.execute("UPDATE source_health SET next_request_at=%s WHERE provider=%s",
                         (start+timedelta(milliseconds=spacing),provider))
        return max(0, (start - now()).total_seconds())

    def get(self, provider, url, *, params=None, ttl=300, max_bytes=24_000_000, body=None,approved_origin=None,revalidate=False):
        # All legacy HTTP providers and their response cache are closed. The
        # Financial Hub MCP client has a separate authenticated transport.
        raise SourceError("source_policy", "Fuente bloqueada: los datos del flujo deben entrar por Financial Hub MCP.")

    def _failure(self, error: SourceError, health_key=None, *, cooldown=True):
        stamp = now()
        pause = stamp + timedelta(seconds=error.retry_after) if cooldown and error.retry_after else None
        self.db.execute("""
            INSERT INTO source_health(provider,last_error_at,last_error,cooldown_until)
            VALUES (%s,%s,%s,%s) ON CONFLICT(provider) DO UPDATE SET
              last_error_at=excluded.last_error_at,last_error=excluded.last_error,
              cooldown_until=greatest(excluded.cooldown_until,source_health.cooldown_until)
        """, (health_key or error.provider, stamp, str(error), pause))
