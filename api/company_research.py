"""Online research and warrant contracts, same engines as UI and Excel."""
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from config.valuation import ValuationConfig
from data.research_service import company_context
from data.warrant_service import analyze_warrant
from financial_core.warrants import WarrantContract
from valuation.pipeline import analyze

router=APIRouter(prefix="/api/v1/research",tags=["Online research and warrants"])


class CompanyRequest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    ticker:str=Field(min_length=1,max_length=25)
    risk_free_rate:float|None=Field(default=None,ge=-.05,le=.5)
    cost_of_debt:float|None=Field(default=None,ge=0,le=1)
    erp:float=Field(default=.02,ge=0,le=.5)
    years:int=Field(default=8,ge=1,le=15)
    simulations:int=Field(default=10000,ge=100,le=100000)
    verify_sec:bool=True
    cik:str|None=None
    bot:bool=False
    financial_hub_url:str|None=None
    financial_hub_price:bool=False


def run_company(request:CompanyRequest):
    try:
        from dataclasses import replace
        config=ValuationConfig(equity_risk_premium=request.erp,simulations=request.simulations)
        ctx=company_context(request.ticker,config,risk_free_rate=request.risk_free_rate,cost_of_debt=request.cost_of_debt,
                            verify_sec=request.verify_sec,cik=request.cik,financial_hub_url=request.financial_hub_url,
                            financial_hub_price=request.financial_hub_price)
        ctx.assumptions=replace(ctx.assumptions,n_years=request.years)
        result=analyze(ctx)
        if request.bot:
            from subjectivity.analyst_bot import generate_review
            result["analyst_review"]=generate_review(result)
        return result
    except (ValueError,KeyError,TypeError) as exc:
        raise HTTPException(422,str(exc)) from exc


@router.post("/company")
def company(request:CompanyRequest):
    return run_company(request)


@router.post("/company/excel")
def company_excel(request:CompanyRequest):
    from reports.company_workbook import build_company_workbook
    return Response(build_company_workbook(run_company(request)),media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition":"attachment; filename=Finding_Alphas_Research.xlsx"})


class WarrantRequest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    contract:dict
    spot:float=Field(gt=0)
    volatility:float=Field(gt=0,le=5)
    zero_rate:float=Field(default=.03,gt=-1,le=1)
    dividend_yield:float=Field(default=0,ge=0,le=1)
    bid:float|None=Field(default=None,ge=0)
    ask:float|None=Field(default=None,ge=0)
    quantity:int=Field(default=1,ge=1,le=10000000)
    underlying_ticker:str=Field(default="",max_length=25)


@router.post("/warrant")
def warrant(request:WarrantRequest):
    try:
        contract=WarrantContract(**request.contract)
        return analyze_warrant(contract,spot=request.spot,volatility=request.volatility,zero_rate=request.zero_rate,
                               dividend_yield=request.dividend_yield,bid=request.bid,ask=request.ask,quantity=request.quantity,
                               underlying_ticker=request.underlying_ticker)
    except (ValueError,TypeError) as exc:
        raise HTTPException(422,str(exc)) from exc


@router.post("/warrant/excel")
def warrant_excel(request:WarrantRequest):
    from reports.warrant_workbook import build_warrant_workbook
    return Response(build_warrant_workbook(warrant(request)),media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition":"attachment; filename=Finding_Alphas_Warrant.xlsx"})
