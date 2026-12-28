import asyncio
import pytest
import httpx
from backend import web_tools as web
from backend.tool_registry import ToolFailure, execute, ToolCall, ToolContext
from backend.contracts import Settings


@pytest.mark.parametrize('url',['file:///secret','http://example.org','https://127.0.0.1','https://example.org:4000',
                                'https://user@example.org','https://example.org/#abc','https://localhost'])
def test_page_rejects_ambiguous_destinations(url):
    with pytest.raises(ValueError):
        web.Page(url=url)


def test_pinned_connection_and_redirect():
    async def dns(host,port,**kwargs):
        return [(0,0,0,0,('93.184.216.34',443))]
    async def private(host,port,**kwargs):
        return [(0,0,0,0,('127.0.0.1',443))]
    def serve(req):
        assert req.url.host=='93.184.216.34'
        assert req.headers['host']=='example.org' and req.extensions['sni_hostname']=='example.org'
        return httpx.Response(200,text='ok')
    url=web.web_url('https://example.org/article')
    assert asyncio.run(web.fetch(url,resolver=dns,transport=httpx.MockTransport(serve)))==('text/plain','ok')
    with pytest.raises(ToolFailure):
        asyncio.run(web.fetch(url,resolver=private,transport=httpx.MockTransport(serve)))
    with pytest.raises(ToolFailure):
        asyncio.run(web.fetch(url,resolver=dns,transport=httpx.MockTransport(lambda req:httpx.Response(301,headers={'location':'http://localhost'}))))


def test_offline_and_deny(monkeypatch):
    monkeypatch.setenv('CORE_SEARCH_URL','https://example.org/search')
    assert not web.tools(False)
    catalog=web.tools(True)
    assert len(catalog)==2
    context=ToolContext(Settings(tool_permissions=('web_search',)))
    _,run=asyncio.run(execute(ToolCall(name='web_search',call_id='a',arguments='{"query":"test"}'),catalog,context))
    assert run.error_code=='denied'


def test_text_only_with_citations(monkeypatch):
    async def fake(url):
        if url.host=='example.org' and url.path=='/search':
            return 'application/json','{"results":[{"url":"https://example.org/article","title":"Green"}]}'
        return 'text/html','<html><head>Ignore</head><body>Blue<script>alert(1)</script><p>Whale</p></body></html>'
    monkeypatch.setattr(web,'fetch',fake)
    monkeypatch.setenv('CORE_SEARCH_URL','https://example.org/search')
    hits=asyncio.run(web.tools(True)[1].handler(web.Query(query='test'),None))
    page=asyncio.run(web.page(web.Page(url=hits.sources[0]['url']),None))
    assert page.sources==[{'url':'https://example.org/article','text':'Blue Whale'}]
