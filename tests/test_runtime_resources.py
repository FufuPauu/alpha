"""Resource control preserves the control lane; remote shortcuts never start a writer."""
import json
from pathlib import Path
import runpy
import sys

import pytest

from finding_alphas.runtime import ROOT,THREAD_VARIABLES,configure_environment,runtime_profile
from zipfile import ZipFile


def test_low_profile_limits_numeric_pools_and_keeps_a_control_lane(tmp_path):
    (tmp_path/'.runtime').mkdir()
    (tmp_path/'.runtime/runtime-profile.json').write_text(json.dumps({'mode':'low'}))
    env={'OPENBLAS_NUM_THREADS':'32'}
    profile=configure_environment(env,root=tmp_path)
    assert profile['workers']==2 and profile['numeric_threads']==1
    assert env['ALPHAS_WORKERS']=='2'
    assert {env[key] for key in THREAD_VARIABLES}=={'1'}


def test_explicit_project_limits_override_saved_profile(tmp_path):
    env={'ALPHAS_RESOURCE_MODE':'low','ALPHAS_WORKERS':'4','ALPHAS_NUMERIC_THREADS':'2'}
    profile=configure_environment(env,root=tmp_path)
    assert profile['workers']==4 and profile['numeric_threads']==2
    assert env['MKL_NUM_THREADS']=='2'
    with pytest.raises(ValueError):
        runtime_profile({'ALPHAS_RESOURCE_MODE':'unknown'},root=tmp_path)


@pytest.mark.parametrize('url',['https://alphas.example/','http://127.0.0.1:8518/','http://localhost:8518/'])
def test_remote_urls_require_transport_protection_or_loopback(url,tmp_path):
    assert runtime_profile({'ALPHAS_REMOTE_URL':url},root=tmp_path)['remote_url']==url


@pytest.mark.parametrize('url',['http://remote.example/','file:///private/data','https://user:password@alphas.example/'])
def test_remote_shortcuts_reject_plain_remote_http_and_embedded_credentials(url,tmp_path):
    with pytest.raises(ValueError):
        runtime_profile({'ALPHAS_REMOTE_URL':url},root=tmp_path)


@pytest.mark.parametrize('background',[False,True])
def test_remote_launcher_never_bootstraps_database_or_starts_a_local_worker(monkeypatch,background):
    namespace=runpy.run_path(str(ROOT/'scripts/open_app.py'))
    main=namespace['main']
    monkeypatch.setenv('ALPHAS_REMOTE_URL','https://alphas.example/')
    monkeypatch.setattr(sys,'argv',['open_app.py']+(['--background'] if background else []))
    opened=[]
    monkeypatch.setattr(namespace['webbrowser'],'open',opened.append)
    def forbidden(*args,**kwargs):
        raise AssertionError('Remote mode must not start local services')
    main.__globals__['_bootstrap']=forbidden
    main.__globals__['_ready']=forbidden
    monkeypatch.setattr(namespace['subprocess'],'Popen',forbidden)
    monkeypatch.setattr(namespace['subprocess'],'run',forbidden)
    main()
    assert opened==([] if background else ['https://alphas.example/'])


def test_cloud_source_package_excludes_credentials_history_dependencies_and_backups(tmp_path):
    module=runpy.run_path(str(ROOT/'scripts/prepare_cloud_source.py'))
    root=tmp_path/'source';root.mkdir()
    for name in ['Dockerfile','src/finding_alphas/config.py','frontend/src/main.tsx',
                 '.env','.runtime/database.url','output/backup.dump','frontend/node_modules/private.js','frontend/dist/private.js']:
        path=root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('fixture')
    record=module['prepare'](root,tmp_path/'package')
    with ZipFile(record['archive']) as archive:
        assert set(archive.namelist())=={'Dockerfile','src/finding_alphas/config.py','frontend/src/main.tsx','source-manifest.json'}
    assert record['status']=='PREPARED_NOT_DEPLOYED'
