from finding_alphas.adapters.http import SourceError
from finding_alphas.adapters.providers import ISIN_SHAPE, LEI_SHAPE, YAHOO_REGIONS
from finding_alphas.db import Jsonb, normalize, upsert_instruments


MARKET_DEPTH_FACTOR = 10
REGIONAL_PAGE_BUDGET = 5 * MARKET_DEPTH_FACTOR
PROBE_REGIONS = ("es","de","gb","us","jp","in","au","ca","hk","br","fr","ch","se","tw","kr","mx")


def store_catalog_quotes(conn, rows: list[dict]) -> int:
    """Write current observations and retain the newer value during retries or overlapping pages."""
    quotes = [row["screen_quote"] for row in rows if row.get("screen_quote")]
    with conn.cursor() as cursor:
        cursor.executemany("""
            INSERT INTO catalog_quote(symbol,price,currency,observed_at,retrieved_at,source)
            VALUES (%s,%s,%s,%s,%s,%s)
            ON CONFLICT(symbol) DO UPDATE SET price=excluded.price,currency=excluded.currency,
                observed_at=excluded.observed_at,retrieved_at=excluded.retrieved_at,source=excluded.source
            WHERE (excluded.observed_at,excluded.retrieved_at) >= (catalog_quote.observed_at,catalog_quote.retrieved_at)
        """, [(q.symbol,q.price,q.currency,q.observed_at,q.retrieved_at,q.source) for q in quotes])
    return len(quotes)


class Universe:
    def __init__(self, db, providers):
        self.db = db
        self.providers = providers

    def listings(self, query="", country=None, limit=50, offset=0):
        query = query.strip()
        normalized = normalize(query)
        conditions = ["active"]
        if not self.db.settings.offline_replay:
            conditions.append("source_url = 'https://mcp.financial-hub.es/mcp'")
        values = []
        if country:
            conditions.append("country=%s")
            values.append(country)
        if query and not normalized:
            conditions.append("(symbol ILIKE %s OR name ILIKE %s)")
            values.extend(["%"+query+"%"]*2)
        if normalized:
            terms = normalized.split()
            tokens = "("+" AND ".join("search_key LIKE %s" for _ in terms)+")"
            conditions.append(f"(symbol=%s OR {tokens} OR (%s AND search_key %% %s))")
            values.extend((query.upper(),*(f"%{term}%" for term in terms),len(normalized)>=4,normalized))
        where = " AND ".join(conditions)
        order, order_values = "last_researched_at DESC NULLS LAST, provider_cap DESC NULLS LAST, symbol", []
        if query:
            order = """
                CASE WHEN symbol=%s THEN 0 WHEN search_key LIKE %s THEN 1 ELSE 2 END,
                similarity(search_key,%s) DESC, symbol
            """
            order_values = [query.upper(), normalized+"%", normalized]
        rows = self.db.all(f"""
            SELECT symbol,name,exchange,country,country_basis,currency,isin,cik,sector,
                   source_url,observed_at,last_researched_at,provider_pe
            FROM instrument WHERE {where} ORDER BY {order} LIMIT %s OFFSET %s
        """, (*values,*order_values,limit+1,offset))
        exact = [item for item in rows if query and query.upper() in {item["symbol"],str(item["isin"] or "").upper(),
                 item["symbol"].removeprefix("LEI.") if item["symbol"].startswith("LEI.") else item["symbol"]}]
        if not exact and normalized and len(normalized)>3:
            exact = [item for item in rows if normalize(item["name"])==normalized]
        return {"items":rows[:limit],"next_offset":offset+limit if len(rows)>limit else None,
                "exact_symbol":exact[0]["symbol"] if len(exact)==1 else None}

    def refresh(self, payload):
        source = payload["source"]
        if source == "nasdaq":
            rows = self.providers.nasdaq(payload.get("other",False))
        elif source == "sec":
            rows = self.providers.edgar_directory()
        elif source == "search":
            query = payload["q"]
            upper = query.upper()
            if LEI_SHAPE.fullmatch(upper.removeprefix("LEI.")):
                rows = self.providers.legal_entities(query)
            elif ISIN_SHAPE.fullmatch(upper):
                rows = self.providers.search(query)
            else:
                rows, errors = [], []
                for provider in (self.providers.search, self.providers.legal_entities):
                    try:
                        rows.extend(provider(query))
                    except SourceError as exc:
                        errors.append(exc)
                if errors and not rows:
                    raise errors[0]
        elif source == "gleif":
            value = self.providers.legal_coverage()
            self.db.execute("""
                INSERT INTO app_config(key,value) VALUES('coverage:GLEIF',%s) ON CONFLICT(key)
                DO UPDATE SET value=excluded.value,updated_at=now()
            """,(Jsonb(value),))
            return value
        elif source == "yahoo":
            return self._country(payload["country"],payload.get("ascending",False))
        else:
            raise ValueError("Fuente de universo desconocida.")
        with self.db.transaction() as conn:
            upsert_instruments(conn, rows)
        return {"source":source,"rows":len(rows)}

    def _country(self,country,ascending):
        key = f"YAHOO:{country}:{int(ascending)}"
        previous = self.db.one("SELECT next_cursor FROM source_cursor WHERE scope=%s", (key,))
        offset = int(previous["next_cursor"] or 0) if previous else 0
        rows,next_offset,total = self.providers.screen(country,offset,ascending)
        with self.db.transaction() as conn:
            upsert_instruments(conn,rows)
            quotes = store_catalog_quotes(conn,rows)
            conn.execute("""
                INSERT INTO source_cursor(scope,next_cursor) VALUES(%s,%s) ON CONFLICT(scope)
                DO UPDATE SET next_cursor=excluded.next_cursor,updated_at=now()
            """, (key,str(next_offset)))
            count = conn.execute("SELECT count(*) AS n FROM instrument WHERE active AND country=%s AND symbol NOT LIKE 'LEI.%%'",
                                 (country.upper(),)).fetchone()["n"]
            conn.execute("""
                INSERT INTO app_config(key,value) VALUES(%s,%s) ON CONFLICT(key)
                DO UPDATE SET value=excluded.value,updated_at=now()
            """, ("coverage:"+key,Jsonb({"country":country.upper(),"rows":len(rows),
                  "provider_total":total,"offset":offset,"next_offset":next_offset,"indexed":count,"dated_quotes":quotes,
                  "complete_provider_pass": bool(not next_offset and total>0)})))
        return {"country":country.upper(),"rows":len(rows),"provider_total":total,"next_offset":next_offset,"dated_quotes":quotes}

    def depth_counts(self) -> dict:
        """Count distinct active ticker records with a positive quote dated within seven days."""
        return self.db.one("""
            WITH recent AS (
                SELECT symbol FROM catalog_quote WHERE observed_at BETWEEN now()-interval '7 days' AND now()+interval '90 seconds'
                UNION
                SELECT symbol FROM analysis WHERE as_of>=now()-interval '7 days'
                    AND CASE WHEN snapshot->'quote'->>'price' ~ '^[0-9]+([.][0-9]+)?$'
                        THEN (snapshot->'quote'->>'price')::numeric>0 ELSE false END
                    AND (snapshot->'quote'->>'observed_at')::timestamptz BETWEEN now()-interval '7 days' AND now()+interval '90 seconds'
            )
            SELECT count(*) FILTER(WHERE i.symbol NOT LIKE 'LEI.%') AS listings,
                   count(*) FILTER(WHERE i.symbol LIKE 'LEI.%') AS legal_records_local,
                   count(DISTINCT i.country) FILTER(WHERE i.symbol NOT LIKE 'LEI.%') AS markets,
                   count(recent.symbol) AS dated_quotes
            FROM instrument i LEFT JOIN recent USING(symbol) WHERE i.active
        """)

    def depth(self) -> dict:
        """Expose the measured market coverage, frozen baseline and external registry counts."""
        counts = self.depth_counts()
        config = {r["key"]:r["value"] for r in self.db.all("""
            SELECT key,value FROM app_config WHERE key IN ('market_depth_baseline','coverage:GLEIF')
        """)}
        base = config.get("market_depth_baseline",{})
        return counts | {"baseline":base,"dated_quote_target":base["dated_quotes"]*MARKET_DEPTH_FACTOR if base else None,
                         "registry":config.get("coverage:GLEIF"),"regional_page_budget":REGIONAL_PAGE_BUDGET,
                         "regional_coverage_factor":MARKET_DEPTH_FACTOR,"available_regions":len(YAHOO_REGIONS)}

    def sync_depth(self, max_pages: int) -> dict:
        """Run a bounded, read-from-provider catalog bootstrap without enqueuing portfolio actions."""
        before = self.depth_counts()
        self.db.execute("INSERT INTO app_config(key,value) VALUES('market_depth_baseline',%s) ON CONFLICT DO NOTHING",
                        (Jsonb(before),))
        errors, pages = [], []
        try:
            self.refresh({"source":"gleif"})
        except SourceError as exc:
            errors.append(str(exc))
        for index in range(max_pages):
            code = PROBE_REGIONS[index % len(PROBE_REGIONS)]
            try:
                pages.append(self._country(code, True))
            except SourceError as exc:
                errors.append(str(exc))
                if exc.retry_after:
                    break
        return {"depth":self.depth(),"pages":pages,"source_errors":errors}
