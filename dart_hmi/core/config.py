"""配置持久化：串口、界面、安全策略、路径。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = ROOT / "config"
LOG_DIR = ROOT / "logs"
SETTINGS_PATH = CONFIG_DIR / "settings.json"
CALIB_PATH = CONFIG_DIR / "calibration.json"

DEFAULTS: dict[str, Any] = {
    "serial": {
        "port": "",
        "baud": 921600,
        "simulated": True,
        "auto_reconnect": False,
    },
    "ui": {
        "wave_window_s": 20.0,
        "confirm_fire": True,
        "nav_collapsed": False,
        "last_page": 0,
    },
    "safety": {
        "require_selfcheck": True,
        "confirm_arm": False,
        "auto_estop_on_close": True,
    },
    "target": {
        "type": 0,
        "distance_m": 16.0,
        "yaw_deg": 0.0,
    },
}


class AppConfig:
    def __init__(self, path: Path = SETTINGS_PATH) -> None:
        self.path = path
        self.data: dict[str, Any] = json.loads(json.dumps(DEFAULTS))
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for section, values in raw.items():
            if isinstance(values, dict) and section in self.data:
                self.data[section].update(values)
            else:
                self.data[section] = values

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def get(self, section: str, key: str, default: Any = None) -> Any:
        return self.data.get(section, {}).get(key, default)

    def set(self, section: str, key: str, value: Any) -> None:
        self.data.setdefault(section, {})[key] = value


def ensure_dirs() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
