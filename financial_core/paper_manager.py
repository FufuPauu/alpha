"""EUR paper ledger, FIFO lots, idempotent orders and conservative annual tax reserve.

No broker connector, no real-money orders, no assertion of tax filing completeness.
"""
from decimal import Decimal,ROUND_HALF_UP
import hashlib,json,sqlite3
from pathlib import Path
from datetime import datetime,timezone

TAX_SOURCE='https://sede.agenciatributaria.gob.es/static_files/Sede/Actualidad/Novedades/2024/BOLINFORM_Ley72024.pdf'
REGIONS={'EUROPE':.60,'USA':.30,'EMERGING':.10}
STYLES={'VALUE':.60,'LARGE':.20,'SMALL_MID':.20}

def money(value):
    d=Decimal(str(value))
    if not d.is_finite() or abs(d)>Decimal('1000000000000'):raise ValueError('Importe no finito o fuera del rango de simulación')
    return int((d*100).quantize(Decimal('1'),rounding=ROUND_HALF_UP))

def savings_tax_cents(base):
    """Scenario scale in cents; no loss offsets, personal allowance or foreign credits."""
    base=max(0,int(base));tax=Decimal(0);previous=0
    for upper,rate in [(600000,'.19'),(5000000,'.21'),(20000000,'.23'),(30000000,'.27'),(None,'.30')]:
        amount=max(0,base-previous) if upper is None else max(0,min(base,upper)-previous)
        tax+=Decimal(amount)*Decimal(rate)
        if upper is None or base<=upper:break
        previous=upper
    return int(tax.quantize(Decimal('1'),rounding=ROUND_HALF_UP))

class PaperManager:
    def __init__(self,path='.cache/manager/paper.sqlite'):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY,kind TEXT,at TEXT,payload TEXT);
            CREATE TABLE IF NOT EXISTS lots(id INTEGER PRIMARY KEY,ticker TEXT,remaining INTEGER,cost INTEGER,region TEXT,style TEXT,analysis TEXT);
            CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value INTEGER);''')
            db.execute("INSERT OR IGNORE INTO meta VALUES('cash',2500000)")
    def connect(self):
        db=sqlite3.connect(self.path,timeout=20);db.row_factory=sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON');return db
    def state(self,db=None):
        if db is None:
            with self.connect() as conn:return self.state(conn)
        events=[dict(row) for row in db.execute('SELECT * FROM events ORDER BY rowid')]
        for row in events:row['payload']=json.loads(row['payload'])
        lots=[dict(row) for row in db.execute('SELECT * FROM lots WHERE remaining>0')]
        purchases={row['payload']['analysis_id']:row['payload'] for row in events if row['kind']=='BUY'}
        for lot in lots:
            entry=purchases.get(lot['analysis'],{})
            lot['execution_policy']=entry.get('execution_policy','VALIDATED')
            lot['unverified_risks']=entry.get('checks',{}).get('qualitative',{}).get('gaps',[])
        year=datetime.now(timezone.utc).year
        # Do not release reserves for losses until wash-sale eligibility and the
        # full tax return are reviewed. Keep previous-year reserves segregated.
        taxable={}
        for event in events:
            if event['kind']=='SELL':
                y=event['at'][:4];taxable[y]=taxable.get(y,0)+max(0,event['payload']['realized_pnl_cents'])
        reserve=sum(savings_tax_cents(v) for v in taxable.values())
        cash=db.execute("SELECT value FROM meta WHERE key='cash'").fetchone()[0]
        pnl=sum(e['payload'].get('realized_pnl_cents',0) for e in events)
        return dict(mode='PAPER_ONLY',initial_capital_eur=25000,cash_eur=cash/100,tax_reserve_eur=reserve/100,
            available_eur=max(0,cash-reserve)/100,realized_pnl_eur=pnl/100,lots=lots,events=events,
            regions=REGIONS,styles=STYLES,tax_year=year,tax_source=TAX_SOURCE,
            tax_definition='Reserva estimada por ganancias positivas realizadas, sin compensar pérdidas. No es retención practicada ni liquidación IRPF. No incluye dividendos, otras rentas, créditos extranjeros ni reglas de recompra; reserva de años anteriores sigue segregada.',
            review_definition='El diario conserva tesis, controles y P&L. No reentrena un modelo ni acredita aprendizaje causal por acertar una operación.')
    def trade(self,*,request_id,side,ticker,quantity,price_eur,fees_eur=0,region,style,analysis_id,thesis,checks,execution_policy='VALIDATED'):
        if side not in {'BUY','SELL'} or region not in REGIONS or style not in STYLES:raise ValueError('Clasificación o lado no válido')
        if not isinstance(quantity,int) or isinstance(quantity,bool) or quantity<=0:raise ValueError('Cantidad entera positiva')
        if not request_id or len(request_id)>120 or not thesis.strip() or not analysis_id:raise ValueError('Identificador, análisis y tesis obligatorios')
        if execution_policy not in {'VALIDATED','PROVISIONAL_PAPER_V1'}:raise ValueError('Unknown paper execution policy')
        provisional=execution_policy=='PROVISIONAL_PAPER_V1'
        if provisional:
            if side!='BUY' or set(checks)!={'quantitative','qualitative'}:raise ValueError('Provisional policy requires explicit quantitative and qualitative records')
            if checks['quantitative'].get('status')!='PASS' or checks['qualitative'].get('status')!='PENDING' or not checks['qualitative'].get('gaps'):raise ValueError('Provisional risks must remain pending and visible')
        elif set(checks)!={'macro','micro','company','sector','theme','news'} or any(not isinstance(v,dict) or v.get('status')!='PASS' or not v.get('source') or not v.get('date') for v in checks.values()):raise ValueError('Faltan seis validaciones con estado, fuente y fecha')
        now=datetime.now(timezone.utc)
        for row in checks.values():
            try:date=datetime.fromisoformat(str(row['date']).replace('Z','+00:00'))
            except (ValueError,TypeError):raise ValueError('Fecha de evidencia inválida')
            if date.tzinfo is None or not 0<=(now-date).total_seconds()<=7*86400:raise ValueError('Evidencia futura, antigua o sin zona horaria')
        price,fee=Decimal(str(price_eur)),money(fees_eur)
        if not price.is_finite() or price<=0 or fee<0:raise ValueError('Precio positivo y comisiones no negativas')
        # Round the cash settlement once, not every unit price. Sub-cent shares
        # and EUR FX conversions otherwise create a systematic P&L error.
        total=money(price*quantity)
        payload=dict(ticker=ticker.upper(),quantity=quantity,price_eur_exact=str(price),fees_cents=fee,region=region,style=style,analysis_id=analysis_id,thesis=thesis,checks=checks,side=side)
        if provisional:payload['execution_policy']=execution_policy
        fingerprint=hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            prior=db.execute('SELECT payload FROM events WHERE id=?',(request_id,)).fetchone()
            if prior:
                if json.loads(prior[0])['fingerprint']!=fingerprint:raise ValueError('Identificador reutilizado con una orden distinta')
                return self.state(db)
            state=self.state(db);cash=money(state['cash_eur'])
            classifications=db.execute('SELECT region,style FROM lots WHERE ticker=?',(payload['ticker'],)).fetchall()
            if side=='BUY' and any(r['region']!=region or r['style']!=style for r in classifications):raise ValueError('No se puede reclasificar el mismo activo para eludir límites; requiere una revisión explícita')
            if side=='BUY':
                if total+fee>money(state['available_eur']):raise ValueError('Efectivo insuficiente después de reserva fiscal')
                existing=[dict(r) for r in db.execute('SELECT * FROM lots WHERE remaining>0')]
                # Conservative acquisition-cost policy, not an unobserved live NAV.
                capital=cash+sum(r['cost'] for r in existing)
                if provisional:
                    ticker_cost=sum(r['cost'] for r in existing if r['ticker']==payload['ticker'])
                    if ticker_cost+total+fee>capital*.02+1:raise ValueError('Provisional ticker cap: 2% of book capital')
                    prior_ids={json.loads(r['payload'])['analysis_id'] for r in db.execute("SELECT payload FROM events WHERE kind='BUY'") if json.loads(r['payload']).get('execution_policy')=='PROVISIONAL_PAPER_V1'}
                    provisional_cost=sum(r['cost'] for r in existing if r['analysis'] in prior_ids)
                    if total+fee>min(50000,capital*.02)+1:raise ValueError('Provisional entry limit: 500 EUR and 2% of book capital')
                    if provisional_cost+total+fee>capital*.20+1:raise ValueError('Provisional aggregate limit: 20% of book capital')
                    if money(state['available_eur'])-total-fee<capital*.10:raise ValueError('Provisional policy retains 10% available cash after tax reserve')
                limits=[('ticker',payload['ticker'],.10),('region',region,REGIONS[region]),('style',style,STYLES[style])]
                for key,value,limit in limits:
                    exposure=sum(r['cost'] for r in existing if r[key]==value)
                    if exposure+total+fee>capital*limit+1:raise ValueError('Límite de exposición de adquisición: '+key)
                db.execute('INSERT INTO lots(ticker,remaining,cost,region,style,analysis) VALUES(?,?,?,?,?,?)',(payload['ticker'],quantity,total+fee,region,style,analysis_id))
                cash-=total+fee
            else:
                lots=[dict(r) for r in db.execute('SELECT * FROM lots WHERE ticker=? AND remaining>0 ORDER BY id',(payload['ticker'],))]
                if sum(r['remaining'] for r in lots)<quantity:raise ValueError('No se permite venta en corto')
                remaining=quantity;basis=0
                for lot in lots:
                    take=min(remaining,lot['remaining']);allocated=lot['cost'] if take==lot['remaining'] else int((Decimal(lot['cost'])*take/lot['remaining']).quantize(Decimal(1),rounding=ROUND_HALF_UP))
                    basis+=allocated;remaining-=take
                    db.execute('UPDATE lots SET remaining=?,cost=? WHERE id=?',(lot['remaining']-take,lot['cost']-allocated,lot['id']))
                    if not remaining:break
                if total<fee:raise ValueError('Comisiones superan el importe de venta')
                cash+=total-fee;payload['realized_pnl_cents']=total-fee-basis;payload['cost_basis_cents']=basis
            payload['fingerprint']=fingerprint
            db.execute("UPDATE meta SET value=? WHERE key='cash'",(cash,))
            db.execute('INSERT INTO events VALUES(?,?,?,?)',(request_id,side,now.isoformat(),json.dumps(payload,sort_keys=True)))
            return self.state(db)
