from .adapters.http import Http
from .adapters.financial_hub_mcp import FinancialHubMCP
from .adapters.financial_hub_oauth import FinancialHubOAuth
from .adapters.parquet import HistoryStore
from .adapters.providers import Providers
from .db import Database
from .jobs.queue import Queue
from .jobs.scheduler import Scheduler
from .market_data.universe import Universe
from .portfolio.ledger import PaperLedger
from .portfolio.manager import PortfolioManager
from .reporting.store import Reports
from .research.service import Research


class Services:
    def __init__(self, settings):
        self.db = Database(settings)
        self.financial_hub_oauth = FinancialHubOAuth(
            redirect_uri=f"http://127.0.0.1:{settings.port}/api/sources/financial-hub-mcp/callback",
            storage=settings.storage, endpoint=settings.financial_hub_mcp_url)
        self.financial_hub_mcp = FinancialHubMCP(settings.financial_hub_mcp_url,
            settings.financial_hub_mcp_token or None,
            token_provider=None if settings.financial_hub_mcp_token else self.financial_hub_oauth.access_token)
        self.providers = Providers(Http(self.db))
        self.universe = Universe(self.db,self.providers)
        self.history = HistoryStore(settings.storage)
        self.reports = Reports(settings.storage,offline_replay=settings.offline_replay)
        self.research = Research(self.db,self.providers,self.history,client=self.financial_hub_mcp,financial_hub_dir=settings.storage/"financial-hub")
        self.ledger = PaperLedger(self.db,self.providers)
        self.queue = Queue(self.db)
        self.scheduler = Scheduler(self.db,self.queue,self.ledger)
        self.manager = PortfolioManager(self)
