"""Store expensive aggregate metrics for the terminal's polling views."""
from finding_alphas.db import Jsonb, now


MARKET_DEPTH_KEY = "screen_metrics:market_depth"
EVALUATION_KEY = "screen_metrics:portfolio_evaluation"


def screen_metrics(db, key):
    item = db.one("SELECT value FROM app_config WHERE key=%s", (key,))
    return item["value"] if item else None


def refresh_screen_metrics(services, key):
    stamp = now()
    if key == MARKET_DEPTH_KEY:
        result = services.universe.depth() | {"captured_at": stamp.isoformat()}
    elif key == EVALUATION_KEY:
        from finding_alphas.research.outcomes import evaluate_archive
        result = evaluate_archive(services.db, as_of=stamp)
        result["cohorts"] = [{k:v for k,v in cohort.items() if k != "outcomes"} for cohort in result["cohorts"]]
    else:
        raise ValueError("Métrica de pantalla desconocida.")
    services.db.execute("""INSERT INTO app_config(key,value,updated_at) VALUES(%s,%s,%s)
        ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at
        WHERE app_config.updated_at <= excluded.updated_at""", (key,Jsonb(result),stamp))
    return {"status":"AVAILABLE", "captured_at":stamp.isoformat()}
