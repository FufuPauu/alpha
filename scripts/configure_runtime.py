"""Persist local resource mode or route the desktop launcher to a private remote URL."""
import argparse
import json
from pathlib import Path
from uuid import uuid4

from finding_alphas.runtime import ROOT,runtime_profile


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode',choices=['low','balanced'])
    location=parser.add_mutually_exclusive_group()
    location.add_argument('--remote-url')
    location.add_argument('--local',action='store_true')
    args=parser.parse_args()
    if not (args.mode or args.remote_url or args.local):
        parser.error('Indica --mode, --remote-url o --local.')
    path=ROOT/'.runtime'/'runtime-profile.json'
    saved=json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    if args.mode:
        saved['mode']=args.mode
    if args.remote_url:
        # Validate before changing a persisted launch destination.
        runtime_profile({'ALPHAS_REMOTE_URL':args.remote_url},root=ROOT)
        saved['remote_url']=args.remote_url
    elif args.local:
        saved.pop('remote_url',None)
    path.parent.mkdir(exist_ok=True)
    temporary=path.with_name('runtime-profile-'+uuid4().hex+'.tmp')
    temporary.write_text(json.dumps(saved,indent=2)+'\n',encoding='utf-8')
    temporary.replace(path)
    profile=runtime_profile({},root=ROOT)
    print(json.dumps(dict(mode=profile['mode'],workers=profile['workers'],numeric_threads=profile['numeric_threads'],
                         launch='remote' if profile['remote_url'] else 'local',restart_required=True)))


if __name__=='__main__':
    main()
