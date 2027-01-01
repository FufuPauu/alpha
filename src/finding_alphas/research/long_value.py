"""Joint fat-tail 15-year cash-flow stress, endogenous reinvestment and ruin."""
from math import isfinite
from datetime import date,datetime
import numpy as np
from .alphas import digest
from finding_alphas.portfolio.adaptive_policy import value_trap_assessment


VERSION="joint-long-value-1"
REGIMES=("NORMAL","DEMAND_RECESSION","STAGFLATION","CREDIT_FREEZE")
# Transparent model assumptions, not calibrated historical probabilities.
TRANSITION=np.array([[.88,.06,.04,.02],[.35,.50,.08,.07],[.28,.12,.50,.10],[.30,.20,.10,.40]])
REGIME_SHOCK=np.array([[0,0,0,0],[-.08,-.035,.015,.01],[-.04,-.025,.035,.02],[-.12,-.05,.06,.06]])


def long_value(snapshot, *, macro=None,draws=4096,seed=73):
    if not 512<=draws<=8192:raise ValueError("Long-value simulation budget outside domain")
    valuation=snapshot.get("valuation") or {};a=valuation.get("assumptions") or {}
    if valuation.get("method")!="FCFF" or valuation.get("status")!="COMPLETE":
        return dict(version=VERSION,status="SECTOR_SPECIFIC_LONG_MODEL_REQUIRED",operational=False)
    required=("growth","operating_margin","terminal_margin","tax_rate","net_reinvestment_ratio","terminal_roic","net_debt","shares","discount_rate","terminal_growth")
    if any(not isinstance(a.get(k),(int,float)) or not isfinite(a[k]) for k in required):
        return dict(version=VERSION,status="LONG_CASHFLOW_INPUTS_MISSING",operational=False)
    rows=[r for r in snapshot.get("annual",[]) if r.get("period_end") and r["period_end"]<=snapshot["as_of"][:10]]
    rows.sort(key=lambda r:r["period_end"],reverse=True)
    annual=(rows[0].get("values") or {}) if rows else {}
    revenue=annual.get("revenue");price=a.get("comparison_price")
    if not revenue or revenue<=0 or not price or price<=0 or a["shares"]<=0:
        return dict(version=VERSION,status="LONG_CASHFLOW_INPUTS_MISSING",operational=False)
    rng=np.random.default_rng(seed);years=15
    # Persistent correlated parameter uncertainty; all dimensions jointly worsen
    # in tail regimes instead of shocking one favourable variable at a time.
    corr=np.array([[1,.55,-.3,-.25],[.55,1,-.25,-.2],[-.3,-.25,1,.6],[-.25,-.2,.6,1]])
    chol=np.linalg.cholesky(corr)
    parameter=(rng.normal(size=(draws,4))@chol.T)/np.sqrt(rng.chisquare(5,size=(draws,1))/5)
    parameter*=np.array([.025,.018,.010,.008])
    regimes=np.zeros(draws,dtype=int);counts=np.zeros(4,dtype=int)
    p=macro or {};known=False
    if p.get("point_in_time_verified") and p.get("available_at"):
        try:
            at=datetime.fromisoformat(p["available_at"]);cutoff=datetime.fromisoformat(snapshot["as_of"])
            known=bool(at.tzinfo and cutoff.tzinfo and at<=cutoff)
        except (ValueError,TypeError):pass
    if known and (p.get("risk_pressure") or 0)>.5:
        regimes=rng.choice(4,draws,p=[.55,.18,.17,.10])
    revenues=np.full(draws,float(revenue));shares=np.full(draws,float(a["shares"]))
    pv=np.zeros(draws);discount=np.ones(draws);dead=np.zeros(draws,dtype=bool)
    terminal_fraction=np.zeros(draws);last_cf=np.zeros(draws)
    base_roic=max(.01,a["terminal_roic"]);base_rate=a["discount_rate"]
    tax=float(np.clip(a["tax_rate"],0,.55));net_debt=float(a["net_debt"])
    for year in range(1,years+1):
        uniform=rng.random(draws)
        regimes=(uniform[:,None]>np.cumsum(TRANSITION[regimes],axis=1)).sum(axis=1)
        counts+=np.bincount(regimes,minlength=4)
        shock=REGIME_SHOCK[regimes]
        noise=(rng.normal(size=(draws,4))@chol.T)/np.sqrt(rng.chisquare(5,size=(draws,1))/5)
        fade=np.exp(-(year-1)/5)
        growth=np.clip(a["terminal_growth"]+(a["growth"]-a["terminal_growth"])*fade+parameter[:,0]+shock[:,0]+noise[:,0]*.025,-.65,.35)
        margin=np.clip(a["terminal_margin"]+(a["operating_margin"]-a["terminal_margin"])*fade+parameter[:,1]+shock[:,1]+noise[:,1]*.015,-.25,.60)
        rate=np.clip(base_rate+parameter[:,2]+shock[:,2],.025,.45)
        roic=np.maximum(.01,rate+(base_roic-base_rate)*np.exp(-(year-1)/5))
        investment=np.maximum(a["net_reinvestment_ratio"],np.maximum(growth,0)*np.maximum(margin*(1-tax),0)/roic)
        # Working-capital squeeze is an incremental adverse financing requirement.
        investment+=np.maximum(-shock[:,0],0)*.10
        revenues*=1+growth;cf=revenues*(margin*(1-tax)-investment)
        dilution=np.clip(np.maximum(0,-cf)/np.maximum(revenues,.01)*.03+np.maximum(shock[:,3],0),0,.15)
        shares*=1+dilution
        debt_load=max(0,net_debt)/revenue
        hazard=np.clip(.001+np.maximum(0,-margin)*.04+debt_load*np.maximum(rate-base_rate,0)*.10,0,.10)
        newly_dead=(rng.random(draws)<hazard)&~dead;dead|=newly_dead
        discount*=1+rate
        pv+=np.where(dead,0,cf/shares/discount)
        last_cf=cf;terminal_rate=rate;terminal_roic=roic
    tg=np.clip(a["terminal_growth"]+parameter[:,3],-.02,.04)
    tg=np.minimum(tg,terminal_rate-.015)
    terminal_margin=np.clip(a["terminal_margin"]+parameter[:,1],-.15,.50)
    terminal_investment=np.maximum(a["net_reinvestment_ratio"],np.maximum(tg,0)*np.maximum(terminal_margin*(1-tax),0)/terminal_roic)
    terminal=np.maximum(0,revenues*(1+tg)*(terminal_margin*(1-tax)-terminal_investment)/(terminal_rate-tg)/shares/discount)
    terminal=np.where(dead,0,terminal)
    equity=np.maximum(0,pv+terminal-(net_debt+a.get("non_common_claims",0))/shares)
    equity=np.where(dead,0,equity)
    relative=equity/price-1
    q=np.quantile(relative,.05);tail=relative[relative<=q]
    terminal_fraction=terminal/np.maximum(1e-12,np.abs(pv)+terminal)
    percentiles={str(q):float(np.quantile(equity,q)) for q in [.01,.05,.10,.50,.90,.95]}
    return dict(version=VERSION,status="ASSUMPTION_CONDITIONAL_RESEARCH",operational=False,horizon_years=years,draws=draws,
        value_per_share=percentiles,reference_price=price,valuation_currency=snapshot.get("reporting_currency"),
        downside_es95=float(-tail.mean()),valuation_below_price_frequency=float(np.mean(equity<price)),
        model_ruin_frequency=float(dead.mean()),terminal_share_median=float(np.median(terminal_fraction)),
        regime_visits=dict(zip(REGIMES,counts.tolist())),macro_used=known,
        assumptions=dict(transition=TRANSITION.tolist(),parameter_degrees_of_freedom=5,
            excess_roic_fade_years=5,max_dilution_per_year=.15,default_recovery_for_common_equity=0,seed=seed),
        scenario_losses=_deterministic_stresses(a,revenue,price),
        evidence_review=investment_review(snapshot),input_sha256=digest(dict(assumptions=a,annual=annual,macro=p)),
        limitations=["Frecuencias bajo supuestos; no probabilidades calibradas ni rentabilidad bursátil prevista.",
            "Las transiciones, shocks de refinanciación y recuperación de acciones requieren calibración histórica.",
            "La cobertura macro parcial no se presenta como análisis completo de la economía mundial."])


def _deterministic_stresses(a,revenue,price):
    from .valuation import _dcf
    output={}
    for name,dg,dm,dr,haircut,dilution in [("DEMAND_RECESSION",-.08,-.04,.02,.10,.02),
        ("STAGFLATION",-.04,-.03,.04,.15,.04),("REFINANCING_FREEZE",-.12,-.06,.07,.25,.12),
        ("COMPETITIVE_EROSION",-.03,-.05,.015,.20,.05)]:
        rate=min(.5,a["discount_rate"]+dr);tg=min(a["terminal_growth"],rate-.015)
        _,tv,ev=_dcf(revenue*(1-haircut),max(-.5,a["growth"]+dg),a["operating_margin"]+dm,
            a["tax_rate"],a["net_reinvestment_ratio"],rate,tg,a["terminal_margin"]+dm,rate,15)
        equity=max(0,(ev-a["net_debt"]-a.get("non_common_claims",0))/(a["shares"]*(1+dilution)))
        output[name]=dict(value_per_share=equity,loss_vs_reference=max(0,1-equity/price),joint_shocks=dict(
            growth=dg,margin=dm,discount=dr,initial_revenue_haircut=haircut,share_dilution=dilution))
    return output


def investment_review(snapshot):
    trap=value_trap_assessment(snapshot);sector=(snapshot.get("research_scope") or {}).get("sector_key","GENERAL")
    filings=[dict(source=f.get("url"),date=f.get("date"),form=f.get("form")) for f in snapshot.get("filings",[])
        if f.get("url") and f.get("date","")<=snapshot["as_of"][:10]]
    arguments=fundamental_arguments(snapshot)
    return dict(status="DOCUMENTED_ARGUMENT_GRAPH_WITH_OPEN_HYPOTHESES",sector=sector,value_trap=trap,sources=filings[:12],
        arguments=arguments,thesis_support=sum(a["direction"]=="SUPPORT" for a in arguments),
        thesis_challenges=sum(a["direction"]=="CHALLENGE" for a in arguments),
        hypotheses=[dict(question=q,status="UNRESOLVED_REQUIRES_DOCUMENT_CONTENT",invalidation_trigger=trigger)
            for q,trigger in [("Ventaja competitiva y retorno sobre reinversión a 10–15 años","ROIC estructural por debajo del coste de capital"),
                ("Poder de precios frente a inflación y sustitución","Volumen y margen caen pese a aumentos de precio"),
                ("Deuda, vencimientos y financiación adversa","Intereses no cubiertos o ampliación de capital forzada"),
                ("Gobierno, incentivos y asignación de capital","Dilución persistente sin creación de valor por acción"),
                ("Riesgo país, regulatorio, divisas y proveedores","Pérdida de acceso a mercados o insumos esenciales")]],
        interpretation="Registro contrastable de tesis, antítesis y condiciones de invalidación; no sustituye leer documentos ni presume que una lista de preguntas ya los analiza")


def fundamental_arguments(snapshot):
    rows=sorted((r for r in snapshot.get("annual",[]) if r.get("period_end") and
        r["period_end"]<=snapshot["as_of"][:10]),key=lambda r:r["period_end"],reverse=True)[:5]
    values=[r.get("values") or {} for r in rows];out=[]
    def put(topic,value,direction,implication,fields):
        out.append(dict(id=digest([snapshot["id"],topic]),topic=topic,observed=value,direction=direction,
            implication=implication,periods=[r["period_end"] for r in rows],fields=fields,
            source_snapshot_id=snapshot["id"],available_at=snapshot["as_of"],
            evidence_scope="RECONCILED_FINANCIAL_FIELDS_NOT_DOCUMENT_NARRATIVE"))
    if len(rows)>=2 and all((v.get("revenue") or 0)>0 for v in (values[0],values[-1])):
        span=(date.fromisoformat(rows[0]["period_end"])-date.fromisoformat(rows[-1]["period_end"])).days/365.25
        if span>=1:
            growth=(values[0]["revenue"]/values[-1]["revenue"])**(1/span)-1
            put("MULTIYEAR_REVENUE_GROWTH",growth,"SUPPORT" if growth>0 else "CHALLENGE",
                "Contrastar si el crecimiento procede de volumen, precio, adquisiciones o divisas; la cifra agregada no demuestra ventaja competitiva.",["revenue"])
    comparable=[v for v in values if all(isinstance(v.get(k),(int,float)) for k in ("cfo","net_income"))]
    if len(comparable)>=2 and sum(v["net_income"] for v in comparable)>0:
        cash=sum(v["cfo"] for v in comparable)/sum(v["net_income"] for v in comparable)
        put("MULTIYEAR_CASH_EARNINGS_RECONCILIATION",cash,"SUPPORT" if cash>=.9 else "CHALLENGE",
            "La brecha persistente entre beneficio y caja exige revisar circulante, reconocimiento de ingresos y partidas no recurrentes.",["cfo","net_income"])
    if len(values)>=2:
        for field,topic in [("receivables","RECEIVABLES_VS_SALES"),("inventory","INVENTORY_VS_SALES")]:
            a,b=values[:2]
            if all(isinstance(v.get(field),(int,float)) and (v.get("revenue") or 0)>0 for v in (a,b)):
                delta=a[field]/a["revenue"]-b[field]/b["revenue"]
                put(topic,delta,"CHALLENGE" if delta>.03 else "NEUTRAL",
                    "Un aumento exige contrastar cobro, obsolescencia, mix y estacionalidad antes de extrapolar caja.",[field,"revenue"])
        a,b=values[0],values[-1]
        if all((v.get("diluted_shares") or 0)>0 for v in (a,b)):
            dilution=a["diluted_shares"]/b["diluted_shares"]-1
            put("OBSERVED_SHARE_DILUTION",dilution,"CHALLENGE" if dilution>.10 else "NEUTRAL",
                "Contrastar splits y recompras; el crecimiento del negocio debe evaluarse por acción.",["diluted_shares"])
    metrics=snapshot.get("metrics") or {};rate=(snapshot.get("valuation",{}).get("assumptions") or {}).get("discount_rate")
    if isinstance(rate,(int,float)) and isinstance(metrics.get("roic"),(int,float)):
        spread=metrics["roic"]-rate
        put("OBSERVED_RETURN_ON_CAPITAL_SPREAD",spread,"SUPPORT" if spread>0 else "CHALLENGE",
            "Un spread positivo observado no garantiza persistencia; el modelo hace converger el exceso de retorno al coste de capital.",["roic","discount_rate"])
    return out
