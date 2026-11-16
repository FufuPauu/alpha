"""Explicitly unverified paper purchases; never promotes a research thesis."""
from datetime import datetime,timezone
import math

POLICY='PROVISIONAL_PAPER_V1'

def assess(candidate,result):
    from financial_core.company_screening import evaluate_analysis
    if candidate.get('quantitative_eligible') is not True or candidate.get('filter_failures'):raise ValueError('Original quantitative selection did not pass')
    if result.get('status')!='COMPLETE' or result.get('ticker')!=candidate.get('ticker'):raise ValueError('Incomplete or mismatched analysis')
    age=(datetime.now(timezone.utc)-datetime.fromisoformat(result['generated_at'])).total_seconds()
    if not 0<=age<=86400:raise ValueError('Provisional analysis must be less than 24h old')
    filters=candidate.get('selection_filters')
    if not isinstance(filters,dict):raise ValueError('Missing original selection filters')
    verified=evaluate_analysis(candidate,result,filters)
    if not verified['quantitative_eligible']:raise ValueError('Quantitative/data filters blocked: '+', '.join(verified['filter_failures']))
    hard=[r for r in result.get('investment_gate',{}).get('reasons',[]) if r!='CRITICAL_EVIDENCE_PENDING']
    gate=result.get('investment_gate',{})
    if gate.get('status') not in {'VALIDATED','PROVISIONAL','BLOCKED'} or (gate.get('status')=='BLOCKED' and not gate.get('reasons')):raise ValueError('Unestablished investment gate')
    if hard:raise ValueError('Hard investment controls: '+', '.join(hard))
    if any(r.get('status')=='FAIL' for r in result.get('checkpoints',[])+result.get('nodes',[])):raise ValueError('Mathematical check failed')
    upside=result.get('final',{}).get('upside')
    if not isinstance(upside,(int,float)) or isinstance(upside,bool) or not math.isfinite(upside) or upside<=0:raise ValueError('No positive model upside')
    pending=list(result.get('research_validation',{}).get('pending',[]))
    sector=result.get('sector_policy',{})
    pending+=list(sector.get('missing',[]))
    pending+=['Macro, micro, sector, thematic and news execution review not independently established',
              'Valuation and simulation are model-dependent; future return probabilities are not validated']
    timestamp=datetime.now(timezone.utc).isoformat();source='analysis:'+result['id']
    checks=dict(quantitative=dict(status='PASS',source=source,date=timestamp,filters=filters,
                definition='Recomputed selection controls, not investment success'),
                qualitative=dict(status='PENDING',source=source,date=timestamp,gaps=list(dict.fromkeys(pending)),
                definition='Explicit unverified risks accepted only for experimental paper execution'))
    return verified,checks
