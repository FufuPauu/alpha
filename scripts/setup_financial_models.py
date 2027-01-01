"""Reproduce the six complete pinned sources and isolated financial runtime."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
FOLDER=ROOT/"integrations/financial_models"


def run(*command):
    subprocess.run([str(v) for v in command],cwd=ROOT,check=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources-only",action="store_true")
    parser.add_argument("--download-weights",action="store_true")
    args=parser.parse_args()
    catalog=json.loads((FOLDER/"catalog.json").read_text(encoding="utf-8"))
    receipts={}
    for key,spec in catalog["repositories"].items():
        target=ROOT/".runtime/vendor"/spec["folder"]
        if not target.exists():
            target.parent.mkdir(parents=True,exist_ok=True)
            run("git","clone","--no-checkout",spec["repository"]+".git",target)
            run("git","-C",target,"checkout","--detach",spec["commit"])
        actual=subprocess.check_output(["git","-C",str(target),"rev-parse","HEAD"],text=True).strip()
        if actual!=spec["commit"]:raise ValueError("Different existing checkout: "+str(target))
        names=subprocess.check_output(["git","-C",str(target),"ls-files","-z"]).decode().split("\0")
        files={}
        for name in filter(None,names):
            path=target/name
            if not path.is_file():raise FileNotFoundError(path)
            files[name]=hashlib.sha256(path.read_bytes()).hexdigest()
        receipts[key]=dict(repository=spec["repository"],commit=actual,files=files,file_count=len(files))
    receipt=ROOT/".runtime/financial-model-sources.json"
    receipt.write_text(json.dumps(receipts,indent=2),encoding="utf-8")
    print(json.dumps(dict(sources={k:v["file_count"] for k,v in receipts.items()},scope="COMPLETE_PINNED_WORKING_TREES")))
    if args.sources_only:return
    uv=ROOT/".runtime/tools/uv/bin/uv.exe"
    if not uv.is_file():run(sys.executable,"-m","pip","install","--target",ROOT/".runtime/tools/uv","uv==0.11.10")
    base=ROOT/".runtime/tools/python/cpython-3.11.15-windows-x86_64-none/python.exe"
    if not base.is_file():run(uv,"python","install","3.11.15","--install-dir",ROOT/".runtime/tools/python","--no-bin")
    env=ROOT/".runtime/financial-models";python=env/"Scripts/python.exe"
    if not python.is_file():run(uv,"venv",env,"--python",base)
    run(uv,"pip","install","--python",python,"-r",FOLDER/"requirements.txt")
    if args.download_weights:run(python,FOLDER/"download_weights.py")


if __name__=="__main__":main()
