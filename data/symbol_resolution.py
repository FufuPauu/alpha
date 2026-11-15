"""Resolve listing identities without guessing the company from a bare symbol."""
from concurrent.futures import ThreadPoolExecutor
import re
import yfinance as yf


def resolve_symbols(symbols):
    def resolve(raw):
        value=raw.strip().upper()
        if not re.fullmatch(r'[A-Z0-9^][A-Z0-9.\-]{0,24}',value):
            raise ValueError('Invalid symbol')
        try:
            quotes=yf.Search(value,max_results=30).quotes
            choices={q['symbol']:dict(ticker=q['symbol'],name=q.get('shortname') or q.get('longname') or q['symbol'],
                exchange=q.get('exchange'),source='Yahoo Finance symbol search') for q in quotes
                if q.get('quoteType')=='EQUITY' and (q.get('symbol','').upper()==value or q.get('symbol','').upper().split('.')[0]==value)}
            # Qualified listing is explicit; a bare symbol can belong to several issuers.
            if '.' in value and value in choices:choices={value:choices[value]}
            rows=list(choices.values())
            return dict(input=raw,status='RESOLVED' if len(rows)==1 else 'AMBIGUOUS' if rows else 'NOT_FOUND',
                        ticker=rows[0]['ticker'] if len(rows)==1 else None,choices=rows)
        except Exception as exc:
            return dict(input=raw,status='UNAVAILABLE',choices=[],reason=type(exc).__name__)
    with ThreadPoolExecutor(max_workers=4) as pool:return list(pool.map(resolve,symbols))
