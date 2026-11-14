"""Small source identity shared by the hidden launcher and its local server."""
from hashlib import sha256
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]


def build_id(root=ROOT):
    files=[Path(root)/"main.py"] if (Path(root)/"main.py").exists() else []
    for name in ("api","financial_core","data","data_engine","feature_factory","alpha_generator","backtesting","portfolio_optimizer","database","layers","valuation","validation","subjectivity","config","reports","utils","scripts","web"):
        folder=Path(root)/name
        for suffix in ("*.py","*.js","*.css","*.html"):
            files.extend(folder.glob(suffix))
    digest=sha256()
    for file in sorted(files):
        digest.update(str(file.relative_to(root)).replace("\\","/").encode())
        digest.update(file.read_bytes())
    return digest.hexdigest()[:20]
