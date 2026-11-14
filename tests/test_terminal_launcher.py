"""The launcher must reuse its server and must never stop a foreign process."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from scripts import terminal_runtime as runtime


def test_current_runtime_is_reused_without_spawning(monkeypatch):
    observed=dict(build="current",pid=123)
    monkeypatch.setattr(runtime,"health",lambda:observed)
    monkeypatch.setattr(runtime.subprocess,"Popen",lambda *a,**k:pytest.fail("A healthy current instance was spawned again"))
    assert runtime.ensure_runtime("current") is observed


def test_busy_runtime_is_preserved_during_update(monkeypatch,tmp_path):
    observed=dict(build="previous",pid=123,active_analyses=1)
    monkeypatch.setattr(runtime,"FOLDER",tmp_path)
    monkeypatch.setattr(runtime,"health",lambda:observed)
    monkeypatch.setattr(runtime,"own_server",lambda _:pytest.fail("In-progress analysis was interrupted"))
    assert runtime.ensure_runtime("current") is observed


def test_windows_venv_listener_is_verified_by_cwd_not_shim_path(monkeypatch):
    class Process:
        def __init__(self,pid):self.pid=pid
        def cwd(self):return str(runtime.ROOT)
        def cmdline(self):return ["C:/Program Files/Python310/pythonw.exe","-m","uvicorn","api.app:app","--host","127.0.0.1","--port","8517"]
        def exe(self):return "C:/Program Files/Python310/pythonw.exe"
    fake=SimpleNamespace(Process=Process,Error=RuntimeError)
    monkeypatch.setitem(sys.modules,"psutil",fake)
    assert runtime.own_server({"pid":123}).pid==123
    monkeypatch.setattr(Process,"cwd",lambda _:str(runtime.ROOT.parent/"another-project"))
    assert runtime.own_server({"pid":123}) is None


def test_unverified_listener_is_not_terminated(monkeypatch,tmp_path):
    monkeypatch.setattr(runtime,"FOLDER",tmp_path)
    monkeypatch.setattr(runtime,"health",lambda:dict(build="previous",pid=123))
    monkeypatch.setattr(runtime,"own_server",lambda _:None)
    monkeypatch.setattr(runtime.subprocess,"Popen",lambda *a,**k:pytest.fail("Unknown occupied port must not trigger another process"))
    with pytest.raises(RuntimeError,match="no se puede verificar"):
        runtime.ensure_runtime("current")


def test_source_identity_includes_pipeline_consumed_by_api_but_excludes_qa_outputs(tmp_path):
    from utils.runtime_identity import build_id
    initial=build_id(tmp_path)
    engine=tmp_path/'backtesting'/'engine.py';engine.parent.mkdir();engine.write_text('VERSION=1',encoding='utf-8')
    after_engine=build_id(tmp_path)
    assert initial!=after_engine
    main=tmp_path/'main.py';main.write_text('VERSION=1',encoding='utf-8')
    assert build_id(tmp_path)!=after_engine
    source=build_id(tmp_path)
    qa=tmp_path/'reports'/'verification'/'sample.py';qa.parent.mkdir(parents=True);qa.write_text('QA=1',encoding='utf-8')
    assert build_id(tmp_path)==source
