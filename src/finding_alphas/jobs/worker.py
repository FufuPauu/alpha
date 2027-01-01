from concurrent.futures import ThreadPoolExecutor
import logging
from threading import Event, Thread

import psycopg

from finding_alphas.adapters.http import ModelBusy, SourceError
from finding_alphas.adapters.financial_hub_mcp import FinancialHubMCPError
from finding_alphas.db import now
from finding_alphas.jobs.queue import LEASE_SECONDS
from finding_alphas.portfolio.marks import portfolio_nav
from finding_alphas.research.risk import matrix, replay
from finding_alphas.research.valuation import ModelInputs


log = logging.getLogger(__name__)
LEASE_RENEW_SECONDS = LEASE_SECONDS // 5


class Worker:
    def __init__(self, services):
        self.services = services

    def handle(self, job):
        services = self.services
        kind,payload = job["kind"],job["payload"]
        from finding_alphas.research.financial_hub_pipeline import MODEL_PIPELINE_READY, EQUITY_RESEARCH_READY
        offline = services.db.settings.offline_replay
        hub_only = not MODEL_PIPELINE_READY and not offline
        source_dependent = {
            "universe", "research", "dispatch", "paper", "research_evidence", "macro_regime", "screen_metrics",
            "mark", "mark_batch", "manage", "outcome", "learn", "quant_research", "neural_refresh",
            "quant_mode", "alpha_pipeline", "quant_integrations", "financial_models", "deep_research",
            "trade_followup", "sell", "paper_buy", "backtest", "matrix",
        }
        if (hub_only and (payload.get("automatic") or payload.get("source")=="hub_discovery"
                or job.get("key","").startswith("hub-periodic-review:"))):
            control = services.db.one("SELECT value FROM app_config WHERE key='hub_autonomy'")
            if control and not control["value"]["active"]:
                return {"status":"PAUSED"}
        if kind=="hub_transfer" and hub_only:
            from finding_alphas.research.hub_transfer import run
            return run(services.db)
        if kind=="hub_monitor" and hub_only:
            from finding_alphas.portfolio.hub_monitor import monitor
            result = monitor(services,payload["analysis_id"],partial=payload.get("partial",False))
            if result.get("changed"):
                services.queue.enqueue("manage",dict(automatic=True),f"hub-mark-review:{job['id']}",priority=8)
            return result
        if kind=="manage" and hub_only:
            result = services.manager.hub_review(job["id"])
            if result.get("simulation"):
                try:
                    from finding_alphas.research.hub_brain import record
                    record(services,job["id"])
                except Exception:
                    log.exception("No se pudo registrar la comparación prospectiva")
            return result
        if kind=="universe" and payload.get("source")=="hub_discovery":
            from finding_alphas.research.hub_inputs import discover
            return discover(services,payload["slot"])
        if not offline and kind=="universe" and payload.get("source")=="search":
            from finding_alphas.research.hub_inputs import lookup
            return lookup(services,payload["q"])
        if kind in source_dependent and not (kind=="research" and EQUITY_RESEARCH_READY) and hub_only:
            return {"status": "BLOCKED_FINANCIAL_HUB_SOURCE_POLICY",
                    "reason": "El flujo de datos MCP exclusivo aún no está mapeado y validado; no se usan proveedores alternativos."}
        if kind=="universe":
            result = services.universe.refresh(payload)
            if payload.get("remaining",0)>1 and result.get("next_offset"):
                country,page = payload["country"],payload["page"]+1
                next_job = payload | {"page":page,"remaining":payload["remaining"]-1}
                services.queue.enqueue("universe",next_job,f"world:{payload['series']}:{country}:{page}",priority=2)
            return result
        if kind=="dispatch":
            return services.scheduler.dispatch(job["key"])
        if kind=="research":
            model = payload.get("model") or {"discount_mode":"AUTO"}
            from finding_alphas.research.hub_inputs import InsufficientHistory
            try:
                snapshot = services.research.analyze(job["id"],payload["symbol"],ModelInputs(**model))
            except InsufficientHistory as exc:
                return dict(status="INSUFFICIENT_HISTORY",symbol=payload["symbol"],reason=str(exc),execution=False)
            if snapshot.get("status") == "PRICE_ONLY":
                return snapshot
            result = {"analysis_id":snapshot["id"],"status":snapshot["status"]}
            if offline:
                if payload.get("automatic"):
                    services.queue.enqueue("paper",dict(analysis_id=snapshot["id"]),priority=8)
                else:
                    result["report"]=services.reports.create(snapshot,services.ledger.filters())
                return result
            # A rendering failure must not prevent review of an approved analysis.
            services.queue.enqueue("manage",{},f"hub-review:{snapshot['id']}",priority=8)
            if not payload.get("automatic"):
                filters = services.ledger.filters()
                try:
                    result["report"] = services.reports.create(snapshot,filters)
                except Exception:
                    log.exception("Informe pendiente de generación para %s",snapshot["id"])
                    result["report"] = dict(status="RENDER_FAILED",retry_on_download=True)
            return result
        if kind=="paper":
            row = services.db.one("SELECT snapshot FROM analysis WHERE id=%s",(payload["analysis_id"],))
            if not row:
                raise ValueError("Análisis no encontrado.")
            return services.ledger.execute(row["snapshot"])
        if kind=="research_evidence":
            from finding_alphas.research.primary_evidence import collect_primary_evidence
            from finding_alphas.research.document_signals import collect_filing_signals
            row=services.db.one("SELECT snapshot FROM analysis WHERE id=%s",(payload["analysis_id"],))
            if not row:raise ValueError("Análisis no encontrado")
            evidence=collect_primary_evidence(services.db,services.providers.http,row["snapshot"])
            signals=collect_filing_signals(services.db,services.providers.http,row["snapshot"])
            if evidence["documents"]:
                services.queue.enqueue("research",dict(symbol=payload["symbol"],automatic=True,reason="PRIMARY_EVIDENCE_ACQUIRED"),
                    f"evidence-refresh:{payload['symbol']}:{now().date()}",priority=7)
            return dict(status=evidence["status"],documents=len(evidence["documents"]),attempts=evidence["attempts"],
                document_signals=signals["status"],findings=len(signals["findings"]))
        if kind=="macro_regime":
            from finding_alphas.research.macro_regime import refresh_macro_regime
            return refresh_macro_regime(services.db,services.providers.http)
        if kind=="screen_metrics":
            from finding_alphas.reporting.screen_metrics import refresh_screen_metrics
            return refresh_screen_metrics(services,payload["key"])
        if kind=="mark":
            return services.ledger.mark(payload["symbol"])
        if kind=="mark_batch":
            symbols = [r["symbol"] for r in services.db.all("SELECT DISTINCT symbol FROM paper_lot ORDER BY symbol")]
            def refresh(symbol):
                try:
                    return services.ledger.mark(symbol)
                except (SourceError,ValueError,OSError) as exc:
                    return dict(symbol=symbol,status="UNAVAILABLE",error=str(exc))
            with ThreadPoolExecutor(max_workers=4) as quotes:
                marks = list(quotes.map(refresh,symbols))
            return dict(total=len(marks),fresh=sum(m["status"]=="OBSERVED" for m in marks),marks=marks)
        if kind=="nav":
            document = portfolio_nav(services.db,persist=True)
            return {"complete":bool(document and document["complete"]),"nav_cents":document["nav_cents"] if document else None}
        if kind=="manage":
            return services.manager.cycle(job["id"])
        if kind=="outcome":
            from finding_alphas.research.outcomes import capture_outcomes
            return capture_outcomes(services.db,services.providers,services.history,payload["symbol"])
        if kind=="learn":
            from finding_alphas.portfolio.learning import refresh_calibration
            bundle = refresh_calibration(services.db)
            from finding_alphas.portfolio.experience import refresh_sale_learning,refresh_trade_learning
            refresh_trade_learning(services.db)
            refresh_sale_learning(services.db)
            return {k:bundle[k] for k in ("version","status","fitted_at")}
        if kind=="quant_research":
            from finding_alphas.research.autonomy import run_research
            result=run_research(services.db)
            return {k:result[k] for k in ("version","status","dataset_id","approved_models","total_trials_counted")}
        if kind=="neural_refresh":
            from finding_alphas.research.neural_refresh import refresh_temporal_research
            result=refresh_temporal_research(services.db)
            return {k:result.get(k) for k in ("version","status","dataset_id","last_training_session","observations")}
        if kind=="quant_mode":
            from finding_alphas.research.quant_mode import run_quant_mode
            result=run_quant_mode(services.db,neural=payload.get("neural",True))
            return {k:result[k] for k in ("version","status","dataset_id","observations")} | dict(
                engines={name:method["status"] for name,method in result["methods"].items()})
        if kind=="alpha_pipeline":
            from finding_alphas.research.alpha_pipeline import run_alpha_pipeline
            result=run_alpha_pipeline(services.db,budget=payload.get("budget",128),graph=payload.get("graph",True))
            discovery=result["layers"].get("discovery",{})
            return {k:result[k] for k in ("version","status","dataset_id","observations")} | dict(
                engines={name:item["status"] for name,item in {
                    "GNN":discovery.get("graph_candidate"),"Meta-alpha":discovery.get("meta_alpha"),
                    "Asignación":result["layers"].get("allocation"),
                    "PPO":dict(status=result["layers"]["execution"]["reinforcement_status"]) if "execution" in result["layers"] else None,
                }.items() if item and "status" in item})
        if kind=="quant_integrations":
            from finding_alphas.research.integrations import run_integrations
            result=run_integrations(services.db,**payload)
            return {k:result[k] for k in ("version","status","dataset_id","observations")} | dict(
                engines={key:result[key]["status"] for key in ("gs_quant","finrl","tradingview","orderbook")}
                        | {"nautilus":result["execution"]["nautilus"]["status"]})
        if kind=="financial_models":
            from finding_alphas.research.financial_models import run_financial_models
            result=run_financial_models(services.db,providers=services.providers,history=services.history,**payload)
            return {k:result[k] for k in ("version","status","dataset_id","observations")} | dict(
                engines={name:item["status"] for name,item in result["results"].items()})
        if kind=="deep_research":
            from finding_alphas.research.deep_research import run_deep_research
            result=run_deep_research(services.db,services.providers)
            return dict(version=result["version"],status=result["status"],historical_validation=result["historical_validation"]["status"])
        if kind=="trade_followup":
            from finding_alphas.portfolio.journal import evaluate_trade_outcomes
            return evaluate_trade_outcomes(services.db)
        if kind=="sell":
            return services.ledger.sell(job["id"],payload["symbol"],payload["units"])
        if kind=="paper_buy":
            from finding_alphas.portfolio.scheduled_purchases import settle_scheduled_purchase
            return settle_scheduled_purchase(services.ledger,job)
        if kind in {"backtest","matrix"}:
            prices,sources = services.research.price_panel(payload["symbols"],payload["span"])
            if kind=="matrix":
                return matrix(prices,payload["weights"]) | {"sources":sources}
            return replay(prices,payload["lookback"],payload["top_n"],payload["cost_bps"]) | {"sources":sources}
        raise ValueError("Tipo de trabajo desconocido.")

    def _renew_lease(self, job, done):
        while not done.wait(LEASE_RENEW_SECONDS):
            try:
                if not self.services.queue.renew(job):
                    return
            except (psycopg.Error, TimeoutError):
                log.warning("Se reintentará la renovación de la reserva del trabajo %s tras el fallo.",
                            job["id"],exc_info=True)

    def run_once(self,*,kinds=None,age_priority=False):
        queue = self.services.queue
        job = queue.claim(kinds=kinds,age_priority=age_priority)
        if not job:
            return False
        done = Event()
        renewal = Thread(target=self._renew_lease,args=(job,done),name="job-lease")
        renewal.start()
        try:
            result = self.handle(job)
            updated = queue.finish(job,result)
        except FinancialHubMCPError as exc:
            updated = queue.fail(job,exc,60)
        except ModelBusy as exc:
            updated = queue.defer_busy(job,exc)
        except SourceError as exc:
            updated = queue.fail(job,exc,exc.retry_after)
        except psycopg.Error:
            log.exception("Fallo de base de datos en trabajo %s",job["id"])
            updated = queue.fail(job,"Error temporal de almacenamiento.",30)
        except ValueError as exc:
            updated = queue.fail(job,exc)
        except Exception:
            log.exception("Fallo inesperado en trabajo %s",job["id"])
            updated = queue.fail(job,"Error interno durante el trabajo.",45)
        finally:
            done.set()
            renewal.join()
        if not updated:
            log.warning("El trabajo %s ya no tiene la reserva original al guardar el resultado.",job["id"])
        return True

    def run(self, stop: Event, *, schedule=True):
        def consume(kinds=None,*,age_priority=False):
            while not stop.is_set():
                try:
                    if not self.run_once(kinds=kinds,age_priority=age_priority):
                        stop.wait(1)
                except Exception:
                    log.exception("El trabajador espera a que se recupere el almacenamiento.")
                    stop.wait(5)

        def notifications():
            from finding_alphas.portfolio.email_alerts import dispatch_email
            while not stop.is_set():
                try:
                    if self.services.db.settings.launch_authority:
                        account=self.services.db.one("SELECT write_authority FROM paper_account WHERE id=1")
                        if account and account["write_authority"]:dispatch_email(self.services.db)
                except Exception:log.exception("El servicio de avisos reintentará su revisión")
                stop.wait(10)

        with ThreadPoolExecutor(max_workers=self.services.db.settings.worker_count+5) as pool:
            # Reserve one control lane so long provider requests never starve review,
            # marks, dispatch or settlement. Research remains busy independently.
            count = self.services.db.settings.worker_count
            control = ["nav","dispatch","paper","sell"]
            research = ["research","research_evidence","universe","outcome","macro_regime"]
            analytics = ["hub_transfer","backtest","matrix","learn","quant_research","neural_refresh","quant_mode","alpha_pipeline",
                         "quant_integrations","financial_models","deep_research","trade_followup","screen_metrics"]
            tasks = [pool.submit(consume,(control if i==0 else research) if count>1 else control+research,
                                 age_priority=i!=0 or count==1)
                     for i in range(count)]
            tasks.append(pool.submit(consume,["manage"]))
            tasks.append(pool.submit(consume,["paper_buy"]))
            tasks.append(pool.submit(consume,["mark_batch","mark","hub_monitor"]))
            tasks.append(pool.submit(consume,analytics,age_priority=True))
            tasks.append(pool.submit(notifications))
            while not stop.is_set():
                if schedule:
                    try:
                        self.services.scheduler.tick()
                    except Exception:
                        log.exception("El planificador volverá a intentar la ronda.")
                stop.wait(35)
            for task in tasks:
                task.result()
