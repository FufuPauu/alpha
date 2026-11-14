from datetime import date
from data.company_discovery import discover,balanced_sample
from data.hub_api import HubMarketClient

def test_primary_listing_country_identity_and_mappings_are_not_guessed():
    class Client:
        def screener(self,countries,**kw):
            region='USA' if countries==('US',) else 'EUROPE' if 'FR' in countries else 'EMERGING'
            country={'USA':'US','EUROPE':'FR','EMERGING':'CN'}[region];mic={'USA':'XNYS','EUROPE':'XPAR','EMERGING':'XHKG'}[region]
            good=dict(isPrimary=True,instrumentId=region,symbol='700' if region=='EMERGING' else region,country=country,mic=mic,asOf=date.today().isoformat(),fundamentals={'roe':.2},marketCapEur=1e9)
            return dict(rows=[good,dict(good,isPrimary=False),dict(good,country='JP')],sources=[],complete=False,total_reported=200,next_cursor_available=True)
    r=discover(client=Client());assert len(r['items'])==3 and r['region_counts']=={'EUROPE':1,'USA':1,'EMERGING':1}
    assert next(i for i in r['items'] if i['region']=='EMERGING')['ticker']=='0700.HK'
    assert r['rejected']['duplicate_company']==6  # Three cap bands per region.
    sample=balanced_sample(r['items'],10)
    assert sample['quotas']=={'EUROPE':6,'USA':3,'EMERGING':1} and sample['shortfall']=={'EUROPE':5,'USA':2,'EMERGING':0}

def test_cursor_is_followed_instead_of_repeating_first_page():
    class Client(HubMarketClient):
        def __init__(self):self.calls=[]
        def get(self,path,params,**kwargs):
            self.calls.append(params)
            return dict(status='OK',payload={'total':2,'nextCursor':'next' if 'cursor' not in params else None},data=[{'instrumentId':len(self.calls)}])
    c=Client();r=c.screener(['US'],pages=2)
    assert c.calls[1]['cursor']=='next' and len(r['rows'])==2 and r['complete']

def test_research_sample_keeps_regional_quotas_and_small_mid_breadth():
    rows=[dict(ticker=region+str(i),region=region,capitalization_group='LARGE' if i<10 else 'SMALL_MID') for region in ('EUROPE','USA','EMERGING') for i in range(12)]
    sample=balanced_sample(rows,10)
    assert len(sample['items'])==10 and sample['small_mid_shortfall']==0
    assert sum(r['capitalization_group']=='SMALL_MID' for r in sample['items'])==2


def test_cap_limits_are_applied_before_pagination_not_to_a_truncated_top_list():
    class Client:
        calls=[]
        def screener(self,countries,**kwargs):
            self.calls.append(kwargs)
            return dict(rows=[],sources=[],complete=True,total_reported=0,next_cursor_available=False)
    client=Client()
    discover(client=client,filters={'min_cap_eur':50e6,'max_cap_eur':100e6})
    assert len(client.calls)==3
    assert all(c['cap_range']==(50e6,100e6) for c in client.calls)


def test_unbounded_large_cap_transport_does_not_send_a_fake_maximum():
    class Client(HubMarketClient):
        def __init__(self):self.calls=[]
        def get(self,path,params,**kwargs):
            self.calls.append(params)
            return dict(status='OK',payload={'total':0,'nextCursor':None},data=[])
    c=Client();c.screener(['US'],pages=1,cap_range=(10e9,None))
    assert c.calls[0]['minMarketCap']==10e9 and 'maxMarketCap' not in c.calls[0]


def test_country_selection_is_pushed_to_provider_without_changing_regional_policy():
    class Client:
        calls=[]
        def screener(self,countries,**kwargs):
            self.calls.append(countries)
            return dict(rows=[],sources=[],complete=True,total_reported=0,next_cursor_available=False)
    client=Client();r=discover(client=client,filters={'countries':['ES','US']})
    assert set(client.calls)=={('ES',),('US',)}
    assert r['region_targets']=={'EUROPE':.6,'USA':.3,'EMERGING':.1}
