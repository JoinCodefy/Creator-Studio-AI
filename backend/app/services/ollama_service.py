from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Type, TypeVar

import httpx
from pydantic import BaseModel

from ..db.database import Database, get_db
from .hardware import detect_hardware

T = TypeVar("T", bound=BaseModel)


def _find_ollama_exe() -> Optional[str]:
    found = shutil.which("ollama")
    if found:
        return found
    local_app = os.environ.get("LOCALAPPDATA", "")
    cand = Path(local_app) / "Programs" / "Ollama" / "ollama.exe"
    if cand.exists():
        return str(cand)
    return None


class OllamaService:
    """Offline local LLM runtime client using Ollama on 127.0.0.1:11434."""

    def __init__(self, db: Optional[Database] = None) -> None:
        self.db = db or get_db()

    def get_settings(self) -> Dict[str, Any]:
        cfg = self.db.get_setting("ollama", {}) or {}
        return {
            "base_url": cfg.get("base_url", "http://127.0.0.1:11434"),
            "selected_model": cfg.get("selected_model", ""),
            "auto_fallback": bool(cfg.get("auto_fallback", True)),
        }

    def update_settings(self, base_url: str, selected_model: str, auto_fallback: bool = True) -> Dict[str, Any]:
        # Restrict Ollama base URL to localhost/127.0.0.1 for local security
        clean_url = base_url.strip().rstrip("/")
        if not (clean_url.startswith("http://127.0.0.1") or clean_url.startswith("http://localhost")):
            raise ValueError("Ollama base_url must remain bound to localhost/127.0.0.1.")
        cfg = {
            "base_url": clean_url,
            "selected_model": selected_model.strip(),
            "auto_fallback": bool(auto_fallback),
        }
        self.db.set_setting("ollama", cfg)
        return cfg

    def get_status(self) -> Dict[str, Any]:
        cfg = self.get_settings()
        base_url = cfg["base_url"]
        cli_path = _find_ollama_exe()
        running = False
        models: List[Dict[str, Any]] = []
        error = ""
        try:
            with httpx.Client(timeout=3.0) as client:
                r = client.get(f"{base_url}/api/tags")
                if r.status_code == 200:
                    running = True
                    data = r.json()
                    for m in data.get("models", []):
                        models.append(
                            {
                                "name": m.get("name", ""),
                                "size_gb": round(float(m.get("size", 0)) / (1024**3), 2),
                                "modified_at": m.get("modified_at", ""),
                            }
                        )
                else:
                    error = f"HTTP {r.status_code}"
        except Exception as exc:
            error = str(exc)

        hw = detect_hardware()
        selected = cfg["selected_model"]
        if not selected and models:
            selected = models[0]["name"]

        return {
            "cli_installed": bool(cli_path),
            "cli_path": cli_path or "",
            "running": running,
            "base_url": base_url,
            "selected_model": selected,
            "installed_models": models,
            "recommended_models": hw["recommendations"]["ollama_models"],
            "auto_fallback": cfg["auto_fallback"],
            "error": error,
        }

    def start_runtime_if_installed(self) -> bool:
        cli_path = _find_ollama_exe()
        if not cli_path:
            return False
        status = self.get_status()
        if status["running"]:
            return True
        subprocess.Popen(
            [cli_path, "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return True

    def pull_model(
        self,
        model_name: str,
        consent_confirmed: bool = False,
        progress_cb: Optional[Callable[[float, str], None]] = None,
    ) -> Dict[str, Any]:
        """Download an open-weight model ONLY after explicit user consent."""
        if not consent_confirmed:
            raise PermissionError("Explicit user consent is required before downloading local AI model weights.")
        cfg = self.get_settings()
        base_url = cfg["base_url"]
        with httpx.Client(timeout=None) as client:
            with client.stream("POST", f"{base_url}/api/pull", json={"name": model_name, "stream": True}) as resp:
                resp.raise_for_status()
                last_status = "starting"
                for line in resp.iter_lines():
                    if not line:
                        continue
                    try:
                        chunk = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    last_status = chunk.get("status", last_status)
                    total = float(chunk.get("total", 0) or 0)
                    comp = float(chunk.get("completed", 0) or 0)
                    pct = min(99.0, (comp / total * 100.0)) if total > 0 else 10.0
                    if progress_cb:
                        progress_cb(pct, f"Ollama pull ({model_name}): {last_status}")
        if not cfg["selected_model"]:
            self.update_settings(base_url, model_name, cfg["auto_fallback"])
        return {"model": model_name, "status": "pulled"}

    def generate_structured(
        self,
        prompt: str,
        schema_model: Type[T],
        system_instruction: Optional[str] = None,
    ) -> T:
        status = self.get_status()
        if not status["running"]:
            raise RuntimeError("Ollama local server is not running on localhost:11434.")
        model_name = status["selected_model"]
        if not model_name:
            raise RuntimeError("No local Ollama model is pulled yet. Pull Qwen or Gemma in System Settings.")

        schema_json = json.dumps(schema_model.model_json_schema(), indent=2)
        sys_msg = (
            (system_instruction or "You are a precise JSON video editing assistant.")
            + "\nReturn ONLY valid JSON matching this schema:\n"
            + schema_json
        )
        payload = {
            "model": model_name,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0.2},
            "messages": [
                {"role": "system", "content": sys_msg},
                {"role": "user", "content": prompt},
            ],
        }
        with httpx.Client(timeout=180.0) as client:
            resp = client.post(f"{status['base_url']}/api/chat", json=payload)
            resp.raise_for_status()
            data = resp.json()
            content = (data.get("message") or {}).get("content", "").strip()
            return schema_model.model_validate_json(content)
