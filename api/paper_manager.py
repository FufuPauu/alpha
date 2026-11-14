"""Paper-only manager API. No brokerage execution route exists."""
from datetime import datetime,timezone
from io import BytesIO
import json
from fastapi import APIRouter,HTTPException
from fastapi.responses import Response
from pydantic import BaseModel,ConfigDict,Field
from financial_core.paper_manager import PaperManager
from financial_core.sector_policy import sector_policy

router=APIRouter(prefix='/desk/manager',tags=['Paper portfolio'])

class WatchRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    enabled:bool
    tickers:list[str]=Field(default_factory=list,max_length=15)
    interval_seconds:int=Field(default=1800,ge=900,le=86400)

@router.get('/watch')
def watch_status():
    from api.paper_watch import status
    return status()

@router.post('/watch')
def configure_watch(request:WatchRequest):
    from api.paper_watch import configure
    return configure(request.enabled,request.tickers,request.interval_seconds)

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
def state():return PaperManager().state()

@router.post('/tickets')
def ticket(request:Ticket):
    from api.desktop import captured,legacy_financial_model
    result=captured(request.analysis_id,'equity')['result']
    if result.get('ticker')!=request.ticker.upper():raise HTTPException(422,'El análisis no corresponde al ticker')
    if result.get('status')!='COMPLETE' or legacy_financial_model(result):raise HTTPException(422,'Recalcula un análisis completo con el motor actual')
    if request.side=='BUY' and not sector_policy(result)['automated_purchase_allowed']:raise HTTPException(422,'Falta evidencia sectorial. Registrar PASS manual no sustituye sus fuentes en el análisis.')
    return PaperManager().trade(**request.model_dump())

@router.get('/candidates')
def candidates():
    from api.desktop import CACHE,captured,legacy_financial_model
    rows=[]
    for path in sorted(CACHE.glob('*.json'),key=lambda p:p.stat().st_mtime,reverse=True):
        try:
            item=captured(path.stem,'equity')['result'];policy=sector_policy(item)
            if legacy_financial_model(item):policy['automated_purchase_allowed']=False
            rows.append(dict(id=path.stem,ticker=item.get('ticker'),status=item.get('status'),sector=policy,
                upside=item.get('final',{}).get('upside'),pdf='/desk/analyses/'+path.stem+'/pdf',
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
        output=BytesIO();writer.write(output);content=output.getvalue()
    return Response(content,media_type='application/pdf',headers={'Content-Disposition':'attachment; filename="Finding_Alphas_farmaco.pdf"'})
