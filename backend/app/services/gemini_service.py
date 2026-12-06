from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Type, TypeVar

from google import genai
from google.genai import types
from pydantic import BaseModel

from ..config import DEFAULT_STORAGE_ROOT
from ..db.database import Database, get_db, utc_now_iso
from .secrets import SecretStore, get_persistent_user_config_dir, get_secret_store, is_shared_multiuser_context

T = TypeVar("T", bound=BaseModel)


class GeminiQuotaExhaustedError(RuntimeError):
    """Raised when Gemini free-tier quota or rate limit (429/RESOURCE_EXHAUSTED) is hit."""


class GeminiConsentRequiredError(PermissionError):
    """Raised when cloud media upload is attempted without explicit user consent."""


class GeminiService:
    """Official google-genai wrapper with free-tier safeguards, dynamic discovery, and consent gates."""

    def __init__(self, db: Optional[Database] = None, secrets: Optional[SecretStore] = None) -> None:
        self.db = db or get_db()
        self.secrets = secrets or get_secret_store()
        self._is_global_db = self.db.db_path.parent.parent.resolve() == Path(DEFAULT_STORAGE_ROOT).resolve()

    def _prefs_file(self) -> Optional[Path]:
        if not self._is_global_db:
            return None
        return get_persistent_user_config_dir() / "gemini_prefs.json"

    def _load_cfg(self) -> Dict[str, Any]:
        if self._is_global_db and is_shared_multiuser_context():
            return {}
        cfg = self.db.get_setting("gemini", {}) or {}
        if cfg:
            return dict(cfg)
        pf = self._prefs_file()
        if pf and pf.exists():
            try:
                loaded = json.loads(pf.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and loaded:
                    self.db.set_setting("gemini", loaded)
                    return loaded
            except Exception:
                pass
        return {}

    def _save_cfg(self, cfg: Dict[str, Any]) -> None:
        if self._is_global_db and is_shared_multiuser_context():
            return
        self.db.set_setting("gemini", cfg)
        pf = self._prefs_file()
        if pf:
            try:
                pf.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
            except Exception:
                pass

    def get_settings(self) -> Dict[str, Any]:
        cfg = self._load_cfg()
        api_key, key_source = self.secrets.get_secret_with_source("gemini_api_key")
        shared_cloud = self._is_global_db and is_shared_multiuser_context()
        enabled = bool(cfg.get("enabled", False))
        # If key comes from active BYOK header/env var and DB hasn't been configured yet, allow active use
        if not cfg and api_key and key_source in ("request_byok", "session_byok", "env_var", "user_vault", "local_vault", "keyring"):
            enabled = True
        return {
            "has_api_key": bool(api_key),
            "api_key_masked": self.secrets.mask_secret(api_key),
            "key_source": key_source,
            "shared_multiuser_isolated": shared_cloud,
            "enabled": enabled,
            "selected_model": cfg.get("selected_model", ""),
            "local_fallback_enabled": bool(cfg.get("local_fallback_enabled", True)),
            "allow_cloud_media_upload": bool(cfg.get("allow_cloud_media_upload", False)),
            "quota_exhausted": bool(cfg.get("quota_exhausted", False)),
            "quota_exhausted_reason": cfg.get("quota_exhausted_reason", ""),
            "persistent_vault_dir": str(get_persistent_user_config_dir()) if self._is_global_db else None,
            "billing_policy": "Free-tier only; never enables paid billing automatically.",
            "rate_limit_docs_url": "https://aistudio.google.com/rate-limit",
        }

    def update_settings(
        self,
        api_key: Optional[str] = None,
        enabled: Optional[bool] = None,
        selected_model: Optional[str] = None,
        local_fallback_enabled: Optional[bool] = None,
        allow_cloud_media_upload: Optional[bool] = None,
        reset_quota_flag: bool = False,
    ) -> Dict[str, Any]:
        cfg = self._load_cfg()
        if self._is_global_db and is_shared_multiuser_context():
            # Never persist a visitor's key onto the shared cloud disk; browser BYOK header keeps it private per user
            return self.get_settings()
        if api_key is not None:
            cleaned = api_key.strip()
            if cleaned:
                self.secrets.set_secret("gemini_api_key", cleaned)
                cfg["quota_exhausted"] = False
                cfg["quota_exhausted_reason"] = ""
                if enabled is None and not cfg.get("enabled"):
                    cfg["enabled"] = True
            else:
                self.secrets.delete_secret("gemini_api_key")
        if enabled is not None:
            cfg["enabled"] = bool(enabled)
        if selected_model is not None:
            cfg["selected_model"] = selected_model.strip()
        if local_fallback_enabled is not None:
            cfg["local_fallback_enabled"] = bool(local_fallback_enabled)
        if allow_cloud_media_upload is not None:
            cfg["allow_cloud_media_upload"] = bool(allow_cloud_media_upload)
        if reset_quota_flag:
            cfg["quota_exhausted"] = False
            cfg["quota_exhausted_reason"] = ""
        self._save_cfg(cfg)
        return self.get_settings()

    def _client(self) -> genai.Client:
        api_key = self.secrets.get_secret("gemini_api_key")
        if not api_key:
            raise RuntimeError("Gemini API key is not configured.")
        return genai.Client(api_key=api_key)

    def list_available_models(self) -> List[Dict[str, Any]]:
        """Discover models dynamically from the official Gemini Developer API."""
        client = self._client()
        models: List[Dict[str, Any]] = []
        for m in client.models.list():
            name = getattr(m, "name", "") or ""
            short_name = name.replace("models/", "")
            actions = list(getattr(m, "supported_actions", None) or [])
            if actions and "generateContent" not in actions:
                continue
            if not short_name.startswith("gemini"):
                continue
            models.append(
                {
                    "id": short_name,
                    "full_name": name,
                    "display_name": getattr(m, "display_name", short_name) or short_name,
                    "description": getattr(m, "description", "") or "",
                    "input_token_limit": getattr(m, "input_token_limit", None),
                    "output_token_limit": getattr(m, "output_token_limit", None),
                    "supported_actions": actions,
                    "free_tier_note": "Verify exact free-tier RPM/TPM/RPD in Google AI Studio Rate Limits.",
                }
            )
        # Prefer newer active Flash/Lite 3.x models ahead of retired 2.5 models for free-tier reliability
        def _rank(m: Dict[str, Any]) -> tuple[int, int, str]:
            mid = m["id"]
            if "3.5-flash-lite" in mid:
                return (0, 0, mid)
            if "3.5-flash" in mid or "3.6-flash" in mid or "3.7-flash" in mid or "3.8-flash" in mid:
                return (0, 1, mid)
            if "flash" in mid and "2.5" not in mid and "image" not in mid:
                return (0, 2, mid)
            if "flash" in mid:
                return (1, 0, mid)
            return (2, 0, mid)

        models.sort(key=_rank)
        return models

    def test_connection(self) -> Dict[str, Any]:
        t0 = time.monotonic()
        try:
            models = self.list_available_models()
            cfg = dict(self.db.get_setting("gemini", {}) or {})
            chosen = cfg.get("selected_model") or ""
            available_ids = {m["id"] for m in models}
            if not chosen or chosen not in available_ids or chosen == "gemini-2.5-flash":
                chosen = models[0]["id"] if models else chosen
                if chosen:
                    cfg["selected_model"] = chosen
            cfg["quota_exhausted"] = False
            cfg["quota_exhausted_reason"] = ""
            self.db.set_setting("gemini", cfg)

            latency_ms = int((time.monotonic() - t0) * 1000)
            self.db.log_gemini_request(
                model=chosen or "models.list",
                task_type="connection_test",
                status="ok",
                latency_ms=latency_ms,
            )
            return {
                "connected": True,
                "model_count": len(models),
                "selected_model": chosen,
                "models": models,
                "latency_ms": latency_ms,
                "message": f"Connected to Google Gemini Developer API ({len(models)} models discovered).",
            }
        except Exception as exc:
            msg = str(exc)
            is_quota = "429" in msg or "RESOURCE_EXHAUSTED" in msg or "quota" in msg.lower()
            self.db.log_gemini_request(
                model="connection_test",
                task_type="connection_test",
                status="quota_exhausted" if is_quota else "error",
                latency_ms=int((time.monotonic() - t0) * 1000),
                error_code=msg[:200],
            )
            return {
                "connected": False,
                "quota_exhausted": is_quota,
                "models": [],
                "message": msg,
            }

    def is_ready(self) -> tuple[bool, str]:
        cfg = self.get_settings()
        if not cfg["enabled"]:
            return False, "Gemini integration is disabled in settings."
        if not cfg["has_api_key"]:
            return False, "No Gemini API key configured."
        if cfg["quota_exhausted"]:
            return False, cfg["quota_exhausted_reason"] or "Free-tier quota exhausted; halted to avoid billing."
        return True, "Ready"

    def _mark_quota_exhausted(self, reason: str) -> None:
        cfg = dict(self.db.get_setting("gemini", {}) or {})
        cfg["quota_exhausted"] = True
        cfg["quota_exhausted_reason"] = f"Stopped at {utc_now_iso()}: {reason[:240]}"
        self.db.set_setting("gemini", cfg)

    def generate_structured(
        self,
        prompt: str,
        schema_model: Type[T],
        task_type: str,
        media_paths: Optional[List[Path]] = None,
        system_instruction: Optional[str] = None,
    ) -> T:
        """Invoke Gemini with strict JSON schema validation and free-tier quota guardrails."""
        ready, reason = self.is_ready()
        if not ready:
            raise GeminiQuotaExhaustedError(reason)

        cfg = self.get_settings()
        model_id = cfg.get("selected_model")
        if not model_id or model_id == "gemini-2.5-flash":
            try:
                discovered = self.list_available_models()
                if discovered:
                    model_id = discovered[0]["id"]
                    self.update_settings(selected_model=model_id)
            except Exception:
                pass
        if not model_id:
            discovered = self.list_available_models()
            if not discovered:
                raise RuntimeError("No generateContent Gemini models available for this API key.")
            model_id = discovered[0]["id"]
            self.update_settings(selected_model=model_id)

        used_media = False
        contents: List[Any] = [prompt]

        if media_paths:
            if not cfg["allow_cloud_media_upload"]:
                raise GeminiConsentRequiredError(
                    "Cloud media upload is disabled in Gemini privacy settings. Enable consent or run locally."
                )
            for p in media_paths:
                if not p.exists():
                    continue
                suffix = p.suffix.lower()
                mime = {
                    ".jpg": "image/jpeg",
                    ".jpeg": "image/jpeg",
                    ".png": "image/png",
                    ".webp": "image/webp",
                    ".mp4": "video/mp4",
                    ".wav": "audio/wav",
                    ".mp3": "audio/mpeg",
                }.get(suffix, "application/octet-stream")
                data = p.read_bytes()
                # Inline bytes for compact contact sheets/frames/short clips (<15MB)
                if len(data) <= 15 * 1024 * 1024:
                    contents.append(types.Part.from_bytes(data=data, mime_type=mime))
                    used_media = True

        client = self._client()
        est_in_tokens = max(1, len(prompt) // 4)
        t0 = time.monotonic()

        def _clean_json_schema(node: Any) -> Any:
            if isinstance(node, dict):
                out: Dict[str, Any] = {}
                for k, v in node.items():
                    if k == "exclusiveMinimum":
                        out["minimum"] = v
                    elif k == "exclusiveMaximum":
                        out["maximum"] = v
                    elif k not in ("$schema", "additionalProperties"):
                        out[k] = _clean_json_schema(v)
                return out
            if isinstance(node, list):
                return [_clean_json_schema(item) for item in node]
            return node

        last_exc: Optional[Exception] = None
        cleaned_schema = _clean_json_schema(schema_model.model_json_schema())
        use_json_schema = hasattr(types.GenerateContentConfig, "model_fields") and (
            "response_json_schema" in types.GenerateContentConfig.model_fields
        )
        for attempt in range(3):
            try:
                cfg_kwargs: Dict[str, Any] = {
                    "response_mime_type": "application/json",
                    "system_instruction": system_instruction,
                    "temperature": 0.2,
                }
                if use_json_schema:
                    cfg_kwargs["response_json_schema"] = cleaned_schema
                else:
                    cfg_kwargs["response_schema"] = schema_model
                config = types.GenerateContentConfig(**cfg_kwargs)
                response = client.models.generate_content(
                    model=model_id,
                    contents=contents,
                    config=config,
                )
                raw_text = (getattr(response, "text", None) or "").strip()
                if not raw_text:
                    raise ValueError("Gemini returned empty response text")
                parsed = schema_model.model_validate_json(raw_text)
                est_out_tokens = max(1, len(raw_text) // 4)
                usage = getattr(response, "usage_metadata", None)
                if usage:
                    est_in_tokens = int(getattr(usage, "prompt_token_count", est_in_tokens) or est_in_tokens)
                    est_out_tokens = int(getattr(usage, "candidates_token_count", est_out_tokens) or est_out_tokens)

                self.db.log_gemini_request(
                    model=model_id,
                    task_type=task_type,
                    status="ok",
                    input_tokens_est=est_in_tokens,
                    output_tokens_est=est_out_tokens,
                    latency_ms=int((time.monotonic() - t0) * 1000),
                    used_media_upload=used_media,
                )
                return parsed
            except Exception as exc:
                last_exc = exc
                msg = str(exc)
                if "429" in msg or "RESOURCE_EXHAUSTED" in msg or "quota" in msg.lower():
                    self._mark_quota_exhausted(msg)
                    self.db.log_gemini_request(
                        model=model_id,
                        task_type=task_type,
                        status="quota_exhausted",
                        input_tokens_est=est_in_tokens,
                        latency_ms=int((time.monotonic() - t0) * 1000),
                        used_media_upload=used_media,
                        error_code=msg[:200],
                    )
                    raise GeminiQuotaExhaustedError(
                        f"Gemini free-tier quota/rate limit reached ({msg[:160]}). Stopped Gemini calls and switched to local fallback."
                    ) from exc

                if "404" in msg or "NOT_FOUND" in msg or "no longer available" in msg.lower():
                    try:
                        discovered = self.list_available_models()
                        cand = next((m["id"] for m in discovered if m["id"] != model_id and "image" not in m["id"]), None)
                        if cand:
                            model_id = cand
                            self.update_settings(selected_model=model_id)
                            continue
                    except Exception:
                        pass

                if any(code in msg for code in ("500", "503", "UNAVAILABLE", "DEADLINE_EXCEEDED")) and attempt < 2:
                    time.sleep(1.5 * (attempt + 1))
                    continue

                self.db.log_gemini_request(
                    model=model_id,
                    task_type=task_type,
                    status="error",
                    input_tokens_est=est_in_tokens,
                    latency_ms=int((time.monotonic() - t0) * 1000),
                    used_media_upload=used_media,
                    error_code=msg[:200],
                )
                raise

        assert last_exc is not None
        raise last_exc

    def get_usage_summary(self) -> Dict[str, Any]:
        logs = self.db.list_gemini_requests(limit=200)
        total = len(logs)
        ok_count = sum(1 for x in logs if x["status"] == "ok")
        quota_hits = sum(1 for x in logs if x["status"] == "quota_exhausted")
        est_in = sum(x["input_tokens_est"] for x in logs)
        est_out = sum(x["output_tokens_est"] for x in logs)
        return {
            "total_requests": total,
            "successful_requests": ok_count,
            "quota_exhausted_hits": quota_hits,
            "estimated_input_tokens": est_in,
            "estimated_output_tokens": est_out,
            "history": logs[:50],
        }
