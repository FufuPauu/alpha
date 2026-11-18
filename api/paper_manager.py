"""Paper-only manager API. No brokerage execution route exists."""
from datetime import datetime,timezone
from io import BytesIO
import json
from fastapi import APIRouter,HTTPException
from fastapi.responses import Response
from pydantic import BaseModel,ConfigDict,Field,model_validator
from financial_core.paper_manager import PaperManager
from financial_core.sector_policy import sector_policy
from financial_core.company_screening import ScreeningFilters

router=APIRouter(prefix='/desk/manager',tags=['Paper portfolio'])

class DiscoveryRequest(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    pages:int=Field(default=0,ge=0,le=10)
    deep_count:int=Field(default=10,ge=0,le=15)
    research_budget:int=Field(default=30,ge=0,le=60)
    simulations:int=Field(default=5000,ge=1000,le=50000)
    filters:ScreeningFilters=Field(default_factory=ScreeningFilters)
    reuse_recent:bool=True
    restart_universe:bool=True
    erp:float|None=Field(default=None,ge=0,le=.5,strict=True)
    verify_sec:bool=True
    rf_by_currency:dict[str,float]=Field(default_factory=dict)

    @model_validator(mode='after')
    def adequate_budget(self):
        if self.deep_count>self.research_budget:raise ValueError('El presupuesto debe cubrir el objetivo de finalistas')
        return self

@router.post('/discover',status_code=202)
def discover_companies(request:DiscoveryRequest):
    from api.discovery_jobs import submit
    from data.company_discovery import COUNTRIES
    import math,re
    if any(not re.fullmatch('[A-Z]{3}',k) or not math.isfinite(v) or not -.1<v<=.5 for k,v in request.rf_by_currency.items()):raise ValueError('Tipos anuales por ISO divisa, expresados en decimales, entre -10% y 50%')
    unsupported=set(request.filters.countries)-{c for countries in COUNTRIES.values() for c in countries}
    if unsupported:raise ValueError('Países fuera del universo Europa/EEUU/emergentes de esta política: '+', '.join(sorted(unsupported)))
    return submit(request.pages,request.deep_count,request.rf_by_currency,
                  research_budget=request.research_budget,simulations=request.simulations,
                  filters=request.filters.model_dump(),reuse_recent=request.reuse_recent,restart_universe=request.restart_universe,erp=request.erp,verify_sec=request.verify_sec)

@router.get('/discover/{identifier}')
def discovery_progress(identifier:str):
    from api.discovery_jobs import status
    return status(identifier)

@router.get('/discover')
def latest_discovery():
    from api.discovery_jobs import latest
    return latest()

@router.get('/quality/{identifier}')
def quality(identifier:str):
    from api.desktop import analysis
    return analysis(identifier)['business_quality']

class QualityEvidence(BaseModel):
    model_config=ConfigDict(extra='forbid')
    criterion:str
    claim:str=Field(min_length=10,max_length=3000)
    counterevidence:str=Field(min_length=10,max_length=3000)
    source:str=Field(max_length=2000)
    date:str

def persist_research_revision(result,identifier):
    from copy import deepcopy
    from hashlib import sha256
    from uuid import uuid4
    from valuation.serialization import dumps
    from api.desktop import persist,timestamp
    from financial_core.business_quality import build_business_quality
    result.setdefault('snapshot',{})['data']=deepcopy(result['data'])
    result['business_quality']=build_business_quality(result);result['parent_analysis_id']=identifier
    result['research_revision_at']=timestamp()
    result.setdefault('reproducibility',{})['snapshot_sha256']=sha256(dumps(result['snapshot']).encode()).hexdigest()
    new_id=uuid4().hex;result['id']=new_id
    result['downloads']={k:'/desk/analyses/'+new_id+'/'+k for k in result.get('downloads',{})}
    persist(result,'equity',new_id)
    return dict(id=new_id,parent_analysis_id=identifier,quality=result['business_quality'],status='REVIEW_REQUIRED',definition='Inputs/opinión del analista; no aprobación automática. Snapshot original conservado.')

class QuantInputs(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    inputs:dict
    sources:dict=Field(default_factory=dict)

class ThesisReview(BaseModel):
    model_config=ConfigDict(extra='forbid')
    reviewer:str=Field(min_length=3,max_length=150)
    source_checks:list[dict]=Field(min_length=2,max_length=30)
    accepted_limits:dict[str,str]=Field(default_factory=dict)
    paper_execution_checks:dict=Field(default_factory=dict)

@router.post('/thesis_review/{identifier}')
def review_thesis(identifier:str,request:ThesisReview):
    from copy import deepcopy
    from urllib.parse import urlparse
    from api.desktop import analysis,persist,timestamp
    from financial_core.company_facts import apply_investment_gate
    from uuid import uuid4
    result=deepcopy(analysis(identifier))
    if result.get('status')!='COMPLETE' or result.get('legacy_calculation'):raise ValueError('La revisión requiere un análisis numérico completo y vigente')
    for check in request.source_checks:
        try:published=datetime.fromisoformat(str(check['date'])[:10]).date()
        except (ValueError,TypeError,KeyError):raise ValueError('Cada contraste necesita fecha publicada ISO')
        if published>datetime.now(timezone.utc).date():raise ValueError('Una fuente futura no acredita una tesis actual')
        parsed=urlparse(str(check.get('source','')))
        if parsed.scheme!='https' or not parsed.netloc or check.get('status')!='CORROBORATED' or len(str(check.get('excerpt','')))<40 or len(str(check.get('review_notes','')))<20:
            raise ValueError('Cada contraste requiere URL HTTPS, extracto, notas de revisión y estado CORROBORATED declarado por el revisor')
    if len({c['source'] for c in request.source_checks})<2:raise ValueError('Se requieren al menos dos fuentes diferentes')
    if any(len(note.strip())<20 for note in request.accepted_limits.values()):raise ValueError('Justifica cada limitación aceptada con al menos 20 caracteres')
    result.setdefault('data',{})['thesis_review']=dict(status='CORROBORATED',reviewer=request.reviewer,reviewed_at=timestamp(),scope=['company','sector','qualitative'],source_checks=request.source_checks,accepted_limits=request.accepted_limits,origin='IDENTIFIED_REVIEWER_ATTESTATION')
    if request.paper_execution_checks:
        checks=request.paper_execution_checks
        if set(checks)!={'macro','micro','company','sector','theme','news'}:raise ValueError('Se requieren seis comprobaciones de ejecucion documentadas')
        for check in checks.values():
            day=datetime.fromisoformat(str(check.get('date'))[:10]).date()
            if check.get('status')!='PASS' or not str(check.get('source','')).startswith('https://') or not 0<=(datetime.now(timezone.utc).date()-day).days<=30:raise ValueError('Cada comprobacion de ejecucion requiere fuente HTTPS, PASS y fecha vigente')
        result['data']['paper_execution_checks']=checks
    result['snapshot']['data']=deepcopy(result['data']);result['parent_analysis_id']=identifier
    result['root_analysis_id']=result.get('root_analysis_id',identifier)
    apply_investment_gate(result)
    new_id=uuid4().hex;result['id']=new_id
    result['downloads']={k:'/desk/analyses/'+new_id+'/'+k for k in result.get('downloads',{})}
    from hashlib import sha256
    from valuation.serialization import dumps
    result.setdefault('reproducibility',{})['snapshot_sha256']=sha256(dumps(result['snapshot']).encode()).hexdigest()
    persist(result,'equity',new_id)
    return dict(id=new_id,parent_analysis_id=identifier,research_validation=result['research_validation'],downloads=result['downloads'])

@router.post('/quant/{identifier}')
def quant_inputs(identifier:str,request:QuantInputs):
    from copy import deepcopy
    from api.desktop import captured
    from financial_core.business_quality import build_business_quality
    if not request.inputs or set(request.inputs)-{'ff6','intangibles','operating_leverage','covenants'}:raise ValueError('Modelos válidos: ff6, intangibles, operating_leverage, covenants')
    result=deepcopy(captured(identifier,'equity')['result']);data=result.get('data') or result['snapshot']['data']
    data['business_quant_inputs']=request.inputs;data['business_quant_sources']=request.sources;result['data']=data
    quality=build_business_quality(result)
    invalid=[r['definition'] for r in quality['criteria'] if str(r['definition']).startswith('Inputs rechazados:')]
    if invalid:raise ValueError('; '.join(invalid))
    return persist_research_revision(result,identifier)

@router.post('/evidence/{identifier}')
def review_evidence(identifier:str,request:QualityEvidence):
    from copy import deepcopy
    from urllib.parse import urlsplit
    from api.desktop import captured,persist,timestamp
    from financial_core.business_quality import build_business_quality
    result=deepcopy(captured(identifier,'equity')['result'])
    q=build_business_quality(result)
    if request.criterion not in {c['id'] for c in q['criteria']}:raise ValueError('Criterio no reconocido')
    url=urlsplit(request.source)
    if url.scheme not in {'http','https'} or not url.hostname or url.username or url.password:raise ValueError('URL de fuente pública sin credenciales requerida')
    try:day=datetime.fromisoformat(request.date.replace('Z','+00:00'))
    except ValueError:raise ValueError('Fecha ISO de publicación requerida')
    if day.tzinfo is None or day>datetime.now(timezone.utc):raise ValueError('Fecha con zona horaria y no futura requerida')
    evidence=dict(request.model_dump(),origin='ANALYST_ASSERTION_UNVERIFIED',recorded_at=timestamp())
    data=result.get('data') or result['snapshot']['data'];data.setdefault('quality_evidence',{})[request.criterion]=evidence
    result['data']=data
    return persist_research_revision(result,identifier)

class WatchRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    enabled:bool
    tickers:list[str]=Field(default_factory=list,max_length=15)
    interval_seconds:int=Field(default=1800,ge=900,le=86400)

@router.get('/watch')
def watch_status():
    from api.paper_watch import status
    from api.paper_autonomy import status as autonomy_status
    return dict(status(),autonomy=autonomy_status())

@router.post('/watch')
def configure_watch(request:WatchRequest):
    from api.paper_watch import configure
    return configure(request.enabled,request.tickers,request.interval_seconds)

class AutonomyControl(BaseModel):
    model_config=ConfigDict(extra='forbid')
    enabled:bool
    allow_provisional:bool|None=None
    research_request:DiscoveryRequest|None=None
    run_now:bool=False

@router.post('/autonomy')
def control_autonomy(request:AutonomyControl):
    from scripts.cloud_sync import MARKER,configure
    if MARKER.exists():return configure(request)
    from api import paper_autonomy
    with paper_autonomy.LOCK:
        paper_autonomy.STATE['enabled']=request.enabled
        if request.allow_provisional is not None:paper_autonomy.STATE['allow_provisional']=request.allow_provisional
        if request.enabled and (request.allow_provisional is not None or request.research_request is not None):paper_autonomy.STATE['next_cycle_at']=0
        if request.research_request is not None:
            if request.research_request.deep_count==0:raise ValueError('El gestor autonomo requiere investigacion profunda')
            paper_autonomy.STATE['research_request']=request.research_request.model_dump()
        if request.run_now:paper_autonomy.STATE['next_cycle_at']=0
        paper_autonomy.save()
    paper_autonomy.resume()
    return paper_autonomy.status()

class Ticket(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    request_id:str
    side:str
    ticker:str
    quantity:int=Field(gt=0,strict=True)
    price_eur:float=Field(gt=0)
    fees_eur:float=Field(default=0,ge=0)
    region:str
    style:str
    analysis_id:str
    thesis:str
    checks:dict

@router.get('')
def state():
    state=PaperManager().state()
    from data.portfolio_marks import mark_portfolio
    state['marks']=mark_portfolio(state)
    return state

@router.post('/tickets')
def ticket(request:Ticket):
    import os
    from api.paper_autonomy import CLOUD_AUTHORITY
    if CLOUD_AUTHORITY.exists() and os.environ.get('FINDING_ALPHAS_CLOUD')!='1':raise HTTPException(409,'El libro autoritativo esta en GitHub; no se admiten operaciones sobre la copia local')
    from api.desktop import captured,legacy_financial_model
    result=captured(request.analysis_id,'equity')['result']
    if result.get('ticker')!=request.ticker.upper():raise HTTPException(422,'El análisis no corresponde al ticker')
    if result.get('status')!='COMPLETE' or legacy_financial_model(result):raise HTTPException(422,'Recalcula un análisis completo con el motor actual')
    if request.side=='BUY' and not sector_policy(result)['automated_purchase_allowed']:raise HTTPException(422,'Falta evidencia sectorial. Registrar PASS manual no sustituye sus fuentes en el análisis.')
    if request.side=='BUY':
        from financial_core.business_quality import build_business_quality
        quality=build_business_quality(result)
        if quality['summary']['documented_passes']<3:raise HTTPException(422,'Compra bloqueada: evidencia insuficiente: se requieren criterios sólidos documentados. Los cálculos parciales no cuentan.')
        if quality['decision']!='REVIEW_CANDIDATE':raise HTTPException(422,'Criterios empresariales críticos pendientes; el prefiltro no autoriza una compra')
        from financial_core.company_facts import build_company_facts,apply_investment_gate
        result['business_quality']=quality;result['financial_facts']=build_company_facts(result);apply_investment_gate(result)
        if result['investment_gate']['status']!='VALIDATED':raise HTTPException(422,'Compra bloqueada: candidata provisional o controles pendientes; se requiere tesis validada documentalmente')
    return PaperManager().trade(**request.model_dump())

@router.get('/candidates')
def candidates():
    from api.desktop import CACHE,captured,legacy_financial_model
    from financial_core.business_quality import build_business_quality
    rows=[];seen=set()
    for path in sorted(CACHE.glob('*.json'),key=lambda p:p.stat().st_mtime,reverse=True):
        try:
            item=captured(path.stem,'equity')['result'];policy=sector_policy(item)
            if item.get('ticker') in seen:continue
            seen.add(item.get('ticker'))
            quality=build_business_quality(item)
            if legacy_financial_model(item):policy['automated_purchase_allowed']=False
            rows.append(dict(id=path.stem,ticker=item.get('ticker'),status=item.get('status'),sector=policy,
                root_analysis_id=item.get('root_analysis_id'),research_validation=item.get('research_validation',{'status':'PROVISIONAL'}),downloads=item.get('downloads',{}),
                upside=item.get('final',{}).get('upside'),pdf='/desk/analyses/'+path.stem+'/pdf',quality=quality['summary'],quality_decision=quality['decision'],
                reason='Revisión de evidencias antes de operar; ranking de valoración no es rentabilidad esperada'))
        except HTTPException:continue
        if len(rows)>=100:break
    return dict(items=rows,scope='Universo de análisis guardados, no screener exhaustivo mundial. Monitor local opcional; no hay compras automáticas.')

@router.get('/journal')
def journal():
    return Response(json.dumps(PaperManager().state(),ensure_ascii=False).encode(),media_type='application/json',
        headers={'Content-Disposition':'attachment; filename="Finding_Alphas_gestor_simulado.json"'})

@router.get('/drug')
def drug(name:str):
    from data.drug_research import research_drug
    from api.desktop import persist
    research=research_drug(name);identifier=persist(research,'drug')
    return dict(id=identifier,research=research,pdf='/desk/manager/drug/'+identifier+'/pdf')

@router.get('/drug/{identifier}/pdf')
def drug_pdf(identifier:str,analysis_id:str|None=None):
    from api.desktop import captured,legacy_financial_model
    from reports.drug_report import build_drug_report
    content=build_drug_report(captured(identifier,'drug')['result'])
    if analysis_id:
        from pypdf import PdfReader,PdfWriter
        from reports.pdf_report import build_layer_report
        result=captured(analysis_id,'equity')['result']
        if legacy_financial_model(result):raise HTTPException(409,'Recalcula el análisis financiero')
        writer=PdfWriter()
        for block in (build_layer_report(result),content):
            for page in PdfReader(BytesIO(block)).pages:writer.add_page(page)
        if len(writer.pages)>30:raise HTTPException(422,'La combinación supera 30 páginas; descarga el dossier del fármaco como anexo separado')
        output=BytesIO();writer.write(output);content=output.getvalue()
    return Response(content,media_type='application/pdf',headers={'Content-Disposition':'attachment; filename="Finding_Alphas_farmaco.pdf"'})
