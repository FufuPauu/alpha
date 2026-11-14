"""Exercise the actual resource URLs in HTML, not guessed JavaScript paths."""
from html.parser import HTMLParser
from fastapi.testclient import TestClient
from api.app import create_app


class Resources(HTMLParser):
    def __init__(self):
        super().__init__();self.items=[]
    def handle_starttag(self,tag,attrs):
        values=dict(attrs)
        if tag=="script" and values.get("src"):self.items.append(("javascript",values["src"]))
        if tag=="link" and values.get("rel")=="stylesheet":self.items.append(("css",values["href"]))


def test_every_stylesheet_and_script_referenced_by_entry_page_is_served():
    with TestClient(create_app()) as client:
        response=client.get("/")
        assert response.status_code==200
        assert response.headers["cache-control"]=="no-store"
        parser=Resources();parser.feed(response.text)
        assert len(parser.items)>=4
        for kind,path in parser.items:
            assert path.startswith("/"),path
            assert "?v=" in path,path
            resource=client.get(path)
            assert resource.status_code==200,(path,resource.status_code)
            assert kind in resource.headers["content-type"],(path,resource.headers)
            assert len(resource.content)>100,(path,len(resource.content))
            assert not resource.content.lstrip().startswith(b"<!doctype html>"),path
