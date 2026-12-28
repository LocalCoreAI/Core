import json
import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.artifacts import criteria, changes
from backend.sandbox import wasi_installed
from test_agent import fake_engine, call, completed


def test_review_text_and_diff():
    assert criteria("Task:\n1. Do it\n~~~py\npass\n~~~\n- [ ] Check it\n- Do it") == ["Do it","Check it"]
    assert criteria("Sort the list. Preserve ties. Ignore blanks.")==["Sort the list.","Preserve ties.","Ignore blanks."]
    data=changes({"passing":{"a.py":"pass","old.txt":"x"},"files":{"a.py":"pass\n","new.txt":""}})
    assert "No newline" in data["a.py"] and "-x" in data["old.txt"] and "added" in data["new.txt"]


@pytest.mark.skipif(not wasi_installed(), reason="requires Windows WASI")
def test_review_and_restore(tmp_path):
    ops=iter([dict(operation="write",text="def value(): return 7"),dict(operation="test"),None,
              dict(operation="patch",find="return 7",text="return 8"),None,
              dict(operation="read"),None])
    def respond(body):
        op=next(ops)
        return completed(call("workspace",json.dumps(op),str(id(op)))) if op else completed(answer="Done")
    with TestClient(create_app(tmp_path/"scratch.db",transport=fake_engine(respond)),base_url="http://localhost") as api:
        def chat():
            return "/api/conversations/"+api.post("/api/conversations").json()["id"]
        url=chat()
        payload=dict(content="Use workspace\n- Return seven",tools=["workspace"],allow_execution=True,
                     settings={"verification":"local","agent":{"rounds":6}},
                     verification_tests="from candidate import value\ndef test_value(): assert value()==7")
        api.post(url+"/generate",json=payload).raise_for_status()
        run=api.get(url).json()["messages"][-1]["id"]
        payload.update(resume_run=run,content="Change the value to eight")
        api.post(url+"/generate",json=payload).raise_for_status()
        run=api.get(url).json()["messages"][-1]["id"]
        key="/artifacts/"+run
        task=url+key
        data=api.get(task+"/inspect").json()
        assert "return 8" in data["changes"].get("candidate.py",""),str(data)
        assert not data["events"]
        review=dict(revision=data["revision"],index=1,reviewed=True)
        assert api.post(chat()+key+"/review",json=review).status_code==404
        assert api.post(task+"/review",json=dict(review,revision="0"*64)).status_code==409
        assert api.post(task+"/review",json=dict(review,index=9)).status_code==409
        for state in (True,True,False,True):
            assert api.post(task+"/review",json=dict(review,reviewed=state)).json()==([1] if state else [])
        payload.update(content="Read the file",resume_run=run,resume_passing=True)
        api.post(url+"/generate",json=payload).raise_for_status()
        new=api.get(url).json()["messages"][-1]
        restored=api.get(url+"/artifacts/"+new["id"]+"/inspect").json()
        assert [step["kind"] for step in new["context"]["steps"]]==["inspect","edit","check","answer"]
        assert "return 7" in new["tool_runs"][0]["output"]
        assert restored["files"]==data["passing"] and not restored["changes"]
        assert not restored.get("reviewed") and not restored["events"]
        assert api.get(task).json()=={k:v for k,v in dict(data,reviewed=[1]).items() if k!="changes"}


def test_history_search_is_scoped_and_literal(tmp_path):
    with TestClient(create_app(tmp_path/"search.db",transport=fake_engine(lambda body:completed(answer="Found 10%_units"))),base_url="http://localhost") as api:
        project=api.post("/api/projects",json={"name":"Personal finance"}).json()["id"]
        url="/api/conversations/"+api.post("/api/conversations?project="+project).json()["id"]
        api.post(url+"/generate",json={"content":"Where is 10%_units?"}).raise_for_status()
        def search(**kwargs):
            return api.post("/api/history/search",json=dict(text="10%_UNITS",**kwargs)).json()
        assert not search()
        assert not search(project=project,archived=True)
        rows=api.get(url).json()["messages"]
        assert search(project=project)[url.split("/")[-1]]==dict(snippet="Found 10%_units",messages=[m["id"] for m in rows[::-1]])
        api.post(url+"/archive?archived=true").raise_for_status()
        assert not search(project=project)
        assert search(project=project,archived=True)
        assert api.post("/api/history/search",json={"text":" "}).status_code==422


def test_summary_keeps_topic_coverage():
    from backend.budget import recap_of
    from test_context_regressions import message
    user=message("old","Build a timer\nWe decided on minutes\n~~~\nNever include this example\n~~~\nPending sound settings\nSee notes.md\n"+"Must be offline\n"*8)
    notes=recap_of([user,message("reply","Use unrelated guidance","assistant")])
    assert all(term in notes for term in ("timer","minutes","sound","notes.md","offline"))
    assert "example" not in notes and "unrelated" not in notes
