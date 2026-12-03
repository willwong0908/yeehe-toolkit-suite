from __future__ import annotations

import os
from pathlib import Path

from ..storage import get_app_paths, get_app_root


APP_DIR = get_app_root()
APP_PATHS = get_app_paths()
BUNDLE_DIR = APP_DIR
BASE_DIR = APP_DIR
_store = Path(os.environ["YEEHE_AI_REVIEW_DATA_ROOT"]) if os.environ.get("YEEHE_AI_REVIEW_DATA_ROOT") else APP_PATHS.output_dir / "ai_review"
DATA_DIR = _store / "data"
UPLOADS_DIR = _store / "uploads"
OUTPUTS_DIR = _store / "outputs"
TERM_BASES_DIR = _store / "term_bases"
STATIC_DIR = APP_DIR / "static"
DB_PATH = DATA_DIR / "app.sqlite3"

HOST = "127.0.0.1"
PORT = 8765

SUPPORTED_EXCEL_EXTENSIONS = {".xlsx", ".xlsm", ".xls"}
SUPPORTED_XLIFF_EXTENSIONS = {".xlf", ".xliff"}


def ensure_directories() -> None:
    for directory in (DATA_DIR, UPLOADS_DIR, OUTPUTS_DIR, TERM_BASES_DIR):
        directory.mkdir(parents=True, exist_ok=True)
