"""Professional logging infrastructure for the Finding Alphas platform.

This module implements a production-grade logging layer built on top of Loguru.
It is designed to be:

- modular and extensible
- thread-safe and safe for concurrent execution
- performant under high-throughput workloads
- easily configurable through the global settings object
- compatible with development, testing, and production environments

The design uses a small number of well-defined abstractions:

- a central logger manager that owns the active sinks
- module-aware logger accessors
- specialized sinks for operational, error, warning, performance and domain logs
- decorators and context managers for automatic instrumentation

The module is intentionally self-contained and does not depend on any external
configuration file beyond the application settings object.
"""

from __future__ import annotations

import gc
import logging
import os
import platform
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from functools import wraps
from pathlib import Path
from typing import Any, Callable, Iterator, TypeVar, cast

import psutil
from loguru import Logger, logger

try:
    from config.settings import Environment, LogLevel, get_settings
except ImportError as exc:  # pragma: no cover - defensive import path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    try:
        from config.settings import Environment, LogLevel, get_settings
    except ImportError as import_exc:  # pragma: no cover - defensive import path
        raise RuntimeError("The logging module requires the application settings module to be importable.") from import_exc

LOGGER_NAME = "finding_alphas.logging"
PROJECT_VERSION = "0.1.0"
DEFAULT_LOG_DIR_NAME = "logs"
DEFAULT_FORMAT = "{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | {name}:{function}:{line} | {message}"
DEFAULT_COLOR_FORMAT = "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | <level>{level: <8}</level> | <cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> | <level>{message}</level>"

F = TypeVar("F", bound=Callable[..., Any])


@dataclass(frozen=True)
class SinkConfiguration:
    """Configuration values for a single Loguru sink."""

    path: Path
    level: str
    rotation: str | None = None
    retention: str | None = None
    compression: str | None = None
    encoding: str = "utf-8"
    enqueue: bool = False
    serialize: bool = False
    filter: Callable[[dict[str, Any]], bool] | None = None
    colorize: bool = False
    format_string: str | None = None


class LoggingInfrastructureError(RuntimeError):
    """Raised when the logging infrastructure cannot be initialized correctly."""


class LoggingManager:
    """Central orchestrator for the Loguru-based logging stack.

    The manager owns the active sinks and ensures that handlers are not duplicated
    across repeated configuration calls. It is thread-safe and reconfigures the
    global Loguru logger deterministically whenever the configuration changes.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._initialized = False
        self._console_enabled = True
        self._current_level = "INFO"
        self._disabled_modules: set[str] = set()
        self._enabled_modules: set[str] = set()
        self._sink_ids: list[int] = []
        self._log_dir: Path | None = None
        self._logger: Logger = logger

    def setup(self) -> Logger:
        """Initialize the logging stack from the active settings object."""

        with self._lock:
            settings = get_settings()
            self._validate_settings(settings)
            self._log_dir = settings.paths.log_dir
            self._log_dir.mkdir(parents=True, exist_ok=True)
            self._current_level = settings.logging.level.value
            self._console_enabled = settings.logging.log_to_console
            self._configure_sinks(settings)
            self._initialized = True
            self._logger = logger
            self._log_startup_event(settings)
            return self._logger

    def shutdown(self) -> None:
        """Stop the active logging stack and remove all sinks."""

        with self._lock:
            if not self._initialized:
                return
            self._log_shutdown_event()
            for sink_id in self._sink_ids:
                self._logger.remove(sink_id)
            self._sink_ids.clear()
            self._initialized = False

    def get_logger(self, name: str | None = None) -> Logger:
        """Return a module-aware logger instance.

        Args:
            name: Optional module name that will be bound to every emitted record.

        Returns:
            A Loguru logger with the current configuration applied.
        """

        with self._lock:
            if not self._initialized:
                self.setup()
            if name is None:
                return self._logger
            return self._logger.bind(module=name)

    def change_level(self, level: str | LogLevel | int) -> None:
        """Change the minimum level for the active logger stack."""

        with self._lock:
            if isinstance(level, LogLevel):
                level_value = level.value
            elif isinstance(level, str):
                level_value = level.upper()
            else:
                level_value = str(level)
            self._current_level = level_value
            if self._initialized:
                self._reconfigure_existing_sinks()

    def disable_console(self) -> None:
        """Disable the console sink without removing the file-based sinks."""

        with self._lock:
            self._console_enabled = False
            if self._initialized:
                self._reconfigure_existing_sinks()

    def enable_console(self) -> None:
        """Re-enable the console sink after it has been disabled."""

        with self._lock:
            self._console_enabled = True
            if self._initialized:
                self._reconfigure_existing_sinks()

    def disable_module(self, module_name: str) -> None:
        """Disable logs emitted from a specific module or package subtree."""

        with self._lock:
            self._disabled_modules.add(module_name)
            if self._initialized:
                self._reconfigure_existing_sinks()

    def enable_module(self, module_name: str) -> None:
        """Re-enable logs emitted from a specific module or package subtree."""

        with self._lock:
            self._disabled_modules.discard(module_name)
            self._enabled_modules.discard(module_name)
            if self._initialized:
                self._reconfigure_existing_sinks()

    def enable_only_modules(self, *module_names: str) -> None:
        """Restrict logging to the provided module names and their submodules."""

        with self._lock:
            self._enabled_modules = set(module_names)
            if self._initialized:
                self._reconfigure_existing_sinks()

    def _validate_settings(self, settings: Any) -> None:
        """Validate the active settings object before applying them."""

        if settings.paths.log_dir is None:
            raise LoggingInfrastructureError("The settings object does not define a log directory.")
        if settings.logging.level is None:
            raise LoggingInfrastructureError("The settings object does not define a logging level.")

    def _configure_sinks(self, settings: Any) -> None:
        """Create all configured sinks for the active settings object."""

        self._logger.remove(*self._sink_ids)
        self._sink_ids.clear()
        try:
            self._logger.level("TRACE", no=5, color="<cyan>", icon="✦")
        except ValueError:
            pass

        settings = get_settings()
        log_dir = settings.paths.log_dir
        log_dir.mkdir(parents=True, exist_ok=True)

        base_level = self._current_level.upper()
        async_logging = settings.parallelization.enabled and settings.general.environment == Environment.PRODUCTION
        common_kwargs = {
            "level": base_level,
            "enqueue": async_logging,
            "rotation": settings.logging.file_rotation_mb and f"{settings.logging.file_rotation_mb} MB",
            "retention": f"{settings.logging.retention_days} days",
            "compression": "zip",
            "encoding": "utf-8",
            "backtrace": True,
            "diagnose": True,
        }

        sink_specs: list[SinkConfiguration] = [
            SinkConfiguration(path=log_dir / "general.log", level=base_level, rotation="100 MB", retention="30 days", compression="zip", encoding="utf-8", enqueue=async_logging),
            SinkConfiguration(path=log_dir / "errors.log", level="ERROR", rotation="100 MB", retention="90 days", compression="zip", encoding="utf-8", enqueue=async_logging),
            SinkConfiguration(path=log_dir / "warnings.log", level="WARNING", rotation="100 MB", retention="90 days", compression="zip", encoding="utf-8", enqueue=async_logging),
            SinkConfiguration(path=log_dir / "performance.log", level="INFO", rotation="100 MB", retention="30 days", compression="zip", encoding="utf-8", enqueue=async_logging, filter=lambda record: record.get("extra", {}).get("channel") == "performance"),
            SinkConfiguration(path=log_dir / "backtest.log", level="INFO", rotation="100 MB", retention="30 days", compression="zip", encoding="utf-8", enqueue=async_logging, filter=lambda record: record.get("extra", {}).get("channel") == "backtest"),
            SinkConfiguration(path=log_dir / "training.log", level="INFO", rotation="100 MB", retention="30 days", compression="zip", encoding="utf-8", enqueue=async_logging, filter=lambda record: record.get("extra", {}).get("channel") == "training"),
            SinkConfiguration(path=log_dir / "execution.log", level="INFO", rotation="100 MB", retention="30 days", compression="zip", encoding="utf-8", enqueue=async_logging, filter=lambda record: record.get("extra", {}).get("channel") == "execution"),
            SinkConfiguration(path=log_dir / "dashboard.log", level="INFO", rotation="100 MB", retention="30 days", compression="zip", encoding="utf-8", enqueue=async_logging, filter=lambda record: record.get("extra", {}).get("channel") == "dashboard"),
            SinkConfiguration(path=log_dir / "api.log", level="INFO", rotation="100 MB", retention="30 days", compression="zip", encoding="utf-8", enqueue=async_logging, filter=lambda record: record.get("extra", {}).get("channel") == "api"),
        ]

        for spec in sink_specs:
            file_path = spec.path
            file_path.parent.mkdir(parents=True, exist_ok=True)
            self._sink_ids.append(
                self._logger.add(
                    file_path,
                    level=spec.level,
                    rotation=spec.rotation,
                    retention=spec.retention,
                    compression=spec.compression,
                    encoding=spec.encoding,
                    enqueue=spec.enqueue,
                    serialize=spec.serialize,
                    colorize=False,
                    format=DEFAULT_FORMAT,
                    filter=cast(Any, self._build_filter(spec.filter)),
                )
            )

        if self._console_enabled:
            self._sink_ids.append(
                self._logger.add(
                    sys.stdout,
                    level=base_level,
                    enqueue=async_logging,
                    colorize=True,
                    format=DEFAULT_COLOR_FORMAT,
                    filter=cast(Any, self._module_filter),
                )
            )

        self._initialized = True

    def _reconfigure_existing_sinks(self) -> None:
        """Rebuild the sink set after a runtime change."""

        settings = get_settings()
        self._configure_sinks(settings)

    def _build_filter(self, extra_filter: Callable[[dict[str, Any]], bool] | None) -> Callable[[dict[str, Any]], bool]:
        """Build a composite filter that applies module-level gating and extra domain filters."""

        def combined_filter(record: dict[str, Any]) -> bool:
            if not self._passes_module_filter(record):
                return False
            if extra_filter is not None and not extra_filter(record):
                return False
            return True

        return combined_filter

    def _passes_module_filter(self, record: dict[str, Any]) -> bool:
        """Return True if the record should be passed by module-level rules."""

        module_name = str(record.get("extra", {}).get("module") or record.get("name") or "")
        if not module_name:
            return True

        if module_name in self._disabled_modules:
            return False
        if self._enabled_modules:
            return any(module_name == name or module_name.startswith(f"{name}.") for name in self._enabled_modules)
        return True

    def _module_filter(self, record: dict[str, Any]) -> bool:
        """Filter records for console output by module-level settings."""

        return self._passes_module_filter(record)

    def _log_startup_event(self, settings: Any) -> None:
        """Emit a startup record containing runtime metadata."""

        self._logger.info(
            "Logging infrastructure initialized for {project} in {environment} on {os_name} {os_release} ({arch})",
            project=settings.general.project_name,
            environment=settings.general.environment.value,
            os_name=settings.runtime.os_name,
            os_release=settings.runtime.os_release,
            arch=settings.runtime.architecture,
        )
        self._logger.bind(channel="performance").info(
            "System profile: CPU={cpu_count}, RAM={memory_total_gb} GB, Python={python_version}, Project={project_version}",
            cpu_count=settings.runtime.cpu_count,
            memory_total_gb=settings.runtime.memory_total_gb,
            python_version=settings.runtime.python_version,
            project_version=PROJECT_VERSION,
        )

    def _log_shutdown_event(self) -> None:
        """Emit a shutdown record before sinks are dismantled."""

        self._logger.info("Logging infrastructure shutting down")


_MANAGER = LoggingManager()


def setup_logging() -> Logger:
    """Initialize the logging stack and return the active logger.

    Returns:
        The configured Loguru logger instance.
    """

    return _MANAGER.setup()


def shutdown_logging() -> None:
    """Shut down the active logging stack and remove all sinks."""

    _MANAGER.shutdown()


def get_logger(name: str | None = None) -> Logger:
    """Return a logger bound to the provided module name.

    Args:
        name: Optional module name. If omitted, returns the root logger.

    Returns:
        A Loguru logger instance.
    """

    return _MANAGER.get_logger(name)


def change_level(level: str | LogLevel | int) -> None:
    """Change the minimum logging level across the active sinks."""

    _MANAGER.change_level(level)


def disable_console() -> None:
    """Disable the console sink while keeping file-based sinks active."""

    _MANAGER.disable_console()


def enable_console() -> None:
    """Re-enable the console sink."""

    _MANAGER.enable_console()


def disable_module_logging(module_name: str) -> None:
    """Disable logs produced by the provided module or package subtree."""

    _MANAGER.disable_module(module_name)


def enable_module_logging(module_name: str) -> None:
    """Re-enable logs produced by the provided module or package subtree."""

    _MANAGER.enable_module(module_name)


def enable_only_modules(*module_names: str) -> None:
    """Restrict logging output to only the specified modules and submodules."""

    _MANAGER.enable_only_modules(*module_names)


def log_exception(exc: BaseException, *, logger_obj: Logger | None = None, extra: dict[str, Any] | None = None) -> None:
    """Log an exception with structured context and memory information.

    Args:
        exc: The exception instance to log.
        logger_obj: Optional logger override. If omitted, the configured global logger is used.
        extra: Optional structured context payload.
    """

    target = logger_obj or get_logger()
    memory_mb = psutil.virtual_memory().used / (1024**2)
    context = {"memory_mb": round(memory_mb, 2)}
    if extra:
        context.update(extra)
    target.bind(channel="error").exception("Unhandled exception: {message}", message=str(exc), **context)


def benchmark(function: Callable[..., Any] | None = None, *, name: str | None = None) -> Callable[..., Any] | Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator that records execution time and memory usage for a callable.

    The wrapper logs the duration in milliseconds along with the current memory
    footprint. It can be used either as a decorator or via direct invocation.
    """

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            start = time.perf_counter()
            memory_before = psutil.virtual_memory().used / (1024**2)
            try:
                return func(*args, **kwargs)
            except BaseException as exc:  # pragma: no cover - defensive instrumentation
                log_exception(exc, extra={"function": getattr(func, "__name__", "unknown"), "duration_ms": round((time.perf_counter() - start) * 1000, 3), "memory_before_mb": round(memory_before, 2)})
                raise
            finally:
                duration_ms = round((time.perf_counter() - start) * 1000, 3)
                memory_after = psutil.virtual_memory().used / (1024**2)
                get_logger().bind(channel="performance").info(
                    "Benchmark {function} completed in {duration_ms:.3f} ms | memory before={memory_before_mb:.2f} MB | memory after={memory_after_mb:.2f} MB",
                    function=func.__name__,
                    duration_ms=duration_ms,
                    memory_before_mb=round(memory_before, 2),
                    memory_after_mb=round(memory_after, 2),
                )

        return wrapper

    if function is None:
        return decorator
    return decorator(function)


@contextmanager
def measure_execution(label: str, *, logger_obj: Logger | None = None, channel: str = "performance") -> Iterator[None]:
    """Context manager that measures the elapsed time of a block of code.

    Args:
        label: Human-readable label for the measured section.
        logger_obj: Optional logger override. If omitted, the configured global logger is used.
        channel: Optional channel tag used to route the record to a specialized sink.
    """

    target = logger_obj or get_logger()
    start = time.perf_counter()
    memory_before = psutil.virtual_memory().used / (1024**2)
    try:
        yield
    finally:
        duration_ms = round((time.perf_counter() - start) * 1000, 3)
        memory_after = psutil.virtual_memory().used / (1024**2)
        target.bind(channel=channel).info(
            "Execution completed for {label} in {duration_ms:.3f} ms | memory before={memory_before_mb:.2f} MB | memory after={memory_after_mb:.2f} MB",
            label=label,
            duration_ms=duration_ms,
            memory_before_mb=round(memory_before, 2),
            memory_after_mb=round(memory_after, 2),
        )


def log_execution_time(func: F | None = None, *, logger_obj: Logger | None = None, channel: str = "performance") -> F | Callable[[F], F]:
    """Decorator that logs execution time for the wrapped function.

    Args:
        func: The callable to decorate.
        logger_obj: Optional logger override.
        channel: Channel tag used for routing to the performance sink.

    Returns:
        A decorated callable that logs execution timing before and after execution.
    """

    def decorator(target: F) -> F:
        @wraps(target)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            start = time.perf_counter()
            try:
                return target(*args, **kwargs)
            finally:
                duration_ms = round((time.perf_counter() - start) * 1000, 3)
                (logger_obj or get_logger()).bind(channel=channel).info(
                    "Execution time for {function}: {duration_ms:.3f} ms",
                    function=getattr(target, "__name__", "unknown"),
                    duration_ms=duration_ms,
                )

        return cast(F, wrapper)

    if func is None:
        return decorator
    return decorator(func)


def log_exceptions(func: F | None = None, *, logger_obj: Logger | None = None) -> F | Callable[[F], F]:
    """Decorator that logs exceptions thrown by a function.

    Args:
        func: The callable to decorate.
        logger_obj: Optional logger override.

    Returns:
        A decorated callable that logs exceptions and re-raises them.
    """

    def decorator(target: F) -> F:
        @wraps(target)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            try:
                return target(*args, **kwargs)
            except BaseException as exc:  # pragma: no cover - defensive instrumentation
                log_exception(exc, logger_obj=logger_obj, extra={"function": getattr(target, "__name__", "unknown")})
                raise

        return cast(F, wrapper)

    if func is None:
        return decorator
    return decorator(func)


def collect_system_snapshot() -> dict[str, Any]:
    """Collect a structured snapshot of the current execution environment."""

    settings = get_settings()
    return {
        "project": settings.general.project_name,
        "environment": settings.general.environment.value,
        "python_version": settings.runtime.python_version,
        "os_name": settings.runtime.os_name,
        "os_release": settings.runtime.os_release,
        "architecture": settings.runtime.architecture,
        "cpu_count": settings.runtime.cpu_count,
        "memory_total_gb": settings.runtime.memory_total_gb,
        "memory_available_gb": settings.runtime.memory_available_gb,
        "project_version": PROJECT_VERSION,
    }


if __name__ == "__main__":
    setup_logging()
    logger = get_logger("finding_alphas.demo")
    logger.info("Logging system initialized successfully")
    with measure_execution("demo workload"):
        time.sleep(0.01)
    log_exception(RuntimeError("demo exception"))
    shutdown_logging()
