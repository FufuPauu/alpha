from dataclasses import dataclass, field
from pathlib import Path
import os
from .runtime import runtime_profile


ROOT = Path(__file__).resolve().parents[2]


def database_url():
    configured = os.getenv("ALPHAS_DATABASE_URL")
    if configured:
        return configured
    local_file = ROOT/".runtime"/"database.url"
    if local_file.is_file():
        return local_file.read_text(encoding="ascii").strip()
    return "postgresql://alphas@127.0.0.1:55438/alphas"


def paper_authority():
    flag = os.getenv("ALPHAS_ENABLE_PAPER_WRITES")
    if flag is not None:
        return flag=="1"
    return not os.getenv("ALPHAS_DATABASE_URL") and (ROOT/".runtime"/"paper-authority").is_file()


@dataclass(frozen=True)
class Settings:
    dsn: str = field(default_factory=database_url)
    storage: Path = field(default_factory=lambda: Path(os.getenv(
        "ALPHAS_STORAGE", ROOT / ".runtime" / "storage")).resolve())
    frontend: Path = field(default_factory=lambda: ROOT / "frontend" / "dist")
    schema: Path = field(default_factory=lambda: ROOT / "migrations" / "001_initial.sql")
    sec_agent: str = field(default_factory=lambda: os.getenv("ALPHAS_SEC_USER_AGENT", "FindingAlphas/2.0"))
    port: int = field(default_factory=lambda: int(os.getenv("ALPHAS_PORT", "8517")))
    launch_authority: bool = field(default_factory=paper_authority)
    admin_token: str = field(default_factory=lambda: os.getenv("ALPHAS_ADMIN_TOKEN", ""))
    financial_hub_mcp_url: str = field(default_factory=lambda: os.getenv(
        "ALPHAS_FINANCIAL_HUB_MCP_URL", "https://mcp.financial-hub.es/mcp"))
    financial_hub_mcp_token: str = field(default_factory=lambda: os.getenv("ALPHAS_FINANCIAL_HUB_MCP_TOKEN", ""))
    worker_count: int = field(default_factory=lambda: runtime_profile()["workers"])
    resource_mode: str = field(default_factory=lambda: runtime_profile()["mode"])
    numeric_threads: int = field(default_factory=lambda: runtime_profile()["numeric_threads"])
    # Only for explicitly injected, isolated simulations. No API/env switch.
    offline_replay: bool = False
