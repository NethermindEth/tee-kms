"""Configuration management for Guardian CLI"""

import yaml
from pathlib import Path
from typing import Dict, Optional


class GuardianConfig:
    def __init__(self):
        self.config_path = Path.home() / ".guardian" / "config.yaml"
        self.config_dir = self.config_path.parent
        self._config: Optional[Dict] = None

    def exists(self) -> bool:
        """Check if configuration file exists"""
        return self.config_path.exists()

    def get(self) -> Dict:
        """Get configuration, loading from file if needed"""
        if self._config is None:
            self.load()
        return self._config or {}

    def load(self):
        """Load configuration from file"""
        if self.config_path.exists():
            with open(self.config_path, "r") as f:
                self._config = yaml.safe_load(f)
        else:
            self._config = {}

    def save(self, config: Dict):
        """Save configuration to file"""
        self.config_dir.mkdir(exist_ok=True)
        with open(self.config_path, "w") as f:
            yaml.dump(config, f, default_flow_style=False)
        self._config = config

    def get_remote_config(self) -> Dict:
        """Get remote server configuration"""
        return self.get().get("remote", {})

    def get_paths_config(self) -> Dict:
        """Get paths configuration"""
        return self.get().get("paths", {})

    def get_connection_config(self) -> Dict:
        """Get connection configuration"""
        return self.get().get("connection", {})
