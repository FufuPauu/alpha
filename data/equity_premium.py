"""Dated country ERP estimates from NYU Stern; no silent numeric fallback."""
from datetime import datetime,timezone
from html.parser import HTMLParser
from pathlib import Path
from hashlib import sha256
from tempfile import NamedTemporaryFile
import json,re,time
import requests

SOURCE='https://pages.stern.nyu.edu/adamodar/New_Home_Page/datafile/ctryprem.html'
ALIASES=dict(US='United States',GB='United Kingdom',ES='Spain',FR='France',DE='Germany',IT='Italy',NL='Netherlands',BE='Belgium',CH='Switzerland',AT='Austria',PT='Portugal',IE='Ireland',DK='Denmark',SE='Sweden',NO='Norway',FI='Finland',PL='Poland',CZ='Czech Republic',GR='Greece',CN='China',HK='Hong Kong',IN='India',BR='Brazil',MX='Mexico',ZA='South Africa',TW='Taiwan',KR='South Korea',ID='Indonesia',MY='Malaysia',TH='Thailand',TR='Turkey',CL='Chile',CO='Colombia',PE='Peru',AE='United Arab Emirates',SA='Saudi Arabia')
ALIASES.update(BG='Bulgaria',RO='Romania',EE='Estonia',LT='Lithuania',LV='Latvia',SK='Slovakia',SI='Slovenia',HR='Croatia',CY='Cyprus',MT='Malta',IS='Iceland',LU='Luxembourg',HU='Hungary',EG='Egypt',KW='Kuwait',PH='Philippines',QA='Qatar',JP='Japan',CA='Canada',AU='Australia')

class Table(HTMLParser):
    def __init__(self):super().__init__();self.rows=[];self.row=[];self.cell=None
    def handle_starttag(self,tag,attrs):
        if tag=='tr':self.row=[]
        if tag in {'td','th'}:self.cell=[]
    def handle_data(self,text):
        if self.cell is not None:self.cell.append(text)
    def handle_endtag(self,tag):
        if tag in {'td','th'} and self.cell is not None:self.row.append(' '.join(''.join(self.cell).split()));self.cell=None
        if tag=='tr' and self.row:self.rows.append(self.row)

def parse_premiums(html):
    plain=re.sub('<[^>]+>',' ',html);plain=' '.join(plain.split())
    match=re.search(r'Last updated:\s*([A-Za-z]+\s+\d{1,2},\s*\d{4})',plain,re.I)
    if not match:raise ValueError('ERP source publication date missing')
    published=datetime.strptime(match[1],'%B %d, %Y').date()
    age=(datetime.now(timezone.utc).date()-published).days
    if not 0<=age<=550:raise ValueError('ERP publication is future dated or older than 550 days')
    parser=Table();parser.feed(html);records={}
    if not any(len(r)>4 and 'country risk premium' in r[3].lower() and 'equity risk premium' in r[4].lower() for r in parser.rows):raise ValueError('ERP table headings changed')
    for row in parser.rows:
        if len(row)<5:continue
        try:
            crp=float(row[3].replace('%','').replace(',',''))/100
            total=float(row[4].replace('%','').replace(',',''))/100
            if '%' not in row[3] or '%' not in row[4] or not 0<=crp<=total<.75:continue
            records[row[0].strip().casefold()]=dict(total_erp=total,country_risk_premium=crp,mature_erp=total-crp,country=row[0])
        except ValueError:continue
    if len(records)<3:raise ValueError('ERP source schema not recognized')
    return dict(publication_date=published.isoformat(),records=records,source=SOURCE,source_sha256=sha256(html.encode()).hexdigest())

def load_premiums(refresh=False):
    path=Path('.cache/public/country_erp.json')
    if not refresh:
        try:
            saved=json.loads(path.read_text(encoding='utf8'))
            if 0<=time.time()-path.stat().st_mtime<86400:return saved
        except (OSError,ValueError):pass
    response=requests.get(SOURCE,timeout=(3,12));response.raise_for_status()
    if len(response.content)>3_000_000:raise ValueError('ERP response too large')
    data=parse_premiums(response.text);data['retrieved_at']=datetime.now(timezone.utc).isoformat()
    path.parent.mkdir(parents=True,exist_ok=True)
    with NamedTemporaryFile(mode='w',encoding='utf8',dir=path.parent,delete=False,suffix='.tmp') as stream:
        json.dump(data,stream);temporary=Path(stream.name)
    temporary.replace(path);return data

def resolve_premium(data,*,manual=None,country=None,refresh=False):
    if manual is not None:
        if isinstance(manual,bool) or not isinstance(manual,(int,float)) or not 0<=manual<=.5:raise ValueError('Manual ERP must be a decimal in [0,.5]')
        return dict(mode='MANUAL',mature_erp=manual,total_erp=manual,country_risk_premium=0.,source='Analyst assumption',publication_date=None,country=None,method='Ke = Rf + beta × manual ERP; no automatic country add-on')
    country=country or data.get('issuer_country_code') or data.get('company_profile',{}).get('country')
    if not country:raise ValueError('Documented ERP requires issuer country; supply an explicit manual ERP if unavailable')
    table=load_premiums(refresh);name=ALIASES.get(str(country).upper(),str(country)).casefold().strip()
    age=(datetime.now(timezone.utc).date()-datetime.fromisoformat(table['publication_date']).date()).days
    if not 0<=age<=550 or table.get('source')!=SOURCE:raise ValueError('ERP cache date/source invalid')
    row=table['records'].get(name)
    if not row:raise ValueError('No documented ERP for country '+str(country))
    return dict(row,mode='DOCUMENTED_COUNTRY_PROXY',source=table['source'],publication_date=table['publication_date'],retrieved_at=table.get('retrieved_at'),source_sha256=table['source_sha256'],
        method='Ke = Rf + beta × mature-market ERP + country risk premium (once)',
        limitation='Domicile proxy, not revenue-weighted geographic exposure. Published model estimate, not observed future return. Rf convention is reported separately.')
