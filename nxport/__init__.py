"""Switch-to-Android/PC Recompilation & NCE Porting Toolkit."""

from pathlib import Path

__version__ = "0.1.0"

DEFAULT_RUNTIME_DIR = Path("/home/ekolepi/proyek/dnfduel-android")
CACHE_DIR = Path.home() / ".cache" / "nxport"
TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
