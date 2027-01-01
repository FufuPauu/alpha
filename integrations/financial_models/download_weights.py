"""Download pinned, explicitly selected inference weights, retaining model cards."""
import argparse
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path


ROOT=Path(__file__).resolve().parents[2]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models",nargs="+")
    args=parser.parse_args()
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY","1")
    os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT","120")
    os.environ.setdefault("HF_HUB_DISABLE_XET","1")
    from huggingface_hub import snapshot_download
    catalog=json.loads((ROOT/"integrations/financial_models/catalog.json").read_text(encoding="utf-8"))
    for key in args.models or catalog["models"]:
        spec=catalog["models"][key]
        target=ROOT/".runtime/financial-model-weights"/key
        print(json.dumps(dict(model=key,state="DOWNLOADING",repository=spec["repository"],revision=spec["revision"])),flush=True)
        snapshot_download(spec["repository"],revision=spec["revision"],local_dir=target,
            allow_patterns=spec["files"],max_workers=3)
        manifest=dict(repository=spec["repository"],revision=spec["revision"],license=spec["license"],
            downloaded_at=datetime.now(timezone.utc).isoformat(),files={})
        for name in spec["files"]:
            path=target/name
            if not path.is_file():raise FileNotFoundError(path)
            digest=hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda:stream.read(4*1024*1024),b""):digest.update(block)
            manifest["files"][name]=dict(bytes=path.stat().st_size,sha256=digest.hexdigest())
        (target/"download-manifest.json").write_text(json.dumps(manifest,indent=2),encoding="utf-8")
        print(json.dumps(dict(model=key,state="WEIGHTS_READY",bytes=sum(v["bytes"] for v in manifest["files"].values()))),flush=True)


if __name__=="__main__":main()
