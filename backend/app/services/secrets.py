from __future__ import annotations

import base64
import contextvars
import ctypes
import ctypes.wintypes
import json
import os
import re
import threading
from pathlib import Path
from typing import Dict, Optional

from ..config import DEFAULT_STORAGE_ROOT, ensure_storage_layout, is_cloud_runtime

SERVICE_NAME = "CreatorStudioAI"

# Per-request BYOK & multi-user isolation contextvars
_REQUEST_GEMINI_API_KEY: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "request_gemini_api_key", default=None
)
_REQUEST_SESSION_ID: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "request_client_session_id", default=None
)
_REQUEST_SHARED_MULTIUSER: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "request_shared_multiuser", default=False
)

_SESSION_LOCK = threading.Lock()
_SESSION_SCOPED_SECRETS: Dict[str, Dict[str, str]] = {}
_VALID_SID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


def is_shared_multiuser_context() -> bool:
    return bool(is_cloud_runtime() or _REQUEST_SHARED_MULTIUSER.get())


def get_request_session_id() -> Optional[str]:
    sid = _REQUEST_SESSION_ID.get()
    if sid and _VALID_SID_RE.match(sid):
        return sid
    return None


def bind_request_client_context(
    api_key: Optional[str] = None,
    session_id: Optional[str] = None,
    shared_multiuser: Optional[bool] = None,
) -> tuple[contextvars.Token, contextvars.Token, contextvars.Token]:
    cleaned_key = api_key.strip() if api_key else None
    cleaned_sid = session_id.strip() if (session_id and _VALID_SID_RE.match(session_id.strip())) else None
    t1 = _REQUEST_GEMINI_API_KEY.set(cleaned_key or None)
    t2 = _REQUEST_SESSION_ID.set(cleaned_sid)
    t3 = _REQUEST_SHARED_MULTIUSER.set(bool(shared_multiuser) if shared_multiuser is not None else is_cloud_runtime())
    return (t1, t2, t3)


def reset_request_client_context(tokens: tuple[contextvars.Token, contextvars.Token, contextvars.Token]) -> None:
    _REQUEST_GEMINI_API_KEY.reset(tokens[0])
    _REQUEST_SESSION_ID.reset(tokens[1])
    _REQUEST_SHARED_MULTIUSER.reset(tokens[2])


def set_request_gemini_key(api_key: Optional[str]) -> contextvars.Token:
    cleaned = api_key.strip() if api_key else None
    return _REQUEST_GEMINI_API_KEY.set(cleaned or None)


def reset_request_gemini_key(token: contextvars.Token) -> None:
    _REQUEST_GEMINI_API_KEY.reset(token)


def get_persistent_user_config_dir() -> Path:
    """Return an OS user-level directory that survives app updates and PyInstaller rebuilds."""
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    target = (base / SERVICE_NAME).resolve()
    target.mkdir(parents=True, exist_ok=True)
    return target


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_byte)),
    ]


def _dpapi_protect(plaintext: bytes) -> bytes:
    """Encrypt bytes with current Windows user credentials via CryptProtectData."""
    blob_in = _DataBlob(len(plaintext), ctypes.cast(ctypes.create_string_buffer(plaintext), ctypes.POINTER(ctypes.c_byte)))
    blob_out = _DataBlob()
    if not ctypes.windll.crypt32.CryptProtectData(
        ctypes.byref(blob_in), "CreatorStudioAI", None, None, None, 0, ctypes.byref(blob_out)
    ):
        raise OSError("Windows DPAPI CryptProtectData failed")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)


def _dpapi_unprotect(ciphertext: bytes) -> bytes:
    blob_in = _DataBlob(len(ciphertext), ctypes.cast(ctypes.create_string_buffer(ciphertext), ctypes.POINTER(ctypes.c_byte)))
    blob_out = _DataBlob()
    if not ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)
    ):
        raise OSError("Windows DPAPI CryptUnprotectData failed")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)


class SecretStore:
    """Secure credential store using OS User Vault (AppData DPAPI), Keyring, Env Var, and Request BYOK."""

    def __init__(self, storage_root: Path = DEFAULT_STORAGE_ROOT) -> None:
        paths = ensure_storage_layout(storage_root)
        self._storage_root = Path(storage_root).resolve()
        self._use_global_user_vault = self._storage_root == Path(DEFAULT_STORAGE_ROOT).resolve()
        self._vault_path = paths["Database"] / ".secrets.dpapi.json"
        self._user_vault_path: Optional[Path] = (
            get_persistent_user_config_dir() / ".secrets.dpapi.json" if self._use_global_user_vault else None
        )

    @staticmethod
    def _read_vault_file(path: Optional[Path]) -> dict[str, str]:
        if not path or not path.exists():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    @staticmethod
    def _write_vault_file(path: Optional[Path], data: dict[str, str]) -> None:
        if not path:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def _encode_value(self, value: str) -> str:
        if os.name == "nt":
            protected = _dpapi_protect(value.encode("utf-8"))
            return "dpapi:" + base64.b64encode(protected).decode("ascii")
        return "b64:" + base64.b64encode(value.encode("utf-8")).decode("ascii")

    def _decode_entry(self, entry: Optional[str]) -> Optional[str]:
        if not entry:
            return None
        try:
            if entry.startswith("dpapi:") and os.name == "nt":
                raw = base64.b64decode(entry[len("dpapi:") :])
                return _dpapi_unprotect(raw).decode("utf-8")
            if entry.startswith("b64:"):
                return base64.b64decode(entry[len("b64:") :]).decode("utf-8")
        except Exception:
            return None
        return None

    def set_secret(self, key: str, value: str) -> None:
        if not value:
            self.delete_secret(key)
            return
        if self._use_global_user_vault and is_shared_multiuser_context():
            sid = get_request_session_id()
            if sid:
                with _SESSION_LOCK:
                    _SESSION_SCOPED_SECRETS.setdefault(sid, {})[key] = value
            return
        encoded = self._encode_value(value)
        vault = self._read_vault_file(self._vault_path)
        vault[key] = encoded
        self._write_vault_file(self._vault_path, vault)

        if self._use_global_user_vault:
            if self._user_vault_path:
                uv = self._read_vault_file(self._user_vault_path)
                uv[key] = encoded
                self._write_vault_file(self._user_vault_path, uv)

            try:
                import keyring

                keyring.set_password(SERVICE_NAME, key, value)
            except Exception:
                pass

    def get_secret_with_source(self, key: str) -> tuple[Optional[str], str]:
        if self._use_global_user_vault and key == "gemini_api_key":
            req_key = _REQUEST_GEMINI_API_KEY.get()
            if req_key:
                return req_key, "request_byok"
            if is_shared_multiuser_context():
                sid = get_request_session_id()
                if sid:
                    with _SESSION_LOCK:
                        s_val = (_SESSION_SCOPED_SECRETS.get(sid) or {}).get(key)
                    if s_val:
                        return s_val, "session_byok"
                return None, "none"
            env_key = os.environ.get("GEMINI_API_KEY", "").strip()
            if env_key:
                return env_key, "env_var"

        if self._use_global_user_vault and is_shared_multiuser_context():
            sid = get_request_session_id()
            if sid:
                with _SESSION_LOCK:
                    s_val = (_SESSION_SCOPED_SECRETS.get(sid) or {}).get(key)
                if s_val:
                    return s_val, "session_vault"
            return None, "none"

        # Prefer persistent AppData user vault when running in default app mode so rebuilds never wipe keys
        if self._user_vault_path:
            uv = self._read_vault_file(self._user_vault_path)
            val = self._decode_entry(uv.get(key))
            if val:
                return val, "user_vault"

        vault = self._read_vault_file(self._vault_path)
        val = self._decode_entry(vault.get(key))
        if val:
            if self._user_vault_path:
                uv = self._read_vault_file(self._user_vault_path)
                uv[key] = self._encode_value(val)
                self._write_vault_file(self._user_vault_path, uv)
            return val, "local_vault"

        if self._use_global_user_vault:
            try:
                import keyring

                val = keyring.get_password(SERVICE_NAME, key)
                if val:
                    if self._user_vault_path:
                        uv = self._read_vault_file(self._user_vault_path)
                        uv[key] = self._encode_value(val)
                        self._write_vault_file(self._user_vault_path, uv)
                    return val, "keyring"
            except Exception:
                pass

        return None, "none"

    def get_secret(self, key: str) -> Optional[str]:
        val, _ = self.get_secret_with_source(key)
        return val

    def delete_secret(self, key: str) -> None:
        if self._use_global_user_vault and is_shared_multiuser_context():
            sid = get_request_session_id()
            if sid:
                with _SESSION_LOCK:
                    if sid in _SESSION_SCOPED_SECRETS:
                        _SESSION_SCOPED_SECRETS[sid].pop(key, None)
            return
        if self._use_global_user_vault:
            try:
                import keyring

                keyring.delete_password(SERVICE_NAME, key)
            except Exception:
                pass
        for vp in (self._vault_path, self._user_vault_path):
            if not vp:
                continue
            v = self._read_vault_file(vp)
            if key in v:
                v.pop(key, None)
                self._write_vault_file(vp, v)

    @staticmethod
    def mask_secret(value: Optional[str]) -> str:
        if not value:
            return ""
        if len(value) <= 8:
            return "*" * len(value)
        return f"{value[:4]}...{value[-4:]}"


_store: Optional[SecretStore] = None


def get_secret_store() -> SecretStore:
    global _store
    if _store is None:
        _store = SecretStore()
    return _store
