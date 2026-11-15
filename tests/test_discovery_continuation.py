import pytest
from data.hub_api import HubMarketClient
from data.discovery_cursor import read_cursor,save_cursor,cursor_path


def test_cursor_progress_is_separated_by_query_and_not_advanced_on_failure(monkeypatch,tmp_path):
    monkeypatch.chdir(tmp_path)
    scope=dict(countries=['ES'],direction='desc',cap_range=[50e6,2e9])
    save_cursor(scope,dict(request_succeeded=True,next_cursor='page2'))
    assert read_cursor(scope)=='page2'
    assert read_cursor(dict(scope,direction='asc')) is None
    assert read_cursor(scope,reset=True) is None
    save_cursor(scope,dict(request_succeeded=False,next_cursor='page3'))
    assert read_cursor(scope)=='page2'
    save_cursor(scope,dict(request_succeeded=True,next_cursor=None))
    assert read_cursor(scope) is None


def test_provider_continues_from_saved_position_and_rejects_repeated_cursor():
    class Client(HubMarketClient):
        def __init__(self):self.calls=[]
        def get(self,path,params,**kwargs):
            self.calls.append(params)
            return dict(status='OK',payload={'total':1000,'nextCursor':'page3'},data=[{'instrumentId':3}])
    c=Client();result=c.screener(['US'],pages=1,start_cursor='page2')
    assert c.calls[0]['cursor']=='page2' and result['next_cursor']=='page3'
    assert result['resumed'] and result['request_succeeded']
    with pytest.raises(ValueError,match='Repeated'):c.screener(['US'],pages=1,start_cursor='page3')


def test_corrupt_saved_cursor_does_not_break_the_next_search(monkeypatch,tmp_path):
    monkeypatch.chdir(tmp_path);scope={'countries':['FR']}
    path=cursor_path(scope);path.parent.mkdir(parents=True);path.write_text('not json')
    assert read_cursor(scope) is None
