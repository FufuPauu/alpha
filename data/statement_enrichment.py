"""Extend history with official filings only after independent anchor checks."""
from copy import deepcopy
from datetime import date
import math

def extend_history(data,official):
    existing=data.get('statements') or [];extra=official.get('statements') or []
    audit=dict(status='NOT_MATCHED',added_periods=[],source=official.get('source'),
        definition='Older FY only; current accounts unchanged; same currency and >=2 matching monetary anchors on an overlapping fiscal close')
    data['historical_enrichment']=audit
    if not existing:return audit
    def value(row,key):
        v=row.get('values',{}).get(key,{}).get('value')
        return v if isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) else None
    matches=[]
    for a in existing:
        for b in extra:
            if a.get('currency')!=b.get('currency'):continue
            try:gap=abs((date.fromisoformat(a['period'])-date.fromisoformat(b['period'])).days)
            except (KeyError,ValueError,TypeError):continue
            if gap>7:continue
            anchors=[key for key in ('revenue','assets','net_income','operating_cashflow')
                     if value(a,key) is not None and value(b,key) is not None and abs(value(a,key))>1
                     and math.isclose(value(a,key),value(b,key),rel_tol=1e-6,abs_tol=.01)]
            compared=[key for key in ('revenue','assets','net_income','operating_cashflow') if value(a,key) is not None and value(b,key) is not None]
            conflicting=[key for key in compared if not math.isclose(value(a,key),value(b,key),rel_tol=1e-6,abs_tol=.01)]
            if conflicting:audit.setdefault('rejected_anchor_checks',[]).append(dict(reported_period=a['period'],official_period=b['period'],conflicting=conflicting))
            if len(anchors)>=2 and not conflicting:matches.append(dict(reported_period=a['period'],official_period=b['period'],anchors=anchors))
    if audit.get('rejected_anchor_checks'):
        audit['status']='CONFLICTING_VINTAGES';return audit
    if not matches:return audit
    currency=existing[0].get('currency');oldest=min(r['period'] for r in existing)
    candidates={}
    for row in extra:
        period=row.get('period','9999')
        if row.get('currency')!=currency or period>=oldest or period>date.today().isoformat():continue
        if value(row,'revenue') is None or value(row,'revenue')<=0:continue
        if period in candidates:raise ValueError('Duplicate official fiscal period; history not spliced')
        candidates[period]=deepcopy(row)
    # Require consecutive annual closes from the oldest observed close backwards.
    added=[];previous=date.fromisoformat(oldest)
    for period,row in sorted(candidates.items(),reverse=True):
        day=date.fromisoformat(period)
        if not 330<=(previous-day).days<=380:break
        added.append(row);previous=day
    if added:data['statements']=sorted(deepcopy(existing)+added,key=lambda r:r['period'],reverse=True)
    audit.update(status='EXTENDED' if added else 'MATCHED_NO_EXTENSION',added_periods=[r['period'] for r in added],anchor_checks=matches)
    data['historical_enrichment']=audit
    return audit
