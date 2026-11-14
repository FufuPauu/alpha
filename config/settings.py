"""Enterprise-grade configuration system for the Finding Alphas platform.

This module is the authoritative configuration backbone for the project. It is
built around a layered, immutable, and strongly typed settings model that
supports:

- hierarchical configuration by domain
- automatic path resolution and directory creation
- YAML-based configuration loading
- environment variable overrides
- runtime validation for hardware, filesystem, and dependency expectations
- singleton access for thread-safe reuse across the application

The design follows a clean architecture approach: settings are defined as
independent, domain-oriented Pydantic models, then composed into a single
application settings object.
"""

from __future__ import annotations

import json
import logging
import os
import platform
import shutil
import sys
import threading
from copy import deepcopy
from enum import Enum
from pathlib import Path
from typing import Any, Mapping, TypeVar

import psutil
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LOGGER = logging.getLogger("finding_alphas.settings")

MIN_PYTHON_VERSION: tuple[int, int] = (3, 10)
RECOMMENDED_PYTHON_VERSION: tuple[int, int] = (3, 12)
DEFAULT_SEED: int = 42
DEFAULT_DECIMAL_PRECISION: int = 10
MAX_ASSETS: int = 5000
MAX_FEATURES: int = 5000
MAX_MODELS: int = 200
DEFAULT_HORIZONS: tuple[int, ...] = (1, 3, 5, 10, 20, 60)
DEFAULT_FREQUENCIES: tuple[str, ...] = ("1D", "1W", "1M", "3M", "6M", "12M")
DEFAULT_CONFIG_FILENAMES: tuple[str, ...] = (
    "settings.yaml",
    "settings.yml",
    "config.yaml",
    "config.yml",
)


class Environment(str, Enum):
    """Supported runtime environments for the platform."""

    DEVELOPMENT = "development"
    TESTING = "testing"
    PRODUCTION = "production"


class LogLevel(str, Enum):
    """Supported logging levels."""

    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class ExecutionMode(str, Enum):
    """Execution modes used by backtesting and live trading workflows."""

    BACKTEST = "backtest"
    PAPER = "paper"
    LIVE = "live"


class RiskModel(str, Enum):
    """Supported portfolio risk models."""

    COVARIANCE = "covariance"
    FACTOR = "factor"
    EWMA = "ewma"


class OptimizationEngine(str, Enum):
    """Supported optimization backends."""

    CVXPY = "cvxpy"
    OSQP = "osqp"
    SCIPY = "scipy"


class DatabaseBackend(str, Enum):
    """Database backends supported by the platform."""

    DUCKDB = "duckdb"
    SQLITE = "sqlite"
    POSTGRES = "postgres"


class TimezoneConfig(BaseModel):
    """Timezone and locale configuration for time-aware components."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    timezone: str = Field(default="UTC", min_length=2)
    locale: str = Field(default="en_US", min_length=2)


class GeneralSettings(BaseModel):
    """High-level runtime, platform, and product settings."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    project_name: str = Field(default="Finding Alphas", min_length=2)
    environment: Environment = Field(default=Environment.DEVELOPMENT)
    execution_mode: ExecutionMode = Field(default=ExecutionMode.BACKTEST)
    debug: bool = Field(default=False)
    api_host: str = Field(default="0.0.0.0")
    api_port: int = Field(default=8000, ge=1, le=65535)
    seed: int = Field(default=DEFAULT_SEED, ge=0)
    decimal_precision: int = Field(default=DEFAULT_DECIMAL_PRECISION, ge=1, le=30)
    max_assets: int = Field(default=MAX_ASSETS, ge=1)
    max_features: int = Field(default=MAX_FEATURES, ge=1)
    max_models: int = Field(default=MAX_MODELS, ge=1)
    time_horizons: tuple[int, ...] = Field(default_factory=lambda: DEFAULT_HORIZONS)
    frequencies: tuple[str, ...] = Field(default_factory=lambda: DEFAULT_FREQUENCIES)
    python_min_version: tuple[int, int] = Field(default=MIN_PYTHON_VERSION)
    supported_os: tuple[str, ...] = Field(default=("Windows", "Linux", "Darwin"))

    @field_validator("time_horizons")
    @classmethod
    def validate_horizons(cls, value: tuple[int, ...]) -> tuple[int, ...]:
        if not value:
            raise ValueError("At least one time horizon is required.")
        if any(h <= 0 for h in value):
            raise ValueError("All time horizons must be strictly positive.")
        return tuple(sorted(set(value)))

    @field_validator("frequencies")
    @classmethod
    def validate_frequencies(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value:
            raise ValueError("At least one frequency is required.")
        return tuple(sorted(set(value)))


class RuntimeSettings(BaseModel):
    """Runtime environment details detected from the local system."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    os_name: str = Field(default_factory=lambda: platform.system() or "Unknown")
    os_release: str = Field(default_factory=lambda: platform.release() or "Unknown")
    architecture: str = Field(default_factory=lambda: platform.machine() or "Unknown")
    python_version: str = Field(default_factory=lambda: platform.python_version())
    executable: str = Field(default_factory=lambda: sys.executable or "python")
    cpu_count: int = Field(default_factory=lambda: os.cpu_count() or 1)
    cpu_count_physical: int | None = Field(default_factory=lambda: os.cpu_count() or None)
    cpu_reserved: int = Field(default=0, ge=0)
    memory_total_gb: float = Field(default_factory=lambda: round(psutil.virtual_memory().total / (1024**3), 2))
    memory_available_gb: float = Field(default_factory=lambda: round(psutil.virtual_memory().available / (1024**3), 2))

    @model_validator(mode="after")
    def validate_runtime(self) -> "RuntimeSettings":
        if self.cpu_count < 1:
            raise ValueError("CPU count must be positive.")
        if self.memory_total_gb <= 0:
            raise ValueError("Total memory must be positive.")
        return self


class PathsSettings(BaseModel):
    """All filesystem paths used by the platform, resolved from a single root."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    root_dir: Path = Field(default_factory=lambda: Path(__file__).resolve().parents[1])
    config_dir: Path = Field(default_factory=lambda: Path(__file__).resolve().parents[1] / "config")
    data_dir: Path = Field(default_factory=lambda: Path(__file__).resolve().parents[1] / "data")
    cache_dir: Path = Field(default_factory=lambda: Path(__file__).resolve().parents[1] / "data" / "cache")
    log_dir: Path = Field(default_factory=lambda: Path(__file__).resolve().parents[1] / "logs")
    model_dir: Path = Field(default_factory=lambda: Path(__file__).resolve().parents[1] / "data" / "models")
    report_dir: Path = Field(default_factory=lambda: Path(__file__).resolve().parents[1] / "reports")
    database_dir: Path = Field(default_factory=lambda: Path(__file__).resolve().parents[1] / "data" / "pit")
    feature_dir: Path = Field(default_factory=lambda: Path(__file__).resolve().parents[1] / "data" / "processed")
    temp_dir: Path = Field(default_factory=lambda: Path(__file__).resolve().parents[1] / "data" / "temp")
    notebook_dir: Path = Field(default_factory=lambda: Path(__file__).resolve().parents[1] / "notebooks")

    @field_validator("root_dir", "config_dir", "data_dir", "cache_dir", "log_dir", "model_dir", "report_dir", "database_dir", "feature_dir", "temp_dir", "notebook_dir", mode="before")
    @classmethod
    def convert_paths(cls, value: Any) -> Path:
        if isinstance(value, Path):
            return value
        if isinstance(value, str):
            return Path(value).expanduser()
        raise TypeError("Path settings must be provided as strings or pathlib.Path instances.")

    @property
    def resolved_paths(self) -> dict[str, Path]:
        """Return the path map as a plain dictionary."""

        return {
            "root_dir": self.root_dir,
            "config_dir": self.config_dir,
            "data_dir": self.data_dir,
            "cache_dir": self.cache_dir,
            "log_dir": self.log_dir,
            "model_dir": self.model_dir,
            "report_dir": self.report_dir,
            "database_dir": self.database_dir,
            "feature_dir": self.feature_dir,
            "temp_dir": self.temp_dir,
            "notebook_dir": self.notebook_dir,
        }


class DataSettings(BaseModel):
    """Data ingestion, storage, and feature source settings."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    raw_dir: Path = Field(default_factory=lambda: Path(__file__).resolve().parents[1] / "data" / "raw")
    processed_dir: Path = Field(default_factory=lambda: Path(__file__).resolve().parents[1] / "data" / "processed")
    pit_dir: Path = Field(default_factory=lambda: Path(__file__).resolve().parents[1] / "data" / "pit")
    cache_dir: Path = Field(default_factory=lambda: Path(__file__).resolve().parents[1] / "data" / "cache")
    parquet_compression: str = Field(default="snappy")
    default_frequency: str = Field(default="1D")
    max_download_retries: int = Field(default=5, ge=1)
    request_timeout_seconds: int = Field(default=30, ge=1)

    @field_validator("raw_dir", "processed_dir", "pit_dir", "cache_dir", mode="before")
    @classmethod
    def convert_paths(cls, value: Any) -> Path:
        if isinstance(value, Path):
            return value
        if isinstance(value, str):
            return Path(value).expanduser()
        raise TypeError("Data paths must be strings or pathlib.Path instances.")


class DatabaseSettings(BaseModel):
    """Database and storage configuration."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    backend: DatabaseBackend = Field(default=DatabaseBackend.DUCKDB)
    duckdb_path: Path = Field(default_factory=lambda: Path(__file__).resolve().parents[1] / "data" / "pit" / "main.duckdb")
    duckdb_memory_limit_mb: int = Field(default=4096, ge=256)
    duckdb_threads: int = Field(default=4, ge=1)
    parquet_row_group_size: int = Field(default=100000, ge=1000)
    parquet_compression: str = Field(default="snappy")
    persist_to_parquet: bool = Field(default=True)
    checkpoint_interval_minutes: int = Field(default=15, ge=1)

    @field_validator("duckdb_path", mode="before")
    @classmethod
    def convert_path(cls, value: Any) -> Path:
        if isinstance(value, Path):
            return value
        if isinstance(value, str):
            return Path(value).expanduser()
        raise TypeError("Database paths must be strings or pathlib.Path instances.")


class LoggingSettings(BaseModel):
    """Logging and observability settings."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    level: LogLevel = Field(default=LogLevel.INFO)
    log_to_console: bool = Field(default=True)
    log_to_file: bool = Field(default=True)
    file_rotation_mb: int = Field(default=200, ge=1)
    retention_days: int = Field(default=30, ge=1)
    structured_logging: bool = Field(default=False)


class MachineLearningSettings(BaseModel):
    """Configuration for model training, inference, and evaluation."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    framework: str = Field(default="pytorch")
    device: str = Field(default="auto")
    seed: int = Field(default=DEFAULT_SEED, ge=0)
    batch_size: int = Field(default=256, ge=1)
    epochs: int = Field(default=50, ge=1)
    early_stopping_patience: int = Field(default=10, ge=1)
    validation_fraction: float = Field(default=0.2, ge=0.0, le=1.0)
    max_train_samples: int | None = Field(default=None)
    max_test_samples: int | None = Field(default=None)
    inference_batch_size: int = Field(default=1024, ge=1)
    enable_gpu: bool = Field(default=False)


class BacktestingSettings(BaseModel):
    """Backtesting engine configuration."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    initial_cash: float = Field(default=1000000.0, gt=0.0)
    commission_rate: float = Field(default=0.0005, ge=0.0)
    slippage_rate: float = Field(default=0.0002, ge=0.0)
    allow_shorting: bool = Field(default=True)
    max_position_size: float = Field(default=0.25, ge=0.0, le=1.0)
    transaction_cost_model: str = Field(default="per_trade")
    benchmark_symbol: str = Field(default="SPY")
    lookback_days: int = Field(default=252, ge=1)


class PortfolioSettings(BaseModel):
    """Portfolio construction and rebalancing configuration."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    target_turnover: float = Field(default=0.25, ge=0.0, le=1.0)
    rebalance_frequency: str = Field(default="W")
    max_weight_per_asset: float = Field(default=0.05, ge=0.0, le=1.0)
    min_weight_per_asset: float = Field(default=0.0, ge=0.0, le=1.0)
    leverage_limit: float = Field(default=1.0, ge=0.0)
    cash_buffer: float = Field(default=0.02, ge=0.0, le=1.0)


class RiskSettings(BaseModel):
    """Risk management and portfolio risk model configuration."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    model_type: RiskModel = Field(default=RiskModel.COVARIANCE)
    confidence_level: float = Field(default=0.95, ge=0.0, le=1.0)
    horizon_days: int = Field(default=10, ge=1)
    max_drawdown_limit: float = Field(default=0.20, ge=0.0, le=1.0)
    var_window_days: int = Field(default=252, ge=1)
    stress_scenarios: tuple[str, ...] = Field(default=("rate", "equity", "credit"))


class ExecutionSettings(BaseModel):
    """Trading execution and order-routing configuration."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    mode: ExecutionMode = Field(default=ExecutionMode.PAPER)
    order_timeout_seconds: int = Field(default=30, ge=1)
    max_slippage_bps: float = Field(default=5.0, ge=0.0)
    allow_partial_fills: bool = Field(default=True)
    paper_trade_starting_cash: float = Field(default=1000000.0, gt=0.0)


class DashboardSettings(BaseModel):
    """Dashboard and UI configuration."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = Field(default=True)
    host: str = Field(default="0.0.0.0")
    port: int = Field(default=8501, ge=1, le=65535)
    theme: str = Field(default="dark")


class MonitoringSettings(BaseModel):
    """Monitoring and alerting configuration."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = Field(default=True)
    alert_thresholds: dict[str, float] = Field(default_factory=lambda: {"ic": 0.02, "sharpe": 1.2, "drawdown": 0.15})
    check_interval_seconds: int = Field(default=60, ge=1)


class APISettings(BaseModel):
    """FastAPI service configuration."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = Field(default=True)
    host: str = Field(default="0.0.0.0")
    port: int = Field(default=8000, ge=1, le=65535)
    workers: int = Field(default=2, ge=1)
    cors_origins: tuple[str, ...] = Field(default=("*",))
    docs_enabled: bool = Field(default=True)


class PerformanceSettings(BaseModel):
    """Performance-related thresholds and runtime safeguards."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    min_free_disk_gb: float = Field(default=10.0, ge=0.0)
    max_memory_percent: float = Field(default=0.85, ge=0.0, le=1.0)
    gc_threshold_seconds: int = Field(default=60, ge=1)
    cache_size_mb: int = Field(default=2048, ge=1)


class ParallelizationSettings(BaseModel):
    """Parallel execution settings for future scaling."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    engine: str = Field(default="ray")
    enabled: bool = Field(default=False)
    workers: int = Field(default=4, ge=1)
    max_workers: int = Field(default=16, ge=1)
    chunk_size: int = Field(default=1000, ge=1)
    use_multiprocessing: bool = Field(default=True)


class FeatureEngineeringSettings(BaseModel):
    """Feature engineering configuration."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    min_observations_per_feature: int = Field(default=252, ge=1)
    max_feature_lag_days: int = Field(default=60, ge=1)
    enable_rolling_features: bool = Field(default=True)
    enable_sentiment_features: bool = Field(default=True)


class AlphaDiscoverySettings(BaseModel):
    """Alpha discovery and generation configuration."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = Field(default=True)
    max_generations: int = Field(default=100, ge=1)
    population_size: int = Field(default=100, ge=1)
    mutation_rate: float = Field(default=0.1, ge=0.0, le=1.0)
    crossover_rate: float = Field(default=0.7, ge=0.0, le=1.0)


class OptimizationSettings(BaseModel):
    """Optimization configuration for portfolio and model tuning."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    engine: OptimizationEngine = Field(default=OptimizationEngine.CVXPY)
    max_iterations: int = Field(default=1000, ge=1)
    tolerance: float = Field(default=1e-8, ge=0.0)
    solver: str = Field(default="highs")


class LibrarySettings(BaseModel):
    """Library-specific runtime settings for the scientific stack."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    numpy: dict[str, Any] = Field(default_factory=lambda: {"precision": "float64"})
    pandas: dict[str, Any] = Field(default_factory=lambda: {"display_max_columns": 50})
    polars: dict[str, Any] = Field(default_factory=lambda: {"strict": True})
    pytorch: dict[str, Any] = Field(default_factory=lambda: {"device": "auto", "dtype": "float32"})
    sklearn: dict[str, Any] = Field(default_factory=lambda: {"n_jobs": -1})
    lightgbm: dict[str, Any] = Field(default_factory=lambda: {"verbosity": -1})
    xgboost: dict[str, Any] = Field(default_factory=lambda: {"verbosity": 0})
    catboost: dict[str, Any] = Field(default_factory=lambda: {"verbose": False})
    optuna: dict[str, Any] = Field(default_factory=lambda: {"sampler": "TPESampler"})
    ray: dict[str, Any] = Field(default_factory=lambda: {"num_cpus": 1})
    dask: dict[str, Any] = Field(default_factory=lambda: {"scheduler": "threads"})
    mlflow: dict[str, Any] = Field(default_factory=lambda: {"tracking_uri": "file://./mlruns"})
    fastapi: dict[str, Any] = Field(default_factory=lambda: {"docs_url": "/docs"})
    streamlit: dict[str, Any] = Field(default_factory=lambda: {"server_headless": True})


class AppSettings(BaseSettings):
    """The composed application settings object.

    This is the single source of truth consumed by the rest of the platform.
    It groups configuration into cohesive, domain-oriented sections, while also
    supporting runtime detection and environmental overrides.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        env_nested_delimiter="__",
        frozen=True,
    )

    general: GeneralSettings = Field(default_factory=GeneralSettings)
    runtime: RuntimeSettings = Field(default_factory=RuntimeSettings)
    paths: PathsSettings = Field(default_factory=PathsSettings)
    data: DataSettings = Field(default_factory=DataSettings)
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    logging: LoggingSettings = Field(default_factory=LoggingSettings)
    machine_learning: MachineLearningSettings = Field(default_factory=MachineLearningSettings)
    backtesting: BacktestingSettings = Field(default_factory=BacktestingSettings)
    portfolio: PortfolioSettings = Field(default_factory=PortfolioSettings)
    risk: RiskSettings = Field(default_factory=RiskSettings)
    execution: ExecutionSettings = Field(default_factory=ExecutionSettings)
    dashboard: DashboardSettings = Field(default_factory=DashboardSettings)
    monitoring: MonitoringSettings = Field(default_factory=MonitoringSettings)
    api: APISettings = Field(default_factory=APISettings)
    performance: PerformanceSettings = Field(default_factory=PerformanceSettings)
    parallelization: ParallelizationSettings = Field(default_factory=ParallelizationSettings)
    feature_engineering: FeatureEngineeringSettings = Field(default_factory=FeatureEngineeringSettings)
    alpha_discovery: AlphaDiscoverySettings = Field(default_factory=AlphaDiscoverySettings)
    optimization: OptimizationSettings = Field(default_factory=OptimizationSettings)
    libraries: LibrarySettings = Field(default_factory=LibrarySettings)
    timezone: TimezoneConfig = Field(default_factory=TimezoneConfig)

    @classmethod
    def from_yaml(cls, config_path: Path | None = None) -> "AppSettings":
        """Build settings from a YAML file when present."""

        payload = _load_yaml_config(config_path=config_path)
        return cls.model_validate(payload)

    @classmethod
    def from_overrides(cls, overrides: Mapping[str, Any] | None = None) -> "AppSettings":
        """Build settings from explicit runtime overrides."""

        payload = _load_yaml_config()
        if overrides:
            payload = _deep_merge(payload, _normalise_overrides(overrides))
        return cls.model_validate(payload)


class SettingsManager:
    """Thread-safe singleton that exposes the configuration object."""

    _instance: AppSettings | None = None
    _instance_lock = threading.RLock()
    _config_path: Path | None = None

    @classmethod
    def get(cls, overrides: Mapping[str, Any] | None = None, config_path: Path | None = None) -> AppSettings:
        """Return the singleton settings instance, creating it on first access."""

        with cls._instance_lock:
            if cls._instance is None or overrides is not None or config_path is not None:
                cls._instance = _build_settings(overrides=overrides, config_path=config_path)
                cls._config_path = config_path
            return cls._instance

    @classmethod
    def reload(cls, overrides: Mapping[str, Any] | None = None, config_path: Path | None = None) -> AppSettings:
        """Reload the settings instance from defaults, YAML and environment."""

        with cls._instance_lock:
            cls._instance = _build_settings(overrides=overrides, config_path=config_path)
            cls._config_path = config_path
            return cls._instance


T = TypeVar("T", bound=BaseModel)


def _deep_merge(base: dict[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """Recursively merge nested dictionaries while preserving immutable defaults."""

    result = deepcopy(base)
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(result.get(key), Mapping):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _normalise_overrides(overrides: Mapping[str, Any]) -> dict[str, Any]:
    """Convert a flat override mapping into the nested structure expected by the settings model."""

    result: dict[str, Any] = {}
    for raw_key, value in overrides.items():
        if not isinstance(raw_key, str) or not raw_key.strip():
            continue
        key = raw_key.strip().lower()
        if "__" in key:
            parts = [part for part in key.split("__") if part]
            current = result
            for part in parts[:-1]:
                current = current.setdefault(part, {})
            current[parts[-1]] = value
        else:
            result[key] = value
    return result


def _load_yaml_config(config_path: Path | None = None) -> dict[str, Any]:
    """Load YAML settings from the filesystem if available."""

    candidates: list[Path] = []
    if config_path is not None:
        candidates.append(Path(config_path).expanduser().resolve())
    else:
        root = Path(__file__).resolve().parents[1]
        for filename in DEFAULT_CONFIG_FILENAMES:
            candidates.append(root / filename)
            candidates.append(root / "config" / filename)

    for candidate in candidates:
        if not candidate.exists() or not candidate.is_file():
            continue
        try:
            with candidate.open("r", encoding="utf-8") as handle:
                data = yaml.safe_load(handle) or {}
            if isinstance(data, dict):
                return data
            raise ValueError(f"YAML configuration file must contain a mapping at the top level: {candidate}")
        except yaml.YAMLError as exc:  # pragma: no cover - defensive branch
            raise ValueError(f"Invalid YAML configuration in {candidate}: {exc}") from exc

    return {}


def _build_settings(overrides: Mapping[str, Any] | None = None, config_path: Path | None = None) -> AppSettings:
    """Construct the settings object from defaults, YAML, environment and overrides."""

    defaults = AppSettings.model_construct()
    payload = defaults.model_dump(mode="python")
    yaml_payload = _load_yaml_config(config_path=config_path)
    env_payload = _environment_overrides_from_os()
    merged = _deep_merge(payload, yaml_payload)
    merged = _deep_merge(merged, env_payload)
    if overrides:
        merged = _deep_merge(merged, _normalise_overrides(overrides))

    settings = AppSettings.model_validate(merged)
    _validate_runtime_environment(settings)
    _ensure_required_directories(settings)
    return settings


def _environment_overrides_from_os() -> dict[str, Any]:
    """Collect environment overrides into the nested structure expected by the settings model."""

    mapping: dict[str, Any] = {}
    for raw_key, value in os.environ.items():
        key = raw_key.strip().lower()
        if not key:
            continue
        parsed_value = _parse_env_value(value)
        if "__" in key:
            parts = [part for part in key.split("__") if part]
            current = mapping
            for part in parts[:-1]:
                current = current.setdefault(part, {})
            current[parts[-1]] = parsed_value
        else:
            mapping[key] = parsed_value
    return mapping


def _parse_env_value(value: str) -> Any:
    """Parse simple environment values into native Python types."""

    if value.lower() in {"true", "false"}:
        return value.lower() == "true"
    if value.lower() in {"null", "none"}:
        return None
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        pass
    if value.startswith("[") or value.startswith("{"):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
    return value


def _validate_runtime_environment(settings: AppSettings) -> None:
    """Validate the runtime environment against declared minimum requirements."""

    current = sys.version_info[:2]
    minimum = tuple(settings.general.python_min_version)
    recommended = RECOMMENDED_PYTHON_VERSION
    if current < minimum:
        raise RuntimeError(
            f"Python {minimum[0]}.{minimum[1]} or newer is required; found {platform.python_version()}"
        )
    if current < recommended:
        LOGGER.warning(
            "Python %s.%s detected; Python %s.%s or newer is recommended for production workloads.",
            current[0],
            current[1],
            recommended[0],
            recommended[1],
        )

    if settings.runtime.cpu_count < 1:
        raise RuntimeError("The detected CPU count must be at least 1.")

    if settings.runtime.memory_total_gb <= 0:
        raise RuntimeError("The detected total memory is invalid.")

    if settings.parallelization.workers < 1:
        raise RuntimeError("Parallelization workers must be at least 1.")

    if settings.general.max_assets <= 0 or settings.general.max_features <= 0 or settings.general.max_models <= 0:
        raise RuntimeError("Maximum assets, features and models must all be positive integers.")

    if settings.general.environment == Environment.PRODUCTION and settings.logging.level == LogLevel.DEBUG:
        raise RuntimeError("Debug logging is not allowed in production mode.")


def _ensure_required_directories(settings: AppSettings) -> None:
    """Create required directories and validate their writability."""

    for name, path in settings.paths.resolved_paths.items():
        path.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            raise RuntimeError(f"Required directory could not be created: {path}")
        if not path.is_dir():
            raise RuntimeError(f"Required path is not a directory: {path}")
        try:
            test_file = path / ".write_test"
            with test_file.open("w", encoding="utf-8") as handle:
                handle.write("ok")
            test_file.unlink(missing_ok=True)
        except OSError as exc:
            raise RuntimeError(f"Directory is not writable: {path}") from exc

    disk_free_gb = shutil.disk_usage(str(settings.paths.root_dir)).free / (1024**3)
    if disk_free_gb < settings.performance.min_free_disk_gb:
        raise RuntimeError(
            f"Insufficient available disk space: {disk_free_gb:.2f} GB available, "
            f"minimum required is {settings.performance.min_free_disk_gb:.2f} GB"
        )


def get_settings(overrides: Mapping[str, Any] | None = None, config_path: Path | None = None) -> AppSettings:
    """Return the singleton application settings instance.

    Args:
        overrides: Optional key/value overrides that should take precedence over
            YAML and environment values.
        config_path: Optional explicit YAML configuration file.

    Returns:
        A fully validated and initialized settings object.
    """

    return SettingsManager.get(overrides=overrides, config_path=config_path)


def reload_settings(overrides: Mapping[str, Any] | None = None, config_path: Path | None = None) -> AppSettings:
    """Reload the singleton settings object from scratch."""

    return SettingsManager.reload(overrides=overrides, config_path=config_path)


def validate() -> AppSettings:
    """Validate the current singleton settings and return it.

    Raises:
        RuntimeError: If the current configuration is invalid.
    """

    settings = get_settings()
    _validate_runtime_environment(settings)
    _ensure_required_directories(settings)
    return settings


def summary() -> dict[str, Any]:
    """Return a compact summary of the active configuration."""

    settings = get_settings()
    return {
        "project_name": settings.general.project_name,
        "environment": settings.general.environment.value,
        "root_dir": str(settings.paths.root_dir),
        "data_dir": str(settings.paths.data_dir),
        "cache_dir": str(settings.paths.cache_dir),
        "log_dir": str(settings.paths.log_dir),
        "model_dir": str(settings.paths.model_dir),
        "report_dir": str(settings.paths.report_dir),
        "database_dir": str(settings.paths.database_dir),
        "feature_dir": str(settings.paths.feature_dir),
        "temp_dir": str(settings.paths.temp_dir),
        "notebook_dir": str(settings.paths.notebook_dir),
        "cpu_count": settings.runtime.cpu_count,
        "memory_total_gb": settings.runtime.memory_total_gb,
        "workers": settings.parallelization.workers,
        "backend": settings.database.backend.value,
        "api_port": settings.api.port,
    }


def export_yaml(path: str | Path | None = None) -> Path:
    """Export the active settings to YAML.

    Args:
        path: Optional output path. If omitted, the configuration is written to
            the project root as settings.generated.yaml.

    Returns:
        The path that was written.
    """

    settings = get_settings()
    target = Path(path) if path is not None else settings.paths.root_dir / "settings.generated.yaml"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(yaml.safe_dump(settings.model_dump(mode="python"), sort_keys=False), encoding="utf-8")
    return target


def export_json(path: str | Path | None = None) -> Path:
    """Export the active settings to JSON.

    Args:
        path: Optional output path. If omitted, the configuration is written to
            the project root as settings.generated.json.

    Returns:
        The path that was written.
    """

    settings = get_settings()
    target = Path(path) if path is not None else settings.paths.root_dir / "settings.generated.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(settings.model_dump(mode="python"), indent=2, sort_keys=True), encoding="utf-8")
    return target


def example_usage() -> None:
    """Demonstrate the intended usage of the configuration system."""

    settings = get_settings()
    print(f"Project: {settings.general.project_name}")
    print(f"Environment: {settings.general.environment.value}")
    print(f"Root directory: {settings.paths.root_dir}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    LOGGER.info("Initializing Finding Alphas configuration")
    settings = get_settings()
    validate()
    LOGGER.info("Configuration validated successfully")
    print("Configuration OK")
    print(json.dumps(summary(), indent=2, sort_keys=True))
