from pathlib import Path

root = Path(r"c:\Users\Pau\Desktop\Finding alphas")
root.mkdir(parents=True, exist_ok=True)

structure = {
    "data_engine": [
        "market_data.py", "yahoo.py", "alpha_vantage.py", "polygon.py", "alphavantage.py",
        "fred.py", "sec.py", "news.py", "macro.py", "crypto.py", "options.py", "dividends.py",
        "splits.py", "corporate_actions.py", "cleaner.py", "validator.py", "aligner.py",
        "scheduler.py",
    ],
    "feature_factory": [
        "momentum.py", "trend.py", "mean_reversion.py", "volatility.py", "volume.py",
        "liquidity.py", "orderflow.py", "options_features.py", "macro_features.py",
        "sentiment.py", "alternative_data.py", "time_features.py", "statistics.py",
        "entropy.py", "fractals.py", "wavelets.py", "correlations.py", "beta_features.py",
        "pca_features.py", "autoencoder_features.py", "feature_builder.py",
    ],
    "alpha_generator": [
        "alpha_templates.py", "formula_generator.py", "genetic_programming.py",
        "symbolic_regression.py", "expression_tree.py", "mutation.py", "crossover.py",
        "ranking.py", "alpha_repository.py",
    ],
    "feature_selection": [
        "boruta.py", "shap_selection.py", "mutual_information.py", "pca.py", "rfe.py",
        "variance_filter.py", "correlation_filter.py", "selector.py",
    ],
    "machine_learning": [
        "datasets.py", "preprocessing.py", "lightgbm_model.py", "xgboost_model.py",
        "catboost_model.py", "random_forest.py", "neural_network.py", "transformer.py",
        "lstm.py", "tabnet.py", "ensemble.py", "stacking.py", "blending.py",
        "calibration.py", "online_learning.py", "trainer.py",
    ],
    "automl": [
        "hyperopt.py", "optuna_search.py", "model_search.py", "walk_forward.py",
        "scheduler.py", "best_model.py",
    ],
    "neutralization": [
        "barra.py", "beta_neutral.py", "sector_neutral.py", "volatility_neutral.py",
        "dollar_neutral.py", "residuals.py",
    ],
    "validation": [
        "rank_ic.py", "information_ratio.py", "monotonicity.py", "turnover.py",
        "half_life.py", "capacity.py", "alpha_decay.py", "cpcv.py", "deflated_sharpe.py",
        "pbo.py", "white_reality_check.py", "spa_test.py", "report.py",
    ],
    "backtesting": [
        "engine.py", "broker.py", "orders.py", "positions.py", "portfolio.py",
        "commissions.py", "slippage.py", "fills.py", "statistics.py", "tearsheet.py",
        "benchmarks.py",
    ],
    "risk_engine": [
        "covariance.py", "factor_model.py", "var.py", "cvar.py", "expected_shortfall.py",
        "stress_testing.py", "montecarlo.py", "exposure.py", "drawdown.py", "limits.py",
    ],
    "portfolio_optimizer": [
        "mean_variance.py", "risk_parity.py", "black_litterman.py", "quadratic_optimizer.py",
        "constraints.py", "transaction_costs.py", "optimizer.py", "rebalance.py",
    ],
    "execution": [
        "ibkr.py", "paper_trading.py", "twap.py", "vwap.py", "implementation_shortfall.py",
        "smart_router.py", "order_manager.py", "execution_monitor.py",
    ],
    "regime_detection": [
        "hmm.py", "gaussian_mixture.py", "kmeans.py", "bayesian_switching.py",
        "regime_classifier.py",
    ],
    "monitoring": [
        "drift.py", "live_ic.py", "live_sharpe.py", "alpha_decay.py", "kill_switch.py",
        "alerts.py", "monitor.py",
    ],
    "dashboard": [
        "app.py", "charts.py", "portfolio_page.py", "alpha_page.py", "risk_page.py",
        "monitoring_page.py", "settings_page.py",
    ],
    "api": [
        "app.py", "routes.py", "auth.py", "portfolio.py", "alphas.py", "predictions.py",
        "websocket.py",
    ],
    "reports": [
        "pdf_report.py", "html_report.py", "excel_report.py", "daily_report.py",
    ],
    "utils": [
        "dates.py", "decorators.py", "math_utils.py", "plotting.py", "serialization.py",
        "timers.py", "memory.py", "parallel.py", "helpers.py",
    ],
    "tests": [
        "test_features.py", "test_models.py", "test_backtest.py", "test_optimizer.py",
        "test_execution.py", "test_database.py",
    ],
    "data": ["raw", "processed", "pit", "cache", "models"],
    "logs": [],
    "notebooks": [],
    "scripts": [
        "download_data.py", "train.py", "validate.py", "optimize.py", "backtest.py",
        "live.py", "retrain.py",
    ],
}

for folder, items in structure.items():
    folder_path = root / folder
    folder_path.mkdir(parents=True, exist_ok=True)
    for item in items:
        item_path = folder_path / item
        if item_path.exists():
            continue
        if item.endswith((".py", ".txt", ".md", ".yml", ".yaml", ".toml")):
            item_path.write_text('"""Placeholder module."""\n', encoding="utf-8")
        else:
            item_path.mkdir(parents=True, exist_ok=True)
    (folder_path / "__init__.py").write_text('"""Package initializer."""\n', encoding="utf-8")

root_files = {
    "main.py": '"""Entry point for the Finding Alphas project."""\n\nif __name__ == "__main__":\n    print("Finding Alphas project scaffold ready")\n',
    "requirements.txt": "pandas\nnumpy\nscikit-learn\n",
    "environment.yml": "name: finding-alphas\nchannels:\n  - conda-forge\ndependencies:\n  - python=3.10\n  - pandas\n  - numpy\n",
    "Dockerfile": "FROM python:3.10-slim\nWORKDIR /app\nCOPY . /app\nRUN pip install --no-cache-dir -r requirements.txt\nCMD [\"python\", \"main.py\"]\n",
    "docker-compose.yml": 'version: "3.9"\nservices:\n  app:\n    build: .\n    command: python main.py\n',
    ".gitignore": "__pycache__/\n*.pyc\n.env\n",
    "README.md": "# Finding Alphas\n\nThis project scaffold contains the requested package layout for alpha research, backtesting, and execution.\n",
    "LICENSE": "MIT License\n",
    "pyproject.toml": '[project]\nname = "finding-alphas"\nversion = "0.1.0"\nrequires-python = ">=3.10"\n',
}

for name, content in root_files.items():
    (root / name).write_text(content, encoding="utf-8")

print("Scaffold created successfully")
