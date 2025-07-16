"""Optimized configuration management for Guardian CLI with caching"""

import os
import threading
import time
from pathlib import Path
from typing import Dict, Optional


class GuardianConfig:
    """Thread-safe configuration manager with caching and file watching"""

    _instance = None
    _lock = threading.RLock()

    def __new__(cls):
        """Singleton pattern for config sharing across threads"""
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
            return cls._instance

    def __init__(self):
        if self._initialized:
            return

        self.config_path = Path.home() / ".guardian" / "config.yaml"
        self.config_dir = self.config_path.parent
        self._config: Optional[Dict] = None
        self._config_mtime: Optional[float] = None
        self._cache_lock = threading.RLock()
        self._initialized = True

    def exists(self) -> bool:
        """Check if configuration file exists"""
        return self.config_path.exists()

    def _should_reload(self) -> bool:
        """Check if config file has been modified since last load"""
        if not self.config_path.exists():
            return self._config is not None  # File was deleted

        try:
            current_mtime = self.config_path.stat().st_mtime
            return self._config_mtime is None or current_mtime > self._config_mtime
        except OSError:
            return True

    def get(self) -> Dict:
        """Get configuration with intelligent caching"""
        with self._cache_lock:
            # Fast path: return cached config if still valid
            if self._config is not None and not self._should_reload():
                return self._config

            # Slow path: reload from disk
            self.load()
            return self._config or {}

    def load(self):
        """Load configuration from file with caching"""
        # ruff: noqa: E402
        import yaml

        try:
            if self.config_path.exists():
                with open(self.config_path, "r") as f:
                    self._config = yaml.safe_load(f)
                self._config_mtime = self.config_path.stat().st_mtime
            else:
                self._config = {}
                self._config_mtime = None
        except (OSError, yaml.YAMLError) as e:
            # Fallback to empty config on error
            self._config = {}
            self._config_mtime = None

    def save(self, config: Dict):
        """Save configuration to file and update cache"""
        # ruff: noqa: E402
        import yaml

        with self._cache_lock:
            self.config_dir.mkdir(exist_ok=True)
            with open(self.config_path, "w") as f:
                yaml.dump(config, f, default_flow_style=False)
            self._config = config
            self._config_mtime = self.config_path.stat().st_mtime

    def get_remote_config(self) -> Dict:
        """Get remote server configuration (cached)"""
        return self.get().get("remote", {})

    def get_paths_config(self) -> Dict:
        """Get paths configuration (cached)"""
        return self.get().get("paths", {})

    def get_connection_config(self) -> Dict:
        """Get connection configuration (cached)"""
        return self.get().get("connection", {})

    def invalidate_cache(self):
        """Force cache invalidation (for testing)"""
        with self._cache_lock:
            self._config = None
            self._config_mtime = None


# Pre-instantiate for faster access
_config_instance = GuardianConfig()


def get_config() -> GuardianConfig:
    """Get the global config instance (optimized)"""
    return _config_instance
