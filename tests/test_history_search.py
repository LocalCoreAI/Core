from fastapi.testclient import TestClient

from backend.app import create_app
from test_agent import fake_engine, completed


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


def test_a_search_can_cover_both_modes_and_the_archive(tmp_path):
    """The app counts and lists from this one answer, so nothing may be left out by mode or archive."""
    from test_core_agent import completed, engine, script
    _, respond = script(*(completed(answer="Noted.") for _ in range(3)))
    folder = tmp_path / "work"
    folder.mkdir()
    with TestClient(create_app(tmp_path / "s.db", transport=engine(respond)), base_url="http://localhost") as api:
        ids = [api.post("/api/conversations", json=body).json()["id"] for body in ({}, {"kind": "core", "folder": str(folder)}, {})]
        for chat, text in zip(ids, ("February 15 in Thread", "February 15 in Core", "February 15 put away")):
            assert api.post(f"/api/conversations/{chat}/generate", json={"content": text}).status_code == 200
        api.post(f"/api/conversations/{ids[2]}/archive?archived=true").raise_for_status()

        def found(**scope):
            return set(api.post("/api/history/search", json={"text": "February 15"} | scope).json())
        assert found(archived=None) == set(ids) and found() == set(ids[:2]) and found(archived=True) == {ids[2]}
