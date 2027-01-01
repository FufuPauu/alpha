from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json
import re
import sqlite3

from .db import Jsonb, upsert_instruments
from .market_data.models import symbol_key
from .portfolio.ledger import cents, tax_scenario


def _timestamp(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z","+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def _archive_item(db, item, checksum, kind, identifier, symbol, stamp):
    archive = db.settings.storage/"legacy"
    archive.mkdir(parents=True,exist_ok=True)
    target = archive/(identifier+item.suffix.lower())
    if not target.exists() or sha256(target.read_bytes()).hexdigest()!=checksum:
        temp = target.with_suffix(".partial")
        temp.write_bytes(item.read_bytes())
        if sha256(temp.read_bytes()).hexdigest()!=checksum:
            temp.unlink(missing_ok=True)
            raise ValueError(f"Archivo cambiado durante la importación: {item.name}")
        temp.replace(target)
    return (identifier,kind,symbol,stamp,target.name,checksum)


def legacy_book(path):
    path = path.resolve()
    if not path.is_file():
        raise ValueError("No se encontró el libro SQLite que se va a importar.")
    with sqlite3.connect(path.as_uri()+"?mode=ro",uri=True) as legacy:
        legacy.row_factory = sqlite3.Row
        legacy.execute("BEGIN")
        if legacy.execute("PRAGMA integrity_check").fetchone()[0]!="ok":
            raise ValueError("La base SQLite anterior no supera el control de integridad.")
        cash = int(legacy.execute("SELECT value FROM meta WHERE key='cash'").fetchone()[0])
        events = [dict(row)|{"payload":json.loads(row["payload"])}
                  for row in legacy.execute("SELECT * FROM events ORDER BY rowid")]
        lots = [dict(row) for row in legacy.execute("SELECT * FROM lots WHERE remaining>0 ORDER BY id")]
    proceeds, buys, gains = 0, 0, defaultdict(int)
    provisional, journal = set(), []
    for item in events:
        values = item["payload"]
        symbol = symbol_key(values["ticker"])
        amount = cents(Decimal(values["price_eur_exact"])*int(values["quantity"]))
        if item["kind"]=="BUY":
            buys += amount+int(values.get("fees_cents",0))
            if values.get("execution_policy")=="PROVISIONAL_PAPER_V1":
                provisional.add(values["analysis_id"])
        elif item["kind"]=="SELL":
            proceeds += amount-int(values.get("fees_cents",0))
            gains[item["at"][:4]] += max(0,int(values.get("realized_pnl_cents",0)))
        else:
            raise ValueError("Tipo de evento desconocido en el libro anterior.")
        journal.append((item["id"],_timestamp(item["at"]),item["kind"],symbol,amount,Jsonb(values)))
    initial = 2_500_000
    if initial-buys+proceeds!=cash:
        raise ValueError("Efectivo histórico sin reconciliar.")
    expected = defaultdict(int)
    for item in events:
        expected[item["payload"]["ticker"]] += int(item["payload"]["quantity"])*(1 if item["kind"]=="BUY" else -1)
    positions = defaultdict(int)
    for row in lots:
        positions[row["ticker"]] += row["remaining"]
    if {k:v for k,v in expected.items() if v}!=dict(positions):
        raise ValueError("Lotes históricos sin reconciliar.")
    reserve = tax_scenario(gains)
    return initial,cash,reserve,journal,lots,provisional


def legacy_lots(lots,provisional):
    return [
        (f"legacy:{row['id']}",row["ticker"],"SYMBOL:"+row["ticker"],row["remaining"],row["cost"],
         row["region"],row["style"],row["analysis"],row["analysis"] in provisional) for row in lots
    ]


def activate_managed(db,path,revision):
    if not re.fullmatch("[a-f0-9]{40}",revision):
        raise ValueError("Identificador del checkpoint Git no válido.")
    initial,cash,reserve,journal,lots,provisional = legacy_book(path)
    provenance = {"revision":revision,"sha256":sha256(path.read_bytes()).hexdigest(),
                  "cash_cents":cash,"reserve_cents":reserve,"positions":len(lots),"events":len(journal)}
    incoming = {row[0]:row[5].obj for row in journal}
    with db.transaction() as conn:
        account = conn.execute("SELECT * FROM paper_account WHERE id=1 FOR UPDATE").fetchone()
        if not account or account["imported_from"] not in {"legacy-cloud-copy","legacy-local"}:
            raise ValueError("No hay un libro anterior importado para transferir.")
        if account["write_authority"]:
            previous = conn.execute("SELECT value FROM app_config WHERE key='authority_checkpoint'").fetchone()
            if previous and previous["value"]==provenance and account["managed"]:
                return previous["value"]
            raise ValueError("Esta cartera ya tiene escritor con actividad propia.")
        existing = {row["id"]:row["payload"] for row in conn.execute("SELECT id,payload FROM paper_event")}
        if any(event not in incoming or incoming[event]!=payload for event,payload in existing.items()):
            raise ValueError("El diario local contiene movimientos ausentes o diferentes en el checkpoint.")
        if account["initial_cents"]!=initial:
            raise ValueError("El capital inicial del checkpoint no coincide.")
        with conn.cursor() as cursor:
            cursor.executemany("""
                INSERT INTO paper_event(id,at,kind,symbol,amount_cents,payload)
                VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(id) DO NOTHING
            """,journal)
            conn.execute("DELETE FROM paper_lot")
            cursor.executemany("INSERT INTO paper_lot VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)",legacy_lots(lots,provisional))
        counts = conn.execute("""
            SELECT (SELECT count(*) FROM paper_event) AS events,(SELECT count(*) FROM paper_lot) AS lots,
                   (SELECT coalesce(sum(cost_cents),0) FROM paper_lot) AS cost
        """).fetchone()
        if tuple(counts.values())!=(len(journal),len(lots),sum(row["cost"] for row in lots)):
            raise ValueError("El libro no coincide tras copiar el checkpoint.")
        conn.execute("""
            UPDATE paper_account SET cash_cents=%s,reserve_cents=%s,write_authority=true,managed=true,enabled=true
            WHERE id=1
        """,(cash,reserve))
        conn.execute("""
            INSERT INTO app_config(key,value) VALUES('authority_checkpoint',%s)
            ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=now()
        """,(Jsonb(provenance),))
    return provenance


def migrate(db, root):
    root = root.resolve()
    current = root/".cache"/"manager"
    initial,cash,reserve,journal,lots,provisional = legacy_book(current/"paper.sqlite")
    config = {}
    policy_path = current/"cloud_authority.json"
    if not policy_path.is_file():
        policy_path = current/"autonomy.json"
    if policy_path.is_file():
        config = json.loads(policy_path.read_text(encoding="utf-8"))
    request = config.get("research_request")
    autonomy = current/"autonomy.json"
    if not request and autonomy.is_file():
        request = json.loads(autonomy.read_text(encoding="utf-8")).get("research_request")
    import_id = "legacy-cloud-copy" if (current/"cloud_authority.json").is_file() else "legacy-local"
    statuses, observations = [], []
    for item in (root/".cache"/"terminal").glob("*.json"):
        if not re.fullmatch("[0-9a-f]{32}",item.stem):
            continue
        raw = item.read_bytes()
        checksum = sha256(raw).hexdigest()
        signature = item.with_suffix(".sha256")
        if not signature.is_file() or signature.read_text(encoding="ascii").strip()!=checksum:
            statuses.append(item.name)
            continue
        doc = json.loads(raw)
        result = doc.get("result") or {}
        observations.append(_archive_item(db,item,checksum,doc.get("kind","analysis"),item.stem,
                                          result.get("ticker") or result.get("symbol"),_timestamp(doc.get("created_at"))))
    for folder in (root/"reports",root/"results"):
        for item in folder.rglob("*"):
            if not item.is_file() or item.suffix.lower() not in {".xlsx",".pdf",".zip",".ggb"}:
                continue
            checksum = sha256(item.read_bytes()).hexdigest()
            ref = sha256(item.relative_to(root).as_posix().encode()).hexdigest()[:32]
            observations.append(_archive_item(db,item,checksum,"report:"+item.name,ref,None,
                                              datetime.fromtimestamp(item.stat().st_mtime,timezone.utc)))
    for item in (current/"cloud_runs.json",current/"autonomy.json",current/"research_visits.json"):
        if item.is_file():
            checksum = sha256(item.read_bytes()).hexdigest()
            ref = sha256(item.name.encode()).hexdigest()[:32]
            observations.append(_archive_item(db,item,checksum,"journal:"+item.name,ref,None,
                                              datetime.fromtimestamp(item.stat().st_mtime,timezone.utc)))
    inventory = current/"cloud_universe.json"
    listings = []
    if inventory.is_file():
        for item in json.loads(inventory.read_bytes()).get("items",[]):
            try:
                symbol = symbol_key(item["ticker"])
            except (ValueError,KeyError,AttributeError):
                continue
            stamp = _timestamp(item.get("as_of"))
            if stamp is None:
                continue
            country = item.get("country")
            listings.append(dict(symbol=symbol,name=item.get("name") or symbol,exchange=item.get("mic"),
                                 country=country,country_basis="LEGACY_DIRECTORY",
                                 currency=item.get("currency"),isin=item.get("isin"),sector=item.get("sector"),
                                 source_url="Archivo histórico de Finding Alphas",observed_at=stamp))
    with db.transaction() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(7412946203)")
        existing = conn.execute("SELECT imported_from FROM paper_account WHERE id=1").fetchone()
        if existing and existing["imported_from"]!=import_id:
            raise ValueError("Ya existe otra cuenta en esta base de datos.")
        if not existing:
            conn.execute("""INSERT INTO paper_account
                (id,initial_cents,cash_cents,reserve_cents,write_authority,enabled,imported_from)
                VALUES(1,%s,%s,%s,false,false,%s)""",
                         (initial,cash,reserve,import_id))
            with conn.cursor() as cursor:
                cursor.executemany("INSERT INTO paper_event(id,at,kind,symbol,amount_cents,payload) VALUES(%s,%s,%s,%s,%s,%s)",journal)
                cursor.executemany("INSERT INTO paper_lot VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)",legacy_lots(lots,provisional))
            if request and isinstance(request.get("filters"),dict):
                conn.execute("INSERT INTO app_config(key,value) VALUES('paper_filters',%s)",
                             (Jsonb(request["filters"]),))
        with conn.cursor() as cursor:
            cursor.executemany("""
                INSERT INTO legacy_analysis(id,kind,symbol,captured_at,relative_path,checksum)
                VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(id) DO NOTHING
            """,observations)
        upsert_instruments(conn,listings)
        verified = conn.execute("""
            SELECT cash_cents,reserve_cents,(SELECT count(*) FROM paper_lot) AS lots,
                   (SELECT coalesce(sum(cost_cents),0) FROM paper_lot) AS cost,
                   (SELECT count(*) FROM paper_event) AS events FROM paper_account WHERE id=1
        """).fetchone()
        if not existing and tuple(verified.values())!=(cash,reserve,len(lots),sum(row["cost"] for row in lots),len(journal)):
            raise ValueError("La cartera nueva difiere del libro de origen.")
    return dict(account=import_id,**verified,archives=len(observations),invalid_archives=statuses,
                historical_listings=len(listings))
