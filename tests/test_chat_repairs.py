"""Regressions observed in desktop chat, with no live model required."""
import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.contracts import Settings
from backend.python_tool import answer_arguments, has_embedded_tests
from backend.tool_routing import select_tools, match_request, excludes_execution
from backend.knowledge import retrieve
from benchmarks.run import grade


@pytest.mark.parametrize("prompt,expected",[
    ("Calculate 7!", "5040"),
    ("Calculate 0!", "1"),
    ("What is 5! + 3?", "123"),
    ("Calculate -7 // 3", "-3"),
    ("Calculate 2(3 + 4)", "14"),
    ("Calculate log10(100)", "≈ 2"),
    ("Calculate 12.5% of 400", "50"),
    ("Convert 16 centimetres to mm", "160 mm"),
    ("Convert 32 ° F into °C", "0 °C"),
    ("Convert RGB to uppercase #RRGGBB. One per line.\n21,222,218\n0,15,255","#15DEDA\n#000FFF"),
    ("Convert RGB to lowercase hex: 0, 128, 255","#0080ff"),
    ("/rgb 255,255,255\n0,0,0","#FFFFFF\n#000000"),
])
def test_chat(tmp_path,prompt,expected):
    def fail(_):
        pytest.fail("unexpected provider request")
    with TestClient(create_app(tmp_path/"scratch.db",transport=httpx.MockTransport(fail)),
                    base_url="http://localhost") as client:
        chat = client.post("/api/conversations").json()["id"]
        url = "/api/conversations/"+chat
        client.post(url+"/generate",json={"content":prompt,"settings":{"verification":"local"}}).raise_for_status()
        message=client.get(url).json()["messages"][-1]
        assert message["content"]==expected
        assert message["metrics"]["inference_rounds"]["value"]==0


@pytest.mark.parametrize("text",["What is 2026-12-24?", "Convert 3 ML to mL", "Calculate 3!!",
                                "Convert RGB to hex: -1,0,0", "Convert RGB to hex and sort: 5,6,7"])
def test_no_ambiguous_shortcuts(text):
    assert not match_request(text)


@pytest.mark.parametrize("text",["Write Python. No Python execution.", "Write Python. Don’t run it.",
        "Write Python. Don't guess or use Python.","Write a function in Python. No tools.",
        "Write Python. "+"a "*2500+"Do not execute."])
def test_exclusions_survive_explicit_and_discovery(text):
    assert excludes_execution(text)
    selection=asyncio.run(select_tools(text,None,Settings(verification="local"),("python","workspace"),True))
    assert not selection.answer_tool
    assert not any(t.permission=="sandbox_python" for t in selection.offered)


def test_gui_request_keeps_window():
    selection=asyncio.run(select_tools("Build a Python game with tkinter.",None,Settings(),(),True))
    assert not selection.answer_tool and selection.check_notice


def test_code_blocks_and_comments():
    f=chr(96)*3
    text=f+"bash\npython demo.py\n"+f+"\n"+f+"python3\r\nx=1\r\n"+f+"\r\n"
    assert answer_arguments(text)=={"code":"x=1"}
    assert not has_embedded_tests("# TestCase\nprint('TestCase')")
    assert has_embedded_tests("def test_sum(): pass")


def test_retrieval_boundary():
    docs=[dict(name="work",body="x "*448+"CC-95 approved",kind="file")]
    assert "CC-95 approved" in retrieve(docs,"CC-95")[0]


def test_exact_grading():
    assert not grade(".5",{"expected":"5"})
    assert not grade("A B",{"expected":"AB"})
    assert not grade('{"a":0,"a":1}',{"expected_json":{"a":1}})

