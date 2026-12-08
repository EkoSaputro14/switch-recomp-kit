"""Switch-to-Android/PC Recompilation & NCE Porting Toolkit."""

import os
from pathlib import Path

__version__ = "0.1.0"


def _default_runtime_dir() -> Path:
    env = os.environ.get("NXPORT_RUNTIME_DIR")
    if env:
        return Path(env).expanduser()
    sibling = Path(__file__).resolve().parent.parent.parent / "dnfduel-android"
    if sibling.is_dir():
        return sibling
    return Path.cwd()


DEFAULT_RUNTIME_DIR = _default_runtime_dir()
CACHE_DIR = Path.home() / ".cache" / "nxport"
TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
