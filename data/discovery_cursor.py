"""Per-scope continuation state. Provider cursors are opaque, never URLs to visit."""
from datetime import datetime,timezone
from hashlib import sha256
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4
import re


def cursor_path(scope):
    root=Path('.cache/discovery_cursors')
    try:
        generation=json.loads((root/'current.json').read_text())['generation']
        if not isinstance(generation,str) or not re.fullmatch('[a-f0-9]{32}',generation):raise ValueError()
    except (OSError,ValueError,KeyError,TypeError):generation='default'
    return root/generation/(sha256(json.dumps(scope,sort_keys=True).encode()).hexdigest()+'.json')


def restart_traversal():
    """Change namespace atomically; old country cohorts cannot resume after reset."""
    root=Path('.cache/discovery_cursors');root.mkdir(parents=True,exist_ok=True)
    with NamedTemporaryFile(mode='w',encoding='utf8',dir=root,delete=False,suffix='.tmp') as stream:
        json.dump({'generation':uuid4().hex},stream);temporary=Path(stream.name)
    temporary.replace(root/'current.json')


def read_cursor(scope,*,reset=False):
    if reset:return None
    try:
        saved=json.loads(cursor_path(scope).read_text(encoding='utf8'))
        age=(datetime.now(timezone.utc)-datetime.fromisoformat(saved['saved_at'])).total_seconds()
        value=saved['cursor']
        if 0<=age<=7*86400 and isinstance(value,str) and 0<len(value)<=8192:return value
    except (OSError,ValueError,KeyError,TypeError):pass
    return None


def save_cursor(scope,batch):
    # Never advance after a partial transport failure: retry rather than skip.
    if not batch.get('request_succeeded'):return
    path=cursor_path(scope);path.parent.mkdir(parents=True,exist_ok=True)
    with NamedTemporaryFile(mode='w',encoding='utf8',dir=path.parent,delete=False,suffix='.tmp') as stream:
        json.dump(dict(cursor=batch.get('next_cursor'),saved_at=datetime.now(timezone.utc).isoformat()),stream)
        temporary=Path(stream.name)
    temporary.replace(path)
