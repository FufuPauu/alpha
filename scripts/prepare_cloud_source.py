"""Create a small, allowlisted deployment source bundle without data or credentials."""
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED,ZipFile

from finding_alphas.runtime import ROOT


def source_files(root):
    names=['Dockerfile','docker-compose.yml','.dockerignore','pyproject.toml','README.md','launcher.py',
        'scripts/configure_runtime.py','scripts/open_app.py','scripts/prepare_cloud_source.py',
        'scripts/verify_manager_preservation.py',
        'scripts/setup_financial_models.py','scripts/run_financial_models.py',
        'frontend/index.html','frontend/package.json','frontend/package-lock.json',
        'frontend/tsconfig.json','frontend/vite.config.ts','ops/compose.cloud.yml','ops/FREE_CLOUD.md']
    files={root/name for name in names if (root/name).is_file()}
    for directory in ['src','migrations','frontend/src','frontend/public','integrations/mcmcneuro','integrations/financial_models']:
        parent=root/directory
        if parent.exists():
            files.update(p for p in parent.rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.suffix!='.pyc')
    for path in files:
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError('A source file resolves outside the workspace.')
    return sorted(files)


def prepare(root,output):
    output.mkdir(parents=True,exist_ok=False)
    files=source_files(root)
    manifest={p.relative_to(root).as_posix():sha256(p.read_bytes()).hexdigest() for p in files}
    target=output/'finding-alphas-source.zip'
    with ZipFile(target,'x',compression=ZIP_DEFLATED,compresslevel=6) as archive:
        for p in files:
            archive.write(p,p.relative_to(root).as_posix())
        archive.writestr('source-manifest.json',json.dumps(manifest,indent=2))
    record=dict(archive=str(target),files=len(files),bytes=target.stat().st_size,
        sha256=sha256(target.read_bytes()).hexdigest(),scope='Source only: no DB, history, credentials, dependencies or build artifacts',
        status='PREPARED_NOT_DEPLOYED')
    (output/'source-package.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
    return record


if __name__=='__main__':
    directory=ROOT/'output'/'cloud'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    print(json.dumps(prepare(ROOT,directory),indent=2))
