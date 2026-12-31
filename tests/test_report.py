"""The crash log helps to find a bug and gives away nothing about the person."""
import importlib.util
from pathlib import Path

from backend import managed


def runtime():
    spec = importlib.util.spec_from_file_location("core_runtime", Path(__file__).parents[1]/"runtime.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_crash_log_keeps_places_and_leaves_out_words(tmp_path):
    record = runtime().record
    try:
        raise ValueError("my diary says hello")
    except ValueError as exc:
        record(tmp_path, "service", exc)
    record(tmp_path, "window closed with code 0xc0000005")
    log = (tmp_path/"crash.log").read_text("utf8")
    assert "ValueError" in log and "test_report.py:" in log and "0xc0000005" in log
    assert "diary" not in log and str(Path.home()) not in log
    (tmp_path/"crash.log").write_text("x"*300_000)
    record(tmp_path, "service")
    assert (tmp_path/"crash.log").stat().st_size < 1000


def test_polystrata_is_found_under_both_folder_names(tmp_path, monkeypatch):
    monkeypatch.setattr(managed.Path, "home", classmethod(lambda cls: tmp_path))
    assert managed.home() == tmp_path/"Core/PolyStrata/terminal"
    (tmp_path/"AI Harness/PolyStrata/terminal").mkdir(parents=True)
    assert managed.home() == tmp_path/"AI Harness/PolyStrata/terminal"
    (tmp_path/"Core/PolyStrata/terminal").mkdir(parents=True)
    assert managed.home() == tmp_path/"Core/PolyStrata/terminal"
