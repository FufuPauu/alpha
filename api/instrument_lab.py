"""Specialized desktop instruments using the shared curve/pricing/accounting core."""
from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated, Literal, Union
from uuid import uuid4

import numpy as np
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from financial_core.conventions import DiscountCurve
from financial_core.pricing import FixedBond, bsm, implied_vol
from financial_core.risk import fund_nav
from valuation.serialization import dumps, jsonable

router=APIRouter(prefix="/desk/instruments",tags=["Shared financial instrument lab"])


class InstrumentInput(BaseModel):
    model_config=ConfigDict(extra="forbid",allow_inf_nan=False)
    currency:str=Field(default="EUR",pattern=r"^[A-Z]{3}$")


class OptionInput(InstrumentInput):
    kind:Literal["option"]
    spot:float=Field(gt=0,le=1e12)
    strike:float=Field(gt=0,le=1e12)
    time_years:float=Field(gt=0,le=50)
    volatility:float=Field(gt=0,le=5)
    zero_rate:float=Field(default=.03,gt=-.5,le=1)
    dividend_yield:float=Field(default=0,ge=0,le=1)
    option_type:Literal["call","put"]="call"
    market_price:float|None=Field(default=None,gt=0,le=1e12)


class BondInput(InstrumentInput):
    kind:Literal["bond"]
    face:float=Field(default=1000,gt=0,le=1e12)
    coupon_rate:float=Field(default=.04,ge=0,le=1)
    maturity_years:float=Field(default=5,gt=0,le=50)
    frequency:Literal[1,2,4,12]=2
    settlement_fraction:float=Field(default=0,ge=0)
    zero_rate:float=Field(default=.03,gt=-.5,le=1)
    market_dirty_price:float|None=Field(default=None,gt=0,le=1e12)


class FundInput(InstrumentInput):
    kind:Literal["fund"]
    assets:list[Decimal]=Field(min_length=1,max_length=1000)
    liabilities:list[Decimal]=Field(default_factory=list,max_length=1000)
    units:Decimal=Field(gt=0)
    @field_validator("assets","liabilities")
    @classmethod
    def finite_amounts(cls,values):
        if any(not v.is_finite() or v<0 or v>Decimal("1e18") for v in values):
            raise ValueError("Importes finitos no negativos, máximo 1e18, en una misma moneda")
        return values
    @field_validator("units")
    @classmethod
    def finite_units(cls,value):
        if not value.is_finite() or value>Decimal("1e18"):raise ValueError("Participaciones finitas, máximo 1e18")
        return value


InstrumentRequest=Annotated[Union[OptionInput,BondInput,FundInput],Field(discriminator="kind")]


def _check(name,passed,detail,status=None):
    return dict(check=name,status=status or ("PASS" if passed else "FAIL"),detail=detail)


def _option(request):
    curve=DiscountCurve.flat(request.zero_rate,request.currency)
    i=request
    result=bsm(i.spot,i.strike,i.time_years,i.volatility,curve,i.dividend_yield,i.option_type)
    call=bsm(i.spot,i.strike,i.time_years,i.volatility,curve,i.dividend_yield,"call")["price"]
    put=bsm(i.spot,i.strike,i.time_years,i.volatility,curve,i.dividend_yield,"put")["price"]
    df=float(curve.discount(i.time_years));dq=float(np.exp(-i.dividend_yield*i.time_years))
    parity=i.spot*dq-i.strike*df
    tolerance=max(i.spot,i.strike)*1e-10
    lower=max(parity if i.option_type=="call" else -parity,0)
    upper=i.spot*dq if i.option_type=="call" else i.strike*df
    # Native rho is per 1.0 change in continuous rate. Flat curves here use
    # annual-effective rates: dr_cont/dr_effective = 1/(1+r_effective).
    result.update(vega_per_vol_point=result["vega"]*.01,
        theta_per_day=result["theta"]/365,
        rho_per_effective_rate_point=result["rho"]/(1+i.zero_rate)*.01,
        discount_factor=df,continuous_zero_rate=float(np.log1p(i.zero_rate)),
        implied_volatility=None)
    checks=[_check("O-01 put-call parity",abs(call-put-parity)<=tolerance,"C − P = S exp(−qT) − K DF(T)"),
            _check("O-02 no-arbitrage bounds",lower-tolerance<=result["price"]<=upper+tolerance,"Límites europeos con curva y dividendos del contrato"),
            _check("O-03 finite Greeks",np.isfinite(list(result[k] for k in ("price","delta","gamma","vega","rho","theta"))).all(),"Greeks del núcleo BSM; unidades declaradas por separado")]
    warnings=["Inputs manuales: esta pantalla no implica que spot, volatilidad o prima sean cotizaciones verificadas.",
              "Opción europea vanilla, dividendos continuos y curva plana. No modela barreras, ejercicio americano ni dividendos discretos.",
              "Los escenarios mantienen los demás parámetros constantes; no son probabilidades ni predicciones."]
    if i.market_price is not None:
        try:
            iv=implied_vol(i.market_price,i.spot,i.strike,i.time_years,curve,i.dividend_yield,i.option_type)
            result["implied_volatility"]=float(iv)
            repriced=bsm(i.spot,i.strike,i.time_years,iv,curve,i.dividend_yield,i.option_type)["price"]
            checks.append(_check("O-04 IV repricing",abs(repriced-i.market_price)<=max(tolerance,i.market_price*1e-7),"Revaloración con la IV y el mismo contrato"))
        except ValueError as exc:
            checks.append(_check("O-04 IV identifiability",False,str(exc),status="WARNING"))
            warnings.append("La prima introducida no permite una IV interior en el modelo/rango admitido.")
    else:checks.append(_check("O-04 market premium",False,"Sin prima observada no se estima IV",status="SKIPPED"))
    sign=1 if i.option_type=="call" else -1
    result["scenarios"]=[]
    for s in np.linspace(i.spot*.5,i.spot*1.5,61):
        value=bsm(float(s),i.strike,i.time_years,i.volatility,curve,i.dividend_yield,i.option_type)
        result["scenarios"].append(dict(spot=float(s),price=value["price"],delta=value["delta"],gamma=value["gamma"],vega_per_vol_point=value["vega"]*.01,payoff=float(max(sign*(s-i.strike),0))))
    result["volatility_scenarios"]=[dict(volatility=float(v),price=bsm(i.spot,i.strike,i.time_years,float(v),curve,i.dividend_yield,i.option_type)["price"]) for v in np.linspace(max(.0001,i.volatility*.5),min(5,i.volatility*1.5),31)]
    return result,checks,warnings,dict(price="Moneda por opción sobre una unidad del subyacente; sin multiplicador de contrato.",
        zero_rate="Tipo cero anual efectivo; el núcleo BSM usa log(1+r).",dividend_yield="Rendimiento por dividendos continuo anual.",
        delta="Cambio de precio por una unidad de spot.",gamma="Cambio de delta por una unidad de spot.",
        vega_per_vol_point="Cambio de precio por +1 punto porcentual de volatilidad.",
        theta_per_day="Theta anual / 365; paso de un día de calendario, con curva/vol/spot constantes.",
        rho_per_effective_rate_point="Sensibilidad local a +1 punto porcentual de tipo anual efectivo.",
        payoff="Payoff al vencimiento; se distingue del valor teórico antes del vencimiento.")


def _bond(request):
    i=request
    bond=FixedBond(i.face,i.coupon_rate,i.maturity_years,i.frequency,i.settlement_fraction,i.currency)
    times,amounts=bond.cashflows()
    curve=DiscountCurve.flat(i.zero_rate,i.currency)
    result=bond.price(curve)
    basis=i.market_dirty_price if i.market_dirty_price is not None else result["dirty"]
    analytics=bond.analytics(basis)
    result.update(analytics)
    result["analytics_price"]=basis
    result["analytics_price_basis"]="manual market dirty price" if i.market_dirty_price is not None else "model dirty price"
    result["cashflows"]=[dict(time=float(t),amount=float(c),discount_factor=float(df),pv=float(c*df)) for t,c,df in zip(times,amounts,curve.discount(times))]
    nominal_y=analytics["ytm"];freq=i.frequency
    repriced=float(np.sum(amounts/(1+nominal_y/freq)**(freq*times)))
    # Independent centered repricing in nominal YTM; these derivatives match
    # modified duration/DV01, not an unlabeled continuous-curve shift.
    h=min(1e-5,(nominal_y+freq)/10)
    p_up=float(np.sum(amounts/(1+(nominal_y+h)/freq)**(freq*times)))
    p_down=float(np.sum(amounts/(1+(nominal_y-h)/freq)**(freq*times)))
    observed_dv01=(p_down-p_up)/(2*h)*1e-4
    checks=[_check("B-01 clean/dirty identity",np.isclose(result["clean"]+result["accrued"],result["dirty"],rtol=1e-12),"Precio dirty = clean + cupón corrido"),
            _check("B-02 discounted cashflows",np.isclose(sum(row["pv"] for row in result["cashflows"]),result["dirty"],rtol=1e-12),"Precio igual a la suma de flujos descontados"),
            _check("B-03 YTM roundtrip",np.isclose(repriced,basis,rtol=1e-9,atol=i.face*1e-10),"YTM nominal convertible m veces; revaloración de todos los flujos"),
            _check("B-04 DV01 finite difference",np.isclose(observed_dv01,analytics["dv01"],rtol=2e-6,atol=i.face*1e-10),"DV01 analítico frente a shock central del YTM nominal")]
    shifts=np.linspace(-.02,.02,41)
    result["rate_scenarios"]=[]
    for shift in shifts:
        rate=float(i.zero_rate+shift)
        if rate<=-.5:continue
        price=bond.price(DiscountCurve.flat(rate,i.currency))
        result["rate_scenarios"].append(dict(zero_rate=rate,**price))
    return result,checks,["Bono de cupón fijo con calendario regular abstracto; no sirve para fechas/stubs reales, amortizables o callable.",
        "Sin spread de crédito, liquidez, impuestos ni comisiones. La curva introducida es un supuesto manual.",
        "Las sensibilidades de duración/DV01 corresponden al YTM nominal; el gráfico de tipos cambia la curva anual efectiva."],dict(
        price="Importe monetario por face indicado; no porcentaje de nominal.",zero_rate="Tipo cero anual efectivo de la curva plana.",
        settlement_fraction="Años desde el cupón anterior; 0 ≤ fracción < 1/frecuencia.",
        maturity_years="Vencimiento desde el cupón anterior; maturity × frequency debe ser entero.",
        ytm="Rendimiento nominal anual convertible frequency veces; no confundir con tipo cero efectivo.",
        modified_duration="Años de sensibilidad porcentual respecto al YTM nominal.",dv01="Pérdida monetaria aproximada ante +1 bp de YTM nominal.",
        convexity="Segunda derivada del precio respecto al YTM nominal, dividida por el precio dirty.")


def _fund(request):
    i=request
    assets=sum(i.assets,Decimal(0));liabilities=sum(i.liabilities,Decimal(0))
    nav=fund_nav(i.assets,i.liabilities,i.units)
    result=dict(total_assets=str(assets),total_liabilities=str(liabilities),net_assets=str(assets-liabilities),nav=str(nav),units=str(i.units),currency=i.currency)
    result["unit_scenarios"]=[dict(units=str(i.units*factor),nav=str(fund_nav(i.assets,i.liabilities,i.units*factor))) for factor in (Decimal(".75"),Decimal(".9"),Decimal("1"),Decimal("1.1"),Decimal("1.25"))]
    # Decimal arithmetic keeps exact supplied base-10 inputs; NAV division can
    # repeat, so multiply-back uses the Decimal context's rounded precision.
    error=abs(nav*i.units-(assets-liabilities))
    tolerance=max(abs(assets-liabilities),Decimal(1))*Decimal("1e-25")
    checks=[_check("F-01 NAV accounting",error<=tolerance,"NAV × participaciones = activos − pasivos, con aritmética Decimal"),
            _check("F-02 positive net assets",assets>=liabilities,"Patrimonio negativo requiere revisión; no se convierte en NAV cero",status="PASS" if assets>=liabilities else "WARNING")]
    return result,checks,["Importes manuales en una sola moneda; no se realiza conversión FX ni se verifica su fecha de valoración.",
        "NAV contable; no es el precio de negociación de un ETF ni incorpora ajustes de liquidez o swing pricing."],dict(
        nav="(Suma activos − suma pasivos) / participaciones en circulación.",units="Participaciones estrictamente positivas; se admiten fracciones.",
        amounts="Todos los importes deben estar expresados en la moneda declarada, con fecha/concepto compatibles.")


def evaluate_instrument(request):
    result,checks,warnings,definitions={"option":_option,"bond":_bond,"fund":_fund}[request.kind](request)
    if any(c["status"]=="FAIL" for c in checks):raise ValueError("No supera controles: "+"; ".join(c["check"] for c in checks if c["status"]=="FAIL"))
    return jsonable(dict(kind=request.kind,currency=request.currency,inputs=request.model_dump(),result=result,checks=checks,
        definitions=definitions,warnings=warnings,generated_at=datetime.now(timezone.utc).isoformat(),
        status="REVIEW_REQUIRED" if any(c["status"]=="WARNING" for c in checks) else "CHECKED",source="Manual inputs; shared financial core"))


@router.post("")
def analyze_instrument(request:InstrumentRequest):
    from api.desktop import persist,limited
    @limited
    def work():
        try:result=evaluate_instrument(request)
        except (ValueError,ArithmeticError) as exc:raise HTTPException(422,str(exc)) from exc
        identifier=uuid4().hex
        result.update(id=identifier,downloads={k:f"/desk/instruments/{identifier}/{k}" for k in ("excel","json")})
        persist(result,"instrument",identifier)
        return result
    return work()


@router.get("/{identifier}/{format}")
def instrument_download(identifier:str,format:str):
    from api.desktop import captured,download,limited,XLSX
    @limited
    def work():
        result=captured(identifier,"instrument")["result"]
        stem="Finding_Alphas_"+result["kind"]+"_"+identifier[:8]
        if format=="json":return download(dumps(result).encode(),stem+".json","application/json")
        if format=="excel":
            from reports.instrument_workbook import build_instrument_workbook
            return download(build_instrument_workbook(result),stem+".xlsx",XLSX)
        raise HTTPException(404,"Formato no disponible")
    return work()
