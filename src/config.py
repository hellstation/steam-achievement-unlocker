import json
from pathlib import Path
import os
import tempfile

from .constants import CONFIG_FILE, GAMES_CACHE_FILE


def _read_json(path: Path, default):
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else default
        except Exception:
            pass
    return default


def _write_json(path: Path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as tmp:
        try:
            json.dump(data, tmp, indent=2, ensure_ascii=False)
            tmp.flush()
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def load_config() -> dict:
    return _read_json(CONFIG_FILE, {})


def save_config(cfg: dict):
    _write_json(CONFIG_FILE, cfg)


def load_games_cache() -> dict:
    return _read_json(GAMES_CACHE_FILE, {})


def save_games_cache(cache: dict):
    _write_json(GAMES_CACHE_FILE, cache)
