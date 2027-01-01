from contextlib import contextmanager
from datetime import datetime, timezone
import re
import unicodedata

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from .config import Settings


def now() -> datetime:
    return datetime.now(timezone.utc)


def normalize(value: str) -> str:
    folded = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().casefold()
    return " ".join(re.findall(r"[a-z0-9]+", folded))


class Database:
    def __init__(self, settings: Settings):
        self.settings = settings
        if settings.offline_replay:
            from psycopg.conninfo import conninfo_to_dict
            if (not conninfo_to_dict(settings.dsn).get("dbname","").endswith(("_replay","_test"))
                    or settings.storage.resolve()==Settings().storage.resolve()):
                raise ValueError("El replay requiere una base aislada y almacenamiento independiente.")
        self.pool = ConnectionPool(
            settings.dsn, min_size=1, max_size=settings.worker_count * 2 + 4, open=False,
            timeout=8, kwargs={"row_factory": dict_row, "connect_timeout": 5},
        )

    def open(self):
        self.pool.open(wait=True, timeout=10)
        with self.pool.connection() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(7412946202)")
            conn.execute(self.settings.schema.read_text(encoding="utf-8"))

    def close(self):
        self.pool.close()

    @contextmanager
    def transaction(self):
        with self.pool.connection() as conn:
            conn.offline_replay = self.settings.offline_replay
            yield conn

    def one(self, sql, params=()):
        with self.transaction() as conn:
            return conn.execute(sql, params or None).fetchone()

    def all(self, sql, params=()):
        with self.transaction() as conn:
            return conn.execute(sql, params or None).fetchall()

    def execute(self, sql, params=()):
        with self.transaction() as conn:
            return conn.execute(sql, params or None).rowcount


def upsert_instruments(conn, rows):
    params = [
        (row["symbol"], row["name"], normalize(" ".join(
            str(row.get(field) or "") for field in ("symbol", "name", "isin", "exchange", "cik"))),
         row.get("exchange"), row.get("country"), row.get("country_basis"), row.get("currency"),
         row.get("cik"), row.get("isin"), row.get("sector"), row["source_url"], row["observed_at"],
         row.get("provider_pe"), row.get("provider_cap"),row.get("security_name"))
        for row in rows
    ]
    if not params:
        return
    with conn.cursor() as cursor:
        cursor.executemany("""
            INSERT INTO instrument(symbol,name,search_key,exchange,country,country_basis,currency,cik,
                                   isin,sector,source_url,observed_at,provider_pe,provider_cap,security_name)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (symbol) DO UPDATE SET
              name=CASE WHEN excluded.observed_at >= instrument.observed_at THEN excluded.name ELSE instrument.name END,
              search_key=CASE WHEN excluded.observed_at >= instrument.observed_at
                THEN excluded.search_key || ' ' || coalesce(lower(instrument.isin),'') || ' ' || coalesce(instrument.cik::text,'')
                ELSE instrument.search_key END,
              exchange=coalesce(excluded.exchange,instrument.exchange),
              country=CASE WHEN instrument.country_basis='ISSUER_DOMICILE' AND
                excluded.country_basis IS DISTINCT FROM 'ISSUER_DOMICILE' THEN instrument.country
                ELSE coalesce(excluded.country,instrument.country) END,
              country_basis=CASE WHEN instrument.country_basis='ISSUER_DOMICILE' THEN instrument.country_basis
                ELSE coalesce(excluded.country_basis,instrument.country_basis) END,
              currency=coalesce(excluded.currency,instrument.currency),
              provider_pe=coalesce(excluded.provider_pe,instrument.provider_pe),
              provider_cap=coalesce(excluded.provider_cap,instrument.provider_cap),
              security_name=CASE WHEN excluded.security_name ~* '(preferred|preference|depositary shares|warrants?|subscription rights|debentures?)'
                THEN excluded.security_name ELSE coalesce(instrument.security_name,excluded.security_name) END,
              cik=CASE WHEN instrument.cik IS NULL THEN excluded.cik ELSE instrument.cik END,
              isin=coalesce(instrument.isin,excluded.isin),
              sector=coalesce(excluded.sector,instrument.sector),
              source_url=CASE WHEN excluded.observed_at >= instrument.observed_at THEN excluded.source_url
                ELSE instrument.source_url END,
              observed_at=greatest(excluded.observed_at,instrument.observed_at),
              active=true
        """, params)


__all__ = ["Database", "Jsonb", "normalize", "now", "upsert_instruments"]
