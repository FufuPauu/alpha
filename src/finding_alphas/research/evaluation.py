"""Prospective cohorts use the signal actually saved, never today's selection rules."""
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import date, datetime
from hashlib import sha256
import json
from math import isfinite

import numpy as np


def dated_price_history(prices, *, through):
    result = {}
    if not isinstance(prices, dict):
        return result
    for day, value in prices.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value <= 0:
            continue
        try:
            session = date.fromisoformat(day)
        except (TypeError, ValueError):
            continue
        if session <= through:
            result[session] = value
    return result


def _cohort_summary(rows, skipped, min_observations):
    issuers = len({r['issuer_key'] for r in rows})
    months = len({r['entry'][:7] for r in rows})
    enough = len(rows)>=min_observations and issuers>=10 and months>=12
    correlation = None
    if len(rows)>=3 and np.std([r['score'] for r in rows])>0 and np.std([r['net_return'] for r in rows])>0:
        from scipy.stats import spearmanr
        correlation = float(spearmanr([r['score'] for r in rows],[r['net_return'] for r in rows]).statistic)
    matched = [r for r in rows if r.get('benchmark_return') is not None]
    units = {r['base_currency'] for r in rows}
    comparable = len(units)==1 and 'UNVERIFIED_LOCAL' not in units
    return dict(status='DESCRIPTIVE_SAMPLE_AVAILABLE' if enough else 'INSUFFICIENT_FORWARD_EVIDENCE',
                observations=len(rows),symbols=len({r['symbol'] for r in rows}),issuers=issuers,entry_months=months,
                skipped=dict(skipped),spearman_score_forward_return=correlation,
                return_currency=next(iter(units)) if comparable else None,
                mean_net_return=float(np.mean([r['net_return'] for r in rows])) if rows and comparable else None,
                benchmark_matched_observations=len(matched),
                mean_active_return=float(np.mean([r['net_return']-r['benchmark_return'] for r in matched])) if matched else None,
                outcomes=rows)


def evaluate_frozen(snapshots,histories,*,as_of,horizon=63,filters=None,min_observations=30,
                    benchmark=None,base_currency=None,history_metadata=None):
    if not 1<=horizon<=252 or as_of.tzinfo is None:
        raise ValueError('Horizonte o fecha de evaluación inválidos.')
    # `filters` remains accepted for callers; it can never rewrite a frozen signal.
    skipped,versions = Counter(),Counter()
    cohorts,cohort_skips,next_available = defaultdict(list),defaultdict(Counter),{}
    benchmark = benchmark or {}
    metadata = history_metadata or {}
    completed_days = {}
    for snapshot in sorted(snapshots,key=lambda s:(datetime.fromisoformat(s['as_of']),s['symbol'])):
        observed = datetime.fromisoformat(snapshot['as_of'])
        symbol,version = snapshot['symbol'],snapshot.get('version')
        versions[version or 'UNKNOWN'] += 1
        if observed>as_of:
            skipped['FUTURE_SNAPSHOT'] += 1
            continue
        frozen = snapshot.get('selection_evidence') or {}
        if (frozen.get('version')!='frozen-selection-1' or frozen.get('analysis_id')!=snapshot['id']
                or frozen.get('model_version')!=version or not frozen.get('available_at')):
            skipped['UNFROZEN_LEGACY_SIGNAL'] += 1
            continue
        available = datetime.fromisoformat(frozen['available_at'])
        if available.tzinfo is None or available<observed or available>as_of:
            skipped['INVALID_SIGNAL_AVAILABILITY'] += 1
            continue
        config_hash = sha256(json.dumps(frozen.get('filters',{}),sort_keys=True).encode()).hexdigest()[:16]
        key = (version,frozen.get('policy_version') or 'UNKNOWN',frozen.get('signal_version') or 'UNKNOWN',config_hash)
        cohorts.setdefault(key,[])
        def skip(reason):
            skipped[reason] += 1
            cohort_skips[key][reason] += 1
        if not frozen.get('eligible'):
            skip('INELIGIBLE_AT_SIGNAL_TIME')
            continue
        signal = (frozen.get('signal') or {}).get('score')
        if signal is None or not np.isfinite(signal):
            skip('MISSING_FROZEN_SCORE')
            continue
        prices = histories.get(symbol,{})
        if not prices:
            skip('MISSING_OUTCOME_HISTORY')
            continue
        if symbol not in completed_days:
            completed_days[symbol] = sorted(day for day,price in prices.items()
                                            if day<=as_of.date() and price and np.isfinite(price) and price>0)
        days = completed_days[symbol]
        entry = bisect_right(days,available.date())
        end = entry+horizon
        if end>=len(days):
            skip('OUTCOME_NOT_MATURE')
            continue
        if (days[entry]-available.date()).days>7:
            skip('ENTRY_PRICE_UNAVAILABLE')
            continue
        if (days[end]-days[entry]).days>2*horizon+14:
            skip('OUTCOME_HISTORY_HAS_LONG_GAPS')
            continue
        issuer = frozen.get('issuer_key') or 'SYMBOL:'+symbol
        overlap_key = key,issuer
        if overlap_key in next_available and days[entry]<=next_available[overlap_key]:
            skip('OVERLAPPING_ISSUER_OUTCOME')
            continue
        unit = metadata.get(symbol,{}).get('base_currency',base_currency)
        gross = prices[days[end]]/prices[days[entry]]-1
        net = (1+gross)*(.999*.999)/(1.001*1.001)-1
        bm = None
        if unit=='EUR' and days[entry] in benchmark and days[end] in benchmark:
            if benchmark[days[entry]]>0 and benchmark[days[end]]>0:
                bm = benchmark[days[end]]/benchmark[days[entry]]-1
        cohorts[key].append(dict(symbol=symbol,issuer_key=issuer,analysis_id=snapshot['id'],
            observed_at=available.isoformat(),entry=str(days[entry]),exit=str(days[end]),score=float(signal),
            gross_return=gross,net_return=net,base_currency=unit or 'UNVERIFIED_LOCAL',
            benchmark_return=bm,history_source=metadata.get(symbol),
            frozen_signal=dict(frozen.get('signal') or {}),strategy=frozen.get('strategy')))
        next_available[overlap_key] = days[end]
    results = [dict(model_version=key[0],policy_version=key[1],signal_version=key[2],filters_hash=key[3],
                    **_cohort_summary(rows,cohort_skips[key],min_observations)) for key,rows in sorted(cohorts.items())]
    rows = [r for c in results for r in c['outcomes']]
    only = results[0] if len(results)==1 else {}
    return dict(status='DESCRIPTIVE_SAMPLE_AVAILABLE' if any(c['status']=='DESCRIPTIVE_SAMPLE_AVAILABLE' for c in results)
                else 'INSUFFICIENT_FORWARD_EVIDENCE',model_version=only.get('model_version','MULTIPLE_OR_NO_FROZEN_COHORTS'),
                scope='Señales guardadas por versión, política y filtros; cohortes separadas, sin reescribir el pasado',
                as_of=as_of.isoformat(),horizon_sessions=horizon,observations=len(rows),
                symbols=len({r['symbol'] for r in rows}),entry_months=only.get('entry_months',0),
                minimum=dict(observations=min_observations,issuers=10,entry_months=12),skipped=dict(skipped),
                versions_examined=dict(versions),cohorts=results,
                spearman_score_forward_return=only.get('spearman_score_forward_return'),
                mean_net_return=only.get('mean_net_return'),
                economic_validation='UNVALIDATED_FULL_MANAGER',outcomes=rows,
                limitations=['Los snapshots antiguos sin señal congelada se conservan, pero no se reconstruyen con reglas actuales.',
                    'No acredita universo histórico de deslistados ni selección sin supervivencia.',
                    'Emisores y cohortes pueden estar correlacionados; no se publican probabilidades de éxito ni p-valores ingenuos.',
                    'Costes proporcionales orientativos; sin redondeo de acciones, fee mínimo de salida ni impuestos individuales.',
                    'Comparación en EUR únicamente con moneda verificada y benchmark coincidente; no prueba alpha ajustado a factores.'])


def evaluate_portfolio_nav(nav_rows,benchmark,*,as_of,external_flows=False):
    """Compare the real recorded book over common completed valuation dates."""
    result = dict(scope='Libro real simulado frente a referencia de retorno total en EUR',
                  economic_validation='DESCRIPTIVE_ONLY',cash_return_assumption=0,
                  benchmark_tax_basis='Antes de fiscalidad personal; NAV neto de reservas del simulador')
    if external_flows:
        return result | dict(status='EXTERNAL_FLOWS_REQUIRE_RECONCILIATION')
    daily = {}
    for row in sorted(nav_rows,key=lambda r:r['at']):
        day,doc = row['at'].date(),row['document']
        if day>=as_of.date() or not doc.get('complete') or not doc.get('net_nav_cents'):
            continue
        daily[day] = doc
    days = sorted(day for day in daily if benchmark.get(day,0)>0)
    if len(days)<2:
        return result | dict(status='INSUFFICIENT_COMMON_VALUATIONS',observations=len(days))
    nav = np.array([daily[d]['net_nav_cents'] for d in days],float)
    bm = np.array([benchmark[d] for d in days],float)
    normalized,reference = nav/nav[0],bm/bm[0]
    matched = [1.0]
    for left,right in zip(days,days[1:]):
        doc = daily[left]
        weight = doc['observed_holdings_cents']/doc['net_nav_cents']
        matched.append(matched[-1]*(1+weight*(benchmark[right]/benchmark[left]-1)))
    curve = [dict(date=str(day),portfolio=float(p),benchmark=float(b),exposure_matched=float(m))
             for day,p,b,m in zip(days,normalized,reference,matched)]
    return result | dict(status='DESCRIPTIVE_SAMPLE_AVAILABLE',observations=len(days),
        start=str(days[0]),end=str(days[-1]),calendar_days=(days[-1]-days[0]).days,
        portfolio_return=float(normalized[-1]-1),benchmark_return=float(reference[-1]-1),
        exposure_matched_return=float(matched[-1]-1),active_return=float(normalized[-1]-reference[-1]),
        relative_wealth=float(normalized[-1]/reference[-1]-1),
        max_drawdown=float(np.min(normalized/np.maximum.accumulate(normalized)-1)),curve=curve,
        limitations=['Fechas comunes con marcas completas; no reconstruye días sin valoración fiable.',
                     'Referencia con exposición del cierre anterior, efectivo sin intereses y sin costes de rebalanceo.',
                     'Cualquier diferencia descriptiva incluye fiscalidad, efectivo y estilos; no acredita alpha.'])
