"""Research diversity hints; never legal identity or accounting reconciliation."""
import re,unicodedata
from functools import lru_cache

@lru_cache(maxsize=65536)
def normalized_name(text):
    name=unicodedata.normalize('NFKD',text).casefold()
    name=re.sub(r'\b(?:class|clase|cl)\s+[a-z]\b','',name)
    return re.sub('[^a-z0-9]','',name)

def group_key(row):
    name=normalized_name(str(row.get('name') or ''))
    return 'name:'+name if len(name)>=8 else 'ticker:'+row['ticker']

def is_secondary(row):
    return bool(row.get('secondary_listing')) or row.get('exchange') in {'PNK','OQB','OQX'} or row['ticker'].endswith(('.F','.BE','.DU','.HA','.HM','.MU','.SG','.IL','.XC','.XD'))

def apply_visits(rows,visits):
    groups={}
    for row in rows:
        key=group_key(row);groups[key]=max(groups.get(key,0),visits.get(row['ticker'],0),visits.get(key,0))
    for row in rows:
        row['research_group']=group_key(row);row['research_visits']=groups[row['research_group']]
        row['research_group_note']='Name heuristic for exploration priority only; listings remain distinct and sources are not merged'

def record_visit(visits,row):
    visits[row['ticker']]=visits.get(row['ticker'],0)+1
    key=group_key(row);visits[key]=visits.get(key,0)+1
