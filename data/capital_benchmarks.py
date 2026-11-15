"""Dated public industry/credit contrasts, never issuer credit ratings."""
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
import json
import math
import re
import time
import requests
from data.equity_premium import Table

BASE = 'https://pages.stern.nyu.edu/adamodar/New_Home_Page/datafile/'
SOURCES = {'sector': BASE+'BetasGlobal.html', 'credit': BASE+'ratings.html'}
LOCK = Lock()
# Explicit industry correspondence: unsupported classifications stay unmatched.
INDUSTRIES = {'semiconductors': 'Semiconductor', 'biotechnology': 'Drugs (Biotechnology)',
    'drug manufacturers - general': 'Drugs (Pharmaceutical)', 'aerospace & defense': 'Aerospace/Defense',
    'auto manufacturers': 'Auto & Truck', 'apparel retail': 'Retail (Special Lines)',
    'software - application': 'Software (System & Application)',
    'software - infrastructure': 'Software (System & Application)'}
INDUSTRIES.update({
    'specialty chemicals':'Chemical (Specialty)', 'chemicals':'Chemical (Basic)',
    'steel':'Steel', 'gold':'Precious Metals', 'silver':'Precious Metals',
    'copper':'Metals & Mining', 'other industrial metals & mining':'Metals & Mining',
    'oil & gas integrated':'Oil/Gas (Integrated)', 'oil & gas e&p':'Oil/Gas (Production and Exploration)',
    'oil & gas equipment & services':'Oilfield Svcs/Equip.',
    'medical devices':'Healthcare Products', 'medical instruments & supplies':'Healthcare Products',
    'medical care facilities':'Hospitals/Healthcare Facilities',
    'restaurants':'Restaurant/Dining', 'tobacco':'Tobacco',
    'beverages - non-alcoholic':'Beverage (Soft)', 'beverages - brewers':'Beverage (Alcoholic)',
    'beverages - wineries & distilleries':'Beverage (Alcoholic)',
    'packaged foods':'Food Processing', 'food distribution':'Food Wholesalers',
    'grocery stores':'Retail (Grocery and Food)', 'home improvement retail':'Retail (Building Supply)',
    'discount stores':'Retail (General)', 'specialty retail':'Retail (Special Lines)',
    'railroads':'Transportation (Railroads)', 'trucking':'Trucking', 'airlines':'Air Transport',
    'semiconductor equipment & materials':'Semiconductor Equip',
    'information technology services':'Computer Services', 'computer hardware':'Computers/Peripherals',
    'telecom services':'Telecom. Services', 'communication equipment':'Telecom. Equipment',
    'utilities - regulated electric':'Power', 'utilities - diversified':'Utility (General)',
    'utilities - regulated water':'Utility (Water)', 'utilities - renewable':'Green & Renewable Energy',
    'residential construction':'Homebuilding', 'engineering & construction':'Engineering/Construction',
    'building materials':'Building Materials', 'waste management':'Environmental & Waste Services',
    'farm products':'Farming/Agriculture',
    'household & personal products':'Household Products', 'apparel manufacturing':'Apparel',
    'footwear & accessories':'Shoe', 'auto parts':'Auto Parts',
})


def parse_table(html, kind):
    plain = ' '.join(re.sub('<[^>]+>', ' ', html).split())
    match = re.search(r'Data used is as of\s+([A-Za-z]+\s+\d{4})', plain, re.I)
    if not match:
        raise ValueError('Benchmark publication month missing')
    date = datetime.strptime(match[1], '%B %Y').date()
    if not 0 <= (datetime.now(timezone.utc).date()-date).days <= 550:
        raise ValueError('Benchmark date is future or stale')
    parser = Table(); parser.feed(html)
    rows = []
    if kind == 'sector':
        if not any(len(r)>5 and r[0]=='Industry Name' and r[5]=='Unlevered beta' for r in parser.rows):
            raise ValueError('Industry benchmark headings changed')
        for r in parser.rows:
            try:
                n, beta = int(r[1].replace(',', '')), float(r[5])
                if n > 0 and math.isfinite(beta) and 0 <= beta <= 5:
                    rows.append(dict(industry=r[0], firms=n, beta_unlevered=beta))
            except (ValueError, IndexError):
                continue
    elif kind == 'credit':
        if 'For large non-financial service firms' not in plain:
            raise ValueError('Credit benchmark scope changed')
        for r in parser.rows:
            try:
                low, high, spread = float(r[0]), float(r[1]), float(r[3].replace('%', ''))/100
                if '%' in r[3] and low < high and 0 <= spread < 1:
                    rows.append(dict(lower=low, upper=high, rating=r[2], spread=spread))
            except (ValueError, IndexError):
                continue
        if len(rows) != 15 or any(a['upper'] >= b['lower'] for a,b in zip(rows,rows[1:])):
            raise ValueError('Credit benchmark bands changed')
    else:
        raise ValueError('Unknown benchmark')
    if not rows:
        raise ValueError('Empty benchmark')
    return dict(source=SOURCES[kind], publication_date=date.isoformat(), date_precision='month',
                source_sha256=sha256(html.encode()).hexdigest(), rows=rows)


def load_table(kind, refresh=False):
    path = Path('.cache/public')/('capital_'+kind+'.json')
    with LOCK:
        if not refresh:
            try:
                saved = json.loads(path.read_text(encoding='utf8'))
                age = (datetime.now(timezone.utc).date()-datetime.fromisoformat(saved['publication_date']).date()).days
                if 0 <= time.time()-path.stat().st_mtime < 86400 and 0 <= age <= 550 and saved['source']==SOURCES[kind]:
                    return saved
            except (OSError, ValueError, KeyError):
                pass
        response = requests.get(SOURCES[kind], timeout=(3, 12)); response.raise_for_status()
        if len(response.content)>3_000_000:
            raise ValueError('Benchmark response too large')
        data = parse_table(response.text, kind)
        data['retrieved_at'] = datetime.now(timezone.utc).isoformat()
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode='w', encoding='utf8', dir=path.parent, delete=False, suffix='.tmp') as stream:
            json.dump(data, stream); temporary = Path(stream.name)
        temporary.replace(path)
        return data


def capital_contrasts(model, data, refresh=False):
    """All contrasts remain separate from analyst/vendor beta and marginal Kd."""
    result = {}
    industry = data.get('company_profile', {}).get('industry') or data.get('industry')
    mapped = INDUSTRIES.get(str(industry).casefold())
    country=str(data.get('issuer_country_code') or data.get('company_profile',{}).get('country') or '').casefold()
    for kind in ('sector', 'credit'):
        nonfinancial = model.model_type.value=='general' and data.get('fundamentals',{}).get('report_type') not in {'banking','insurance'}
        applicable_credit = nonfinancial and country in {'us','usa','united states'} and model.currency=='USD' and model.equity_value_market>=10e9
        if (kind=='sector' and (not mapped or not nonfinancial)) or (kind=='credit' and not applicable_credit):
            result[kind]=dict(status='NOT_APPLICABLE',source=SOURCES[kind],
                limitation='No explicit industry match or outside non-financial model scope' if kind=='sector' else
                'US-domiciled large non-financial coverage proxy: only USD equity >=10bn; no cross-currency size inference')
            continue
        try:
            table = load_table(kind, refresh)
            item = {k:v for k,v in table.items() if k!='rows'}
            item['status'] = 'NOT_APPLICABLE'
            if kind == 'sector':
                row = next((r for r in table['rows'] if r['industry']==mapped), None)
                if row:
                    from dataclasses import replace
                    from layers.layer_3_cost_capital import capital_inputs
                    current_de = model.debt_value_market/model.equity_value_market
                    beta = row['beta_unlevered']*(1+(1-model.tax_rate)*current_de)
                    item.update(row, status='CONTRAST', input_industry=industry, beta_relevered_current=beta,
                                wacc=capital_inputs(replace(model,beta_levered=beta)).calculate()['wacc'])
                item['limitation'] = 'Global industry mean, explicit classification proxy; no issuer forecast or automatic beta replacement.'
            else:
                statements = sorted(data.get('statements', []), key=lambda r:r.get('period',''), reverse=True)
                row = next((r for r in statements if r.get('period')==data.get('fundamentals',{}).get('fiscal_period') and r.get('currency')==model.currency), None)
                # Fall back only to the exact base fiscal close recorded in forecast reconciliation.
                if row is None:
                    period = data.get('forecast_reconciliation',{}).get('base_period')
                    row = next((r for r in statements if r.get('period')==period and r.get('currency')==model.currency), None)
                values = (row or {}).get('values',{})
                ebit, interest = values.get('ebit',{}).get('value'), values.get('interest',{}).get('value')
                valid_period=row and row.get('period','9999')<=datetime.now(timezone.utc).date().isoformat()
                if valid_period and all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) for v in (ebit,interest)) and interest>0:
                    coverage = ebit/interest
                    # Published decimal bounds are rounded; use successive lower edges to avoid tiny gaps.
                    band = next((r for r in reversed(table['rows']) if coverage>=r['lower']),table['rows'][0])
                    item.update(status='CONTRAST', coverage=coverage, ebit=ebit, interest_expense=interest,
                                accounting_source=row.get('source'), fiscal_period=row['period'], synthetic_rating=band['rating'],
                                spread=band['spread'], indicative_kd=model.rf+band['spread'])
                item['limitation'] = 'US-domiciled large non-financial coverage proxy (application gate USD equity >=10bn); synthetic rating is not an agency rating. No sovereign add-on. Not observed issuer debt yield.'
            result[kind] = item
        except (requests.RequestException, ValueError, OSError, KeyError) as exc:
            result[kind] = dict(status='UNAVAILABLE', source=SOURCES[kind], reason=type(exc).__name__)
    return result
