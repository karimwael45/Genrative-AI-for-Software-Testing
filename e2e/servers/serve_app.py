"""Run the real FastAPI app for the UI end-to-end tests.

Env: PORT, DBDIR (scratch database folder, never the repo data/ folder),
CFG (JSON merged into the model config), plus GROQ_API_KEY / OLLAMA_BASE_URL.
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from app import storage  # noqa: E402

storage.DATA_DIR = Path(os.environ["DBDIR"])
storage.DATA_DIR.mkdir(parents=True, exist_ok=True)

import model.model as model_module  # noqa: E402

_load = model_module.load_model_config


def merged_config():
    cfg = _load()
    for key, value in json.loads(os.environ.get("CFG", "{}")).items():
        if isinstance(value, dict) and isinstance(cfg.get(key), dict):
            for key2, value2 in value.items():
                old = cfg[key].get(key2)
                cfg[key][key2] = {**old, **value2} if isinstance(value2, dict) and isinstance(old, dict) else value2
        else:
            cfg[key] = value
    return cfg


model_module.load_model_config = merged_config

import uvicorn  # noqa: E402

from app.app import app  # noqa: E402

uvicorn.run(app, host="127.0.0.1", port=int(os.environ["PORT"]), log_level="warning")
