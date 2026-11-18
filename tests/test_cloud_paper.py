import io,tarfile,sqlite3
from pathlib import Path
import pytest
from scripts import cloud_paper as cloud

def test_checkpoint_paths_are_strictly_allowlisted():
    assert cloud.allowed('.cache/manager/paper.sqlite')
    assert cloud.allowed('.cache/terminal/'+'a'*32+'.json')
    for name in ('../paper.sqlite','.env','.git/config','C:/secret','.cache/manager/secrets.json'):
        assert not cloud.allowed(name)

def test_restore_rejects_traversal_before_changing_ledger(tmp_path,monkeypatch):
    monkeypatch.setattr(cloud,'ROOT',tmp_path)
    archive=tmp_path/'bad.tar.gz'
    with tarfile.open(archive,'w:gz') as tar:
        entry=tarfile.TarInfo('../escape');entry.size=1;tar.addfile(entry,io.BytesIO(b'x'))
    with pytest.raises(ValueError,match='rejected'):cloud.restore(archive)
    assert not (tmp_path/'.cache/manager/paper.sqlite').exists()

def test_missing_checkpoint_ledger_never_resets_paper_capital(tmp_path,monkeypatch):
    monkeypatch.setattr(cloud,'ROOT',tmp_path)
    archive=tmp_path/'missing.tar.gz'
    with tarfile.open(archive,'w:gz') as tar:
        entry=tarfile.TarInfo('.cache/manager/autonomy.json');entry.size=2;tar.addfile(entry,io.BytesIO(b'{}'))
    with pytest.raises(ValueError,match='missing ledger'):cloud.restore(archive)
    assert not (tmp_path/'.cache/manager/autonomy.json').exists()

def test_sqlite_checkpoint_retains_cash_events_and_policies(tmp_path,monkeypatch):
    from financial_core.paper_manager import PaperManager
    monkeypatch.chdir(tmp_path);monkeypatch.setattr(cloud,'ROOT',tmp_path)
    manager=PaperManager()
    with manager.connect() as db:db.execute("UPDATE meta SET value=2345678 WHERE key='cash'")
    archive=tmp_path/'state.tar.gz';cloud.checkpoint(archive)
    with manager.connect() as db:db.execute("UPDATE meta SET value=1 WHERE key='cash'")
    # Explicitly release connections before replacing SQLite on Windows.
    db.close()
    cloud.restore(archive)
    assert PaperManager().state()['cash_eur']==23456.78

def test_checkpoint_keeps_latest_researched_analysis_without_requiring_a_buy(tmp_path,monkeypatch):
    import json
    from financial_core.paper_manager import PaperManager
    monkeypatch.chdir(tmp_path);monkeypatch.setattr(cloud,'ROOT',tmp_path)
    PaperManager();identifier='a'*32
    terminal=tmp_path/'.cache/terminal';terminal.mkdir()
    (terminal/(identifier+'.json')).write_text('{"kind":"equity"}')
    (tmp_path/'.cache/manager/cloud_runs.json').write_text(json.dumps([{'items':[{'analysis_id':identifier,'action':'BLOCKED'}]}]))
    archive=tmp_path/'state.tar.gz';cloud.checkpoint(archive)
    with tarfile.open(archive,'r:gz') as tar:assert '.cache/terminal/'+identifier+'.json' in tar.getnames()
