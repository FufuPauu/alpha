"""Install a portable CPU reasoner inside this project; no system service.

Official llama.cpp release + official Qwen GGUF, with SHA256 verification.
The model (~1.1GB) and binaries are ignored artifacts, not source dependencies.
"""
from hashlib import sha256
from pathlib import Path
import json
import zipfile
import requests

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT/".local_models"
REPO = "Qwen/Qwen2.5-7B-Instruct-GGUF"
PREFIX = "qwen2.5-7b-instruct-q4_k_m"


def download(url, path, expected=None):
    if path.exists() and expected and sha256(path.read_bytes()).hexdigest() == expected:
        return
    digest = sha256()
    temporary = path.with_suffix(path.suffix+".partial")
    with requests.get(url, stream=True, timeout=(15, 60)) as response:
        response.raise_for_status()
        size = int(response.headers.get("Content-Length", 0))
        done = 0
        report = 0
        with temporary.open("wb") as file:
            for block in response.iter_content(4*1024*1024):
                file.write(block)
                digest.update(block)
                done += len(block)
                if done-report > 100_000_000:
                    print(f"Download {path.name}: {done/1e6:.0f}MB / {size/1e6:.0f}MB", flush=True)
                    report = done
    if expected and digest.hexdigest() != expected:
        raise ValueError("SHA256 verification failed; partial file retained")
    temporary.replace(path)


def main():
    TARGET.mkdir(exist_ok=True)
    releases = requests.get("https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10", timeout=20)
    releases.raise_for_status()
    asset = next(a for r in releases.json() for a in r["assets"] if "bin-win-cpu-x64.zip" in a["name"])
    archive = TARGET/asset["name"]
    binary_sha = (asset.get("digest") or "").removeprefix("sha256:") or None
    download(asset["browser_download_url"], archive, binary_sha)
    binary_dir = TARGET/"llama"
    binary_dir.mkdir(exist_ok=True)
    with zipfile.ZipFile(archive) as zipped:
        for name in zipped.namelist():
            if not (binary_dir/name).resolve().is_relative_to(binary_dir.resolve()):
                raise ValueError("Invalid archive path")
        zipped.extractall(binary_dir)
    metadata = requests.get(f"https://huggingface.co/api/models/{REPO}?blobs=true", timeout=20)
    metadata.raise_for_status()
    blobs = sorted([r for r in metadata.json()["siblings"] if r["rfilename"].startswith(PREFIX) and r["rfilename"].endswith(".gguf")],key=lambda r:r["rfilename"])
    if not blobs:
        raise ValueError("Published model file not found")
    checksums={}
    for blob in blobs:
        filename=blob["rfilename"]
        model_sha = blob.get("lfs", {}).get("sha256")
        if not model_sha:
            raise ValueError("No published model SHA256 available")
        download(f"https://huggingface.co/{REPO}/resolve/main/{filename}", TARGET/filename, model_sha)
        checksums[filename]=model_sha
    executable = next(binary_dir.rglob("llama-server.exe"))
    config = dict(executable=str(executable), model_path=str(TARGET/blobs[0]["rfilename"]), model_id=REPO,
                  model_sha256=checksums, binary_sha256=binary_sha, host="127.0.0.1", port=18765)
    (TARGET/"analyst.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    print("Local analyst installed. Run python scripts/run_local_analyst.py", flush=True)


if __name__ == "__main__":
    main()
