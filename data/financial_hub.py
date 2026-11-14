"""Read structured snapshots embedded in financial-hub.es public HTML.

This is a public-page adapter, not an official API. No authentication, private
endpoints, scripts, credentials or client code are executed or reused.
"""
from datetime import datetime, timezone
from hashlib import sha256
from html.parser import HTMLParser
import json
import math
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit, parse_qs, urlencode
import requests

BASE = "https://financial-hub.es"


class _Scripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts, self._parts, self._inside = [], [], False

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self._inside, self._parts = True, []

    def handle_data(self, data):
        if self._inside:
            self._parts.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self._inside:
            self.scripts.append("".join(self._parts))
            self._inside = False


def public_records(html):
    if len(html) > 8_000_000:
        raise ValueError("Página Financial Hub demasiado grande")
    parser = _Scripts()
    parser.feed(html)
    chunks = []
    decoder = json.JSONDecoder()
    for script in parser.scripts:
        for match in re.finditer(r"self\.__next_f\.push\(", script):
            try:
                value, _ = decoder.raw_decode(script[match.end():])
                if isinstance(value, list) and len(value) > 1 and value[0] == 1 and isinstance(value[1], str):
                    chunks.append(value[1])
            except ValueError:
                continue
    records = {}
    for line in "".join(chunks).splitlines():
        name, sep, value = line.partition(":")
        if sep and value[:1] in {"{", "["}:
            try:
                records[name] = json.loads(value)
            except ValueError:
                continue
    return records


def objects(value, depth=0):
    if depth > 24:
        return
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from objects(child, depth+1)
    elif isinstance(value, list):
        for child in value:
            yield from objects(child, depth+1)
    elif isinstance(value, str) and value[:1] in {"{", "["}:
        try:
            yield from objects(json.loads(value), depth+1)
        except ValueError:
            pass


def allowed_url(url):
    part = urlsplit(url if url.startswith("https://") else BASE+url)
    if part.scheme != "https" or part.netloc != "financial-hub.es" or part.fragment:
        raise ValueError("Usa una página pública de https://financial-hub.es")
    if part.path not in {"/", "/screener"} and not re.fullmatch(r"/stock/[A-Z]{2}[A-Z0-9]{9}\d", part.path):
        raise ValueError("Se admite portada, screener o ficha /stock/ISIN")
    query = parse_qs(part.query)
    if any(k != "listingId" for k in query) or any(len(v) != 1 or not v[0].isdigit() for v in query.values()):
        raise ValueError("Solo se admite listingId numérico")
    return BASE+part.path+("?"+urlencode({k:v[0] for k,v in query.items()}) if query else "")


def number(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (ValueError, TypeError):
        return None


class FinancialHubClient:
    def __init__(self, cache_dir=".cache/financial_hub", session=None):
        self.cache_dir = Path(cache_dir)
        self.session = session or requests.Session()

    def page(self, url=BASE+"/", *, refresh=False):
        url = allowed_url(url)
        now = datetime.now(timezone.utc)
        path = self.cache_dir/(sha256(url.encode()).hexdigest()+".json")
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
            age = (now-datetime.fromisoformat(cached["retrieved_at"])).total_seconds()
            if not refresh and 0 <= age < 300:
                return dict(cached, cache_hit=True)
        except (OSError, ValueError, KeyError, TypeError):
            pass
        try:
            response = self.session.get(url, timeout=(4, 15), allow_redirects=False,
                                        headers={"User-Agent": "FindingAlphas/1.0 public market research", "Accept": "text/html"})
            if response.status_code != 200:
                return dict(status="UNAVAILABLE", source=url, reason="HTTP "+str(response.status_code))
            records = public_records(response.content.decode("utf-8"))
            if not records:
                return dict(status="SCHEMA_CHANGED", source=url, reason="No se reconoce el snapshot público; no se rellenan datos ficticios")
            record = dict(status="OK", source=url, retrieved_at=now.isoformat(), records=records, cache_hit=False)
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.cache_dir, suffix=".tmp", delete=False) as tmp:
                json.dump(record, tmp, allow_nan=False)
                temporary = Path(tmp.name)
            temporary.replace(path)
            return record
        except (requests.RequestException, ValueError, OSError, UnicodeError):
            return dict(status="UNAVAILABLE", source=url, reason="No se pudo leer el snapshot público")

    def home(self, *, refresh=False):
        page = self.page(refresh=refresh)
        if page["status"] != "OK":
            return page
        records = page["records"]
        all_objects = list(objects(records))
        props = next((v for v in all_objects if isinstance(v.get("parts"), dict) and "markets" in v["parts"]), {})
        def resolve(value):
            return records.get(value[2:], {}) if isinstance(value, str) and value.startswith("$@") else value
        parts = {k: resolve(v) for k,v in props.get("parts", {}).items()}
        markets = parts.get("markets") or next((v for v in all_objects if isinstance(v.get("indices"), list)), {})
        if not isinstance(markets, dict):
            markets = {}
        rows = []
        for region in ("es", "us"):
            part = parts.get(region, {})
            if not isinstance(part, dict):
                continue
            seen = set()
            for value in objects(part):
                if value.get("isin") and value.get("href") and value.get("tk"):
                    key = value.get("lid")
                    if key in seen:
                        continue
                    seen.add(key)
                    rows.append(dict(region=region.upper(), name=value.get("n"), ticker=value["tk"], isin=value["isin"],
                        currency=value.get("cur"), price=number(value.get("p")), change_pct=number(value.get("chg")),
                        weekly_return=number(value.get("r1w")), volume=number(value.get("vol")), market_cap_eur=number(value.get("capEur")),
                        date=value.get("date"), source=BASE+value["href"]))
        indices = [v for v in markets.get("indices", []) if isinstance(v, dict) and number(v.get("p")) is not None]
        return dict(status="OK" if indices or rows else "SCHEMA_CHANGED", source=page["source"], retrieved_at=page["retrieved_at"],
                    indices=indices, stocks=rows, agenda=parts.get("agenda", {}), generated_at=markets.get("generatedAt"),
                    note="Snapshot de páginas públicas Financial Hub. Universo parcial de portada; no es su screener completo ni un feed garantizado.")

    def stock(self, url, *, refresh=False):
        url = allowed_url(url)
        if "/stock/" not in url:
            raise ValueError("Se requiere una ficha /stock/ISIN")
        page = self.page(url, refresh=refresh)
        if page["status"] != "OK":
            return page
        view = next((v for v in objects(page["records"]) if isinstance(v.get("identity"), dict) and isinstance(v.get("quote"), dict)), None)
        if not view:
            return dict(status="SCHEMA_CHANGED", source=url, reason="La ficha no contiene identity/quote reconocibles")
        identity, quote = view["identity"], view["quote"]
        price = number(quote.get("price"))
        if price is None or price <= 0 or not identity.get("currency") or identity.get("isin") != urlsplit(url).path.rsplit("/",1)[1]:
            return dict(status="INVALID_DATA", source=url, reason="Identidad, moneda o precio no válidos")
        listing = next((v for v in view.get("listings", []) if v.get("listingId") == identity.get("listingId")), {})
        return dict(status="OK", source=url, retrieved_at=page["retrieved_at"], identity=identity,
            price=price, currency=identity["currency"], quote_time=quote.get("asOf"), listing=listing,
            change_pct=number(quote.get("changePct")), valuation_ratios=view.get("valuationRatios", {}),
            returns=view.get("returns", {}), key_stats=view.get("keyStats", {}), classification=view.get("classification", {}),
            note="Datos de página pública. Los ratios/retornos tienen sus propias fechas y no se mezclan con las cuentas del DCF.")


def compare_snapshot(yahoo, hub, ticker, *, now=None):
    row = dict(metric="market_price", source=hub.get("source"), yahoo=yahoo.get("price"), financial_hub=hub.get("price"), status="NOT_COMPARABLE")
    if hub.get("status") != "OK":
        return dict(row, reason=hub.get("reason", "Fuente no disponible"))
    identity = hub["identity"]
    # Suffix aliases identify a listing; an ADR and an ordinary share must not
    # be equated merely because their names look similar.
    suffix=ticker.upper().rsplit(".",1)[-1]
    symbols = {ticker.upper()}
    if suffix in {"MC","PA","L","DE","MI","AS","SW","TO"}:
        symbols.add(ticker.upper().rsplit(".",1)[0])
    if "-" in ticker:
        symbols.add(ticker.upper().replace("-","."))
    if identity.get("symbol") not in symbols or hub["currency"] != yahoo.get("currency"):
        return dict(row, reason="Ticker/listing o moneda distintos")
    exchange=yahoo.get("quote_metadata",{}).get("exchange")
    expected_mic = "XMAD" if ticker.upper().endswith(".MC") else {"NMS":"XNAS","NGM":"XNAS","NCM":"XNAS","NASDAQ":"XNAS","NYQ":"XNYS","NYSE":"XNYS","ASE":"XASE","MCE":"XMAD","LSE":"XLON","GER":"XETR","PAR":"XPAR"}.get(str(exchange).upper())
    if expected_mic is None or hub.get("listing", {}).get("mic") != expected_mic:
        return dict(row, reason="Mercado no coincide con el ticker Yahoo")
    if number(yahoo.get("price")) is None or yahoo["price"]<=0:
        return dict(row,reason="Precio Yahoo no válido")
    try:
        ht = datetime.fromisoformat(hub["quote_time"].replace("Z", "+00:00"))
        yt = datetime.fromtimestamp(yahoo["quote_metadata"]["quote_time"], timezone.utc)
        if ht.tzinfo is None:
            raise ValueError("Timezone missing")
    except (ValueError, KeyError, TypeError, OSError):
        return dict(row, reason="Falta timestamp verificable")
    now = now or datetime.now(timezone.utc)
    row.update(yahoo_quote_time=yt.isoformat(), financial_hub_quote_time=ht.isoformat())
    if min((now-ht).total_seconds(), (now-yt).total_seconds()) < -60 or max((now-ht).total_seconds(), (now-yt).total_seconds()) > 900 or abs((ht-yt).total_seconds()) > 300:
        return dict(row, reason="Fechas antiguas, futuras o separadas más de cinco minutos")
    gap = abs(yahoo["price"]-hub["price"])/yahoo["price"]
    return dict(row, relative_gap=gap, status="PASS" if gap <= .01 else "REVIEW", reason="Umbral operativo 1%; no prueba cuál es correcto ni que los proveedores subyacentes sean independientes")
