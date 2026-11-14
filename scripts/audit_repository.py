"""Inventory code and optionally prune only unreferenced empty scaffold files."""
import argparse
import ast
from hashlib import sha256
import json
import os
from pathlib import Path
import re

ROOT=Path(__file__).resolve().parents[1]
EXCLUDED={".venv",".git","__pycache__",".cache",".local_models",".pytest_cache","results","node_modules","verification"}


def inventory():
    files=[]
    for directory,dirs,names in os.walk(ROOT):
        dirs[:]=[d for d in dirs if d not in EXCLUDED]
        files.extend(Path(directory)/name for name in names if name.endswith((".py",".md",".toml",".yml",".yaml")))
    sources={p:p.read_text(encoding="utf-8-sig",errors="replace") for p in files}
    modules={".".join(p.relative_to(ROOT).with_suffix("").parts):p for p in files if p.suffix==".py"}
    imported=set()
    placeholders=[]
    functional=[]
    for module,p in modules.items():
        tree=ast.parse(sources[p],filename=str(p))
        if p.name!="__init__.py" and (not tree.body or len(tree.body)==1 and ast.get_docstring(tree)=="Placeholder module."):
            placeholders.append((module,p))
        else:
            functional.append(str(p.relative_to(ROOT)))
        for node in ast.walk(tree):
            if isinstance(node,ast.Import):
                imported.update(n.name for n in node.names)
            elif isinstance(node,ast.ImportFrom):
                base=node.module or ""
                if node.level:
                    parent=module.split(".")[:-1]
                    base=".".join(parent[:len(parent)-node.level+1]+([base] if base else []))
                imported.add(base)
                imported.update(base+"."+n.name for n in node.names)
    candidates,retained=[],[]
    for module,path in placeholders:
        suffix=str(path.relative_to(ROOT)).replace("\\","/")
        needle=re.compile(r"(?<![A-Za-z0-9_])(?:"+re.escape(module)+"|"+re.escape(suffix)+r")(?![A-Za-z0-9_])")
        references=[str(other.relative_to(ROOT)) for other,text in sources.items() if other!=path and needle.search(text.replace("\\","/"))]
        row=dict(path=suffix,sha256=sha256(path.read_bytes()).hexdigest(),references=references)
        (retained if module in imported or references else candidates).append(row)
    return dict(python_files=len(modules),functional_or_package_files=functional,
                unreferenced_empty_scaffolding=candidates,referenced_scaffolding=retained,
                method="AST imports plus explicit module/path references in source/docs/config. Functional modules and __init__.py are retained; static analysis cannot prove all dynamic uses.")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--prune-empty-scaffolding",action="store_true")
    args=parser.parse_args()
    report=inventory()
    target=ROOT/"docs"/"CODE_INVENTORY.json"
    try:
        previous=json.loads(target.read_text(encoding="utf-8"))
    except (OSError,ValueError):
        previous={}
    deleted=[]
    if args.prune_empty_scaffolding:
        for item in report["unreferenced_empty_scaffolding"]:
            path=(ROOT/item["path"]).resolve()
            if not path.is_relative_to(ROOT) or path.name=="__init__.py" or sha256(path.read_bytes()).hexdigest()!=item["sha256"]:
                raise ValueError("Pruning target changed or escaped workspace")
            path.unlink()
            deleted.append(item["path"])
    report["deleted"]=deleted
    report["pruned_scaffold_total"]=sorted(set(previous.get("pruned_scaffold_total",[])+previous.get("deleted",[])+deleted))
    historical={v["path"]:v for v in previous.get("pruned_scaffold_manifest",[])}
    for batch,removed in ((previous.get("unreferenced_empty_scaffolding",[]),previous.get("deleted",[])),(report["unreferenced_empty_scaffolding"],deleted)):
        for item in batch:
            if item["path"] in removed:
                historical[item["path"]]=item
    report["pruned_scaffold_manifest"]=list(historical.values())
    report["python_files_remaining"]=report["python_files"]-len(deleted)
    target.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({k:len(report[k]) if isinstance(report[k],list) else report[k] for k in ("python_files","unreferenced_empty_scaffolding","referenced_scaffolding","deleted")}))


if __name__=="__main__":
    main()
