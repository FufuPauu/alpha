"""Dated EUR marks; unavailable positions block a misleading total NAV."""
from decimal import Decimal
from datetime import datetime,timezone
from financial_core.paper_manager import money
from data.company_data import load_company_data,quote_quality
from data.free_sources import PublicDataClient

def mark_portfolio(state,loader=None,fx_loader=None):
    loader=loader or load_company_data;fx_loader=fx_loader or PublicDataClient().fx_eur
    positions={}
    for lot in state['lots']:
        p=positions.setdefault(lot['ticker'],dict(ticker=lot['ticker'],quantity=0,cost_cents=0,region=lot['region'],style=lot['style']))
        if lot.get('execution_policy')=='PROVISIONAL_PAPER_V1':
            p['execution_policy']='PROVISIONAL_PAPER_V1'
            p['unverified_risks']=list(dict.fromkeys(p.get('unverified_risks',[])+lot.get('unverified_risks',[])))
        p['quantity']+=lot['remaining'];p['cost_cents']+=lot['cost']
    output=[]
    for ticker,position in positions.items():
        try:
            observation=loader(ticker);data=observation.data;currency=data.get('currency');quote=data.get('quote_metadata',{})
            if quote_quality(quote)['status']!='OBSERVED':raise ValueError('Cotización sin fecha verificada o caducada')
            price=Decimal(str(data['price']))
            if not price.is_finite() or price<=0:raise ValueError('Precio inválido')
            if currency=='EUR':fx=Decimal(1);fx_source='Misma moneda EUR';fx_date=str(quote.get('quote_time'))
            else:
                rate=fx_loader(currency);age=(datetime.now(timezone.utc).date()-datetime.fromisoformat(rate['date']).date()).days
                denom=Decimal(str(rate['currency_per_eur']))
                if not denom.is_finite() or denom<=0 or not 0<=age<=7:raise ValueError('FX no verificable o caducado')
                fx=Decimal(1)/denom;fx_source=rate['source'];fx_date=rate['date']
            value=money(price*position['quantity']*fx)
            output.append(dict(position,status='OBSERVED',market_value_cents=value,unrealized_pnl_cents=value-position['cost_cents'],currency=currency,price=str(price),eur_per_currency=str(fx),quote=quote,fx_source=fx_source,fx_date=fx_date))
        except (ValueError,KeyError,TypeError,ArithmeticError,OSError) as exc:output.append(dict(position,status='UNAVAILABLE',reason=str(exc),market_value_cents=None,unrealized_pnl_cents=None))
    complete=all(p['status']=='OBSERVED' for p in output)
    market=sum(p['market_value_cents'] for p in output) if complete else None
    nav=money(state['cash_eur'])+market if complete else None
    return dict(positions=output,complete=complete,nav_eur=nav/100 if nav is not None else None,
        nav_after_reserve_eur=(nav-money(state['tax_reserve_eur']))/100 if nav is not None else None,
        unrealized_pnl_eur=sum(p['unrealized_pnl_cents'] for p in output)/100 if complete else None,
        region_weights={key:sum(p['market_value_cents'] for p in output if p['region']==key)/nav for key in state['regions']} if complete and nav>0 else {},
        definition='NAV = efectivo (incluye reserva segregada) + cotizaciones observadas convertidas a EUR. Resta de reserva se presenta aparte, sin doble descuento. No son precios ejecutables; si falta una posición, no se publica NAV total.')
