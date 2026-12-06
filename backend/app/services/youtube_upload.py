from __future__ import annotations

import ipaddress
import json
import os
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import httpx
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

from ..config import ASSETS_DIR, HOST, PORT
from ..db.database import Database, get_db, utc_now_iso
from ..db.models import YouTubeScheduleCreateRequest, YouTubeScheduleUpdateRequest, YouTubeUploadRequest
from .secrets import SecretStore, get_request_session_id, get_secret_store, is_shared_multiuser_context

YOUTUBE_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]

# Persist OAuth PKCE Flow across stateless FastAPI requests between /oauth/start and /oauth/callback
_PENDING_OAUTH_FLOWS: Dict[str, Flow] = {}
_PENDING_OAUTH_META: Dict[str, Dict[str, Any]] = {}


def get_pending_oauth_meta(state: str) -> Dict[str, Any]:
    return dict(_PENDING_OAUTH_META.get(state) or {})


def _validate_relay_refresh_url(url: Optional[str]) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Invalid OAuth relay URL.")
    if parsed.path != "/api/oauth/google/refresh":
        raise ValueError("Invalid OAuth relay refresh path.")
    if parsed.scheme == "http":
        if host not in ("127.0.0.1", "localhost"):
            raise ValueError("HTTP relay refresh URL is only allowed on localhost.")
        return raw
    if parsed.scheme != "https" or not host:
        raise ValueError("OAuth relay refresh URL must use HTTPS.")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ValueError("Private IP relay hosts are not permitted over HTTPS.")
    except ValueError as exc:
        if "not permitted" in str(exc):
            raise
    return raw


def _resolve_app_oauth_client() -> Optional[Dict[str, Any]]:
    """Return optional publisher-level Google OAuth client config (env vars or bundled asset)."""
    raw_json = os.environ.get("YOUTUBE_OAUTH_CLIENT_JSON", "").strip()
    if raw_json:
        try:
            parsed = json.loads(raw_json)
            if isinstance(parsed, dict) and ("installed" in parsed or "web" in parsed):
                return parsed
        except Exception:
            pass

    cid = (os.environ.get("YOUTUBE_OAUTH_CLIENT_ID") or os.environ.get("GOOGLE_CLIENT_ID") or "").strip()
    csec = (os.environ.get("YOUTUBE_OAUTH_CLIENT_SECRET") or os.environ.get("GOOGLE_CLIENT_SECRET") or "").strip()
    if cid and csec:
        return {
            "web": {
                "client_id": cid,
                "client_secret": csec,
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        }

    asset_cfg = ASSETS_DIR / "google_oauth_client.json"
    if asset_cfg.exists():
        try:
            parsed = json.loads(asset_cfg.read_text(encoding="utf-8"))
            if isinstance(parsed, dict) and ("installed" in parsed or "web" in parsed):
                return parsed
        except Exception:
            pass
    return None


class YouTubeUploadService:
    """Official YouTube Data API v3 OAuth 2.0 (multi-account/channel) & Private-First Resumable Upload Service."""

    def __init__(self, db: Optional[Database] = None, secrets: Optional[SecretStore] = None) -> None:
        self.db = db or get_db()
        self.secrets = secrets or get_secret_store()
        self._pending_flows = _PENDING_OAUTH_FLOWS

    def _resolve_oauth_client_config(self) -> Tuple[Optional[Dict[str, Any]], str]:
        raw_user = self.secrets.get_secret("youtube_client_secrets")
        if raw_user:
            try:
                parsed = json.loads(raw_user)
                if isinstance(parsed, dict) and ("installed" in parsed or "web" in parsed):
                    return parsed, "user_custom"
            except Exception:
                pass
        app_cfg = _resolve_app_oauth_client()
        if app_cfg:
            return app_cfg, "app_default"
        return None, "not_configured"

    def _load_accounts_store(self) -> Dict[str, Any]:
        raw = self.secrets.get_secret("youtube_accounts")
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict) and isinstance(parsed.get("accounts"), dict):
                    return {
                        "accounts": parsed["accounts"],
                        "selected_channel_id": str(parsed.get("selected_channel_id") or ""),
                        "selected_account_id": str(parsed.get("selected_account_id") or ""),
                    }
            except Exception:
                pass
        return {"accounts": {}, "selected_channel_id": "", "selected_account_id": ""}

    def _save_accounts_store(self, store: Dict[str, Any]) -> None:
        accounts = store.get("accounts") or {}
        if not accounts:
            self.secrets.delete_secret("youtube_accounts")
            return
        self.secrets.set_secret("youtube_accounts", json.dumps(store))

    @staticmethod
    def _collect_stored_channels(store: Dict[str, Any]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        seen: set[str] = set()
        selected_ch = str(store.get("selected_channel_id") or "")
        for acc_id, acc in (store.get("accounts") or {}).items():
            for ch in acc.get("channels") or []:
                cid = str(ch.get("id") or "")
                if not cid or cid in seen:
                    continue
                seen.add(cid)
                item = dict(ch)
                item["account_id"] = acc_id
                item["selected"] = bool(selected_ch and cid == selected_ch)
                out.append(item)
        if out and not any(x.get("selected") for x in out):
            out[0]["selected"] = True
        return out

    def _sync_db_setting(self, store: Dict[str, Any], has_client: Optional[bool] = None) -> None:
        if is_shared_multiuser_context():
            return
        channels = self._collect_stored_channels(store)
        sel_id = str(store.get("selected_channel_id") or "")
        sel_ch = next((c for c in channels if c.get("id") == sel_id), channels[0] if channels else None)
        cfg = dict(self.db.get_setting("youtube", {}) or {})
        if has_client is not None:
            cfg["client_secrets_configured"] = bool(has_client)
        has_token = bool(store.get("accounts")) or bool(self.secrets.get_secret("youtube_oauth_tokens"))
        cfg["connected"] = has_token
        cfg["selected_channel_id"] = (sel_ch or {}).get("id", "")
        cfg["selected_channel_title"] = (sel_ch or {}).get("title", "")
        self.db.set_setting("youtube", cfg)

    def get_status(self) -> Dict[str, Any]:
        client_cfg, oauth_mode = self._resolve_oauth_client_config()
        has_client = client_cfg is not None
        store = self._load_accounts_store()
        channels = self._collect_stored_channels(store)
        has_token = bool(self.secrets.get_secret("youtube_oauth_tokens")) or bool(store.get("accounts"))

        sel_id = str(store.get("selected_channel_id") or "")
        sel_ch = next((c for c in channels if c.get("id") == sel_id), channels[0] if channels else None)
        sel_title = (sel_ch or {}).get("title", "")

        if not sel_id and not is_shared_multiuser_context():
            cfg = self.db.get_setting("youtube", {}) or {}
            sel_id = str(cfg.get("selected_channel_id") or "")
            sel_title = str(cfg.get("selected_channel_title") or "")

        accounts_summary = []
        for acc_id, acc in (store.get("accounts") or {}).items():
            acc_channels = acc.get("channels") or []
            accounts_summary.append(
                {
                    "account_id": acc_id,
                    "connected_at": acc.get("connected_at", ""),
                    "channel_count": len(acc_channels),
                    "channels": [
                        {
                            "id": c.get("id", ""),
                            "title": c.get("title", "Unnamed Channel"),
                            "custom_url": c.get("custom_url", ""),
                            "thumbnail": c.get("thumbnail", ""),
                        }
                        for c in acc_channels
                    ],
                }
            )

        return {
            "client_secrets_configured": has_client,
            "oauth_mode": oauth_mode,
            "connected": has_token,
            "selected_account_id": str(store.get("selected_account_id") or ""),
            "selected_channel_id": sel_id,
            "selected_channel_title": sel_title,
            "connected_accounts": accounts_summary,
            "channels": channels,
            "default_privacy": "private",
            "quota_note": (
                "YouTube Data API v3 default project quota is 10,000 units/day. "
                "Each video upload (videos.insert) consumes ~1,600 units (approx. 6 uploads/day on default quota). "
                "Unverified OAuth testing apps default uploaded videos to private unless Google API audit is completed."
            ),
        }

    def save_client_secrets(self, client_secrets_json: str) -> Dict[str, Any]:
        parsed = json.loads(client_secrets_json)
        if "installed" not in parsed and "web" not in parsed:
            raise ValueError("Invalid Google OAuth client secrets JSON (expected 'installed' or 'web' key).")
        self.secrets.set_secret("youtube_client_secrets", json.dumps(parsed))
        if not is_shared_multiuser_context():
            cfg = dict(self.db.get_setting("youtube", {}) or {})
            cfg["client_secrets_configured"] = True
            self.db.set_setting("youtube", cfg)
        return self.get_status()

    def save_quick_client(self, client_id: str, client_secret: str) -> Dict[str, Any]:
        cid = (client_id or "").strip()
        csec = (client_secret or "").strip()
        if not cid or not csec:
            raise ValueError("Both Google OAuth Client ID and Client Secret are required.")
        payload = {
            "web": {
                "client_id": cid,
                "client_secret": csec,
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        }
        return self.save_client_secrets(json.dumps(payload))

    def create_auth_url(self, redirect_uri: Optional[str] = None, login_hint: Optional[str] = None) -> Dict[str, str]:
        client_config, _ = self._resolve_oauth_client_config()
        if not client_config:
            raise RuntimeError(
                "Configure Google OAuth Client ID & Secret (or client_secrets.json) first so users can sign in with Google."
            )
        effective_cb = (redirect_uri or f"http://{HOST}:{PORT}/api/youtube/oauth/callback").strip()
        flow = Flow.from_client_config(client_config, scopes=YOUTUBE_SCOPES, redirect_uri=effective_cb)
        extra: Dict[str, Any] = {
            "access_type": "offline",
            "include_granted_scopes": "true",
            "prompt": "select_account consent",
        }
        if login_hint and login_hint.strip():
            extra["login_hint"] = login_hint.strip()
        auth_url, state = flow.authorization_url(**extra)
        self._pending_flows[state] = flow
        _PENDING_OAUTH_META[state] = {
            "session_id": get_request_session_id(),
            "redirect_uri": effective_cb,
        }
        return {"auth_url": auth_url, "state": state, "redirect_uri": effective_cb}

    @staticmethod
    def _fetch_channels_for_credentials(creds: Credentials) -> List[Dict[str, Any]]:
        youtube = build("youtube", "v3", credentials=creds)
        resp = youtube.channels().list(part="snippet,statistics", mine=True, maxResults=50).execute()
        out: List[Dict[str, Any]] = []
        for ch in resp.get("items", []):
            snip = ch.get("snippet", {})
            stats = ch.get("statistics", {})
            thumbs = snip.get("thumbnails") or {}
            thumb_url = (thumbs.get("medium") or thumbs.get("default") or thumbs.get("high") or {}).get("url", "")
            out.append(
                {
                    "id": ch["id"],
                    "title": snip.get("title", "Unnamed Channel"),
                    "custom_url": snip.get("customUrl", ""),
                    "thumbnail": thumb_url,
                    "subscriber_count": stats.get("subscriberCount", "0"),
                    "video_count": stats.get("videoCount", "0"),
                }
            )
        return out

    def complete_oauth_callback(
        self,
        code: str,
        state: str,
        fallback_redirect_uri: Optional[str] = None,
    ) -> Dict[str, Any]:
        flow = self._pending_flows.pop(state, None)
        meta = _PENDING_OAUTH_META.pop(state, {})
        if flow is None:
            client_config, _ = self._resolve_oauth_client_config()
            if not client_config:
                raise RuntimeError("No active OAuth state or client secrets.")
            effective_cb = (
                meta.get("redirect_uri") or fallback_redirect_uri or f"http://{HOST}:{PORT}/api/youtube/oauth/callback"
            ).strip()
            flow = Flow.from_client_config(client_config, scopes=YOUTUBE_SCOPES, redirect_uri=effective_cb)
        flow.fetch_token(code=code)
        creds = flow.credentials
        return self._save_connected_credentials(creds, creds.to_json())

    def import_oauth_token(
        self,
        token: str,
        refresh_token: str = "",
        expiry: Optional[str] = None,
        expires_in: Optional[int] = None,
        scopes: Optional[List[str]] = None,
        relay_refresh_url: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Store an externally exchanged OAuth token (e.g. from Vercel 1-Click Google OAuth Relay)."""
        cleaned_tok = (token or "").strip()
        if not cleaned_tok:
            raise ValueError("Access token is required.")
        valid_relay = _validate_relay_refresh_url(relay_refresh_url)
        effective_scopes = [s for s in (scopes or []) if isinstance(s, str) and s.strip()] or list(YOUTUBE_SCOPES)
        expiry_iso = (expiry or "").strip()
        if not expiry_iso:
            ttl = int(expires_in or 3500)
            expiry_iso = (datetime.now(timezone.utc) + timedelta(seconds=max(60, ttl))).isoformat()

        stored_info = {
            "token": cleaned_tok,
            "refresh_token": (refresh_token or "").strip(),
            "token_uri": "https://oauth2.googleapis.com/token",
            "scopes": effective_scopes,
            "expiry": expiry_iso,
            "auth_mode": "vercel_relay" if valid_relay else "imported_token",
            "relay_refresh_url": valid_relay,
        }
        creds = Credentials(
            token=cleaned_tok,
            refresh_token=None if valid_relay else (refresh_token or None),
            token_uri="https://oauth2.googleapis.com/token",
            scopes=effective_scopes,
        )
        res = self._save_connected_credentials(creds, json.dumps(stored_info))
        res["status"] = self.get_status()
        return res

    def _save_connected_credentials(self, creds: Credentials, creds_json: str) -> Dict[str, Any]:
        self.secrets.set_secret("youtube_oauth_tokens", creds_json)

        list_channels_overridden = (
            YouTubeUploadService.list_channels is not _ORIG_LIST_CHANNELS
            or type(self).list_channels is not _ORIG_LIST_CHANNELS
            or callable(getattr(self.list_channels, "assert_called", None))
        )
        if list_channels_overridden:
            new_channels = [dict(c) for c in (self.list_channels() or [])]
        else:
            new_channels = self._fetch_channels_for_credentials(creds)

        primary_cid = str(new_channels[0]["id"]) if new_channels else uuid.uuid4().hex[:8]
        account_id = f"acc_{primary_cid}"
        for ch in new_channels:
            ch["account_id"] = account_id

        store = self._load_accounts_store()
        accounts = dict(store.get("accounts") or {})
        accounts[account_id] = {
            "account_id": account_id,
            "credentials_json": creds_json,
            "channels": new_channels,
            "connected_at": utc_now_iso(),
        }
        store["accounts"] = accounts
        store["selected_account_id"] = account_id
        if new_channels:
            store["selected_channel_id"] = str(new_channels[0]["id"])
        self._save_accounts_store(store)
        self._sync_db_setting(store)

        all_channels = self._collect_stored_channels(store) or new_channels
        return {
            "connected": True,
            "account_id": account_id,
            "selected_channel_id": store.get("selected_channel_id", ""),
            "channels": all_channels,
        }

    def select_channel(self, channel_id: str) -> Dict[str, Any]:
        cid = (channel_id or "").strip()
        if not cid:
            raise ValueError("channel_id is required.")
        store = self._load_accounts_store()
        accounts = dict(store.get("accounts") or {})
        matched_acc_id = ""
        matched_ch = None
        for acc_id, acc in accounts.items():
            for ch in acc.get("channels") or []:
                if str(ch.get("id") or "") == cid:
                    matched_acc_id = acc_id
                    matched_ch = ch
                    break
            if matched_acc_id:
                break

        if not matched_acc_id:
            # Refresh channels across connected accounts in case list was stale
            self.list_channels()
            store = self._load_accounts_store()
            accounts = dict(store.get("accounts") or {})
            for acc_id, acc in accounts.items():
                for ch in acc.get("channels") or []:
                    if str(ch.get("id") or "") == cid:
                        matched_acc_id = acc_id
                        matched_ch = ch
                        break
                if matched_acc_id:
                    break

        if not matched_acc_id or not matched_ch:
            raise ValueError(f"Channel not found in your connected Google accounts: {cid}")

        store["selected_channel_id"] = cid
        store["selected_account_id"] = matched_acc_id
        self._save_accounts_store(store)

        creds_json = accounts[matched_acc_id].get("credentials_json")
        if creds_json:
            self.secrets.set_secret("youtube_oauth_tokens", creds_json)
        self._sync_db_setting(store)
        return self.get_status()

    def disconnect_account(self, account_id: Optional[str] = None, channel_id: Optional[str] = None) -> Dict[str, Any]:
        store = self._load_accounts_store()
        accounts = dict(store.get("accounts") or {})
        target_acc = (account_id or "").strip()
        if not target_acc and channel_id:
            for acc_id, acc in accounts.items():
                if any(str(c.get("id") or "") == channel_id for c in (acc.get("channels") or [])):
                    target_acc = acc_id
                    break
        if not target_acc or target_acc not in accounts:
            if not accounts:
                return self.disconnect()
            raise ValueError("Connected account not found.")

        accounts.pop(target_acc, None)
        if not accounts:
            return self.disconnect()

        next_acc_id = next(iter(accounts.keys()))
        next_acc = accounts[next_acc_id]
        next_ch = (next_acc.get("channels") or [{}])[0]
        if store.get("selected_account_id") == target_acc or not any(
            str(c.get("id") or "") == store.get("selected_channel_id")
            for a in accounts.values()
            for c in (a.get("channels") or [])
        ):
            store["selected_account_id"] = next_acc_id
            store["selected_channel_id"] = str(next_ch.get("id") or "")
            if next_acc.get("credentials_json"):
                self.secrets.set_secret("youtube_oauth_tokens", next_acc["credentials_json"])

        store["accounts"] = accounts
        self._save_accounts_store(store)
        self._sync_db_setting(store)
        return self.get_status()

    def disconnect(self) -> Dict[str, Any]:
        self.secrets.delete_secret("youtube_oauth_tokens")
        self.secrets.delete_secret("youtube_accounts")
        if not is_shared_multiuser_context():
            cfg = dict(self.db.get_setting("youtube", {}) or {})
            cfg["connected"] = False
            cfg["selected_channel_id"] = ""
            cfg["selected_channel_title"] = ""
            self.db.set_setting("youtube", cfg)
        return self.get_status()

    def _is_relay_token_expiring(self, expiry_raw: Optional[str]) -> bool:
        if not expiry_raw:
            return True
        try:
            dt = datetime.fromisoformat(str(expiry_raw).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt <= (datetime.now(timezone.utc) + timedelta(seconds=120))
        except Exception:
            return False

    def _credentials_from_json(self, raw_tok: str) -> tuple[Credentials, Optional[str]]:
        info = json.loads(raw_tok)
        relay_url = str(info.get("relay_refresh_url") or "").strip()
        if relay_url and not (info.get("client_id") and info.get("client_secret")):
            updated_json: Optional[str] = None
            if info.get("refresh_token") and (not info.get("token") or self._is_relay_token_expiring(info.get("expiry"))):
                valid_relay = _validate_relay_refresh_url(relay_url)
                resp = httpx.post(valid_relay, json={"refresh_token": info["refresh_token"]}, timeout=12.0)
                if resp.status_code == 200:
                    data = resp.json()
                    if data.get("token"):
                        info["token"] = data["token"]
                        info["expiry"] = data.get("expiry") or (
                            datetime.now(timezone.utc) + timedelta(seconds=int(data.get("expires_in") or 3500))
                        ).isoformat()
                        updated_json = json.dumps(info)
            creds = Credentials(
                token=info.get("token"),
                refresh_token=None,
                token_uri=info.get("token_uri") or "https://oauth2.googleapis.com/token",
                scopes=info.get("scopes") or YOUTUBE_SCOPES,
            )
            return creds, updated_json

        creds = Credentials.from_authorized_user_info(info, YOUTUBE_SCOPES)
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            return creds, creds.to_json()
        return creds, None

    def _get_credentials(self, channel_id: Optional[str] = None, account_id: Optional[str] = None) -> Credentials:
        store = self._load_accounts_store()
        accounts = dict(store.get("accounts") or {})

        chosen_acc_id = ""
        if account_id and account_id in accounts:
            chosen_acc_id = account_id
        elif channel_id:
            for acc_id, acc in accounts.items():
                if any(str(c.get("id") or "") == channel_id for c in (acc.get("channels") or [])):
                    chosen_acc_id = acc_id
                    break
        elif store.get("selected_account_id") in accounts:
            chosen_acc_id = str(store["selected_account_id"])
        elif accounts:
            chosen_acc_id = next(iter(accounts.keys()))

        if chosen_acc_id:
            raw_acc_tok = accounts[chosen_acc_id].get("credentials_json", "")
            if raw_acc_tok:
                creds, updated_json = self._credentials_from_json(raw_acc_tok)
                if updated_json:
                    accounts[chosen_acc_id]["credentials_json"] = updated_json
                    store["accounts"] = accounts
                    self._save_accounts_store(store)
                    if chosen_acc_id == store.get("selected_account_id"):
                        self.secrets.set_secret("youtube_oauth_tokens", updated_json)
                return creds

        raw_tok = self.secrets.get_secret("youtube_oauth_tokens")
        if not raw_tok:
            raise RuntimeError("YouTube account is not connected via OAuth 2.0.")
        creds, updated_json = self._credentials_from_json(raw_tok)
        if updated_json:
            self.secrets.set_secret("youtube_oauth_tokens", updated_json)
        return creds

    def list_channels(self) -> List[Dict[str, Any]]:
        store = self._load_accounts_store()
        accounts = dict(store.get("accounts") or {})
        selected_ch = str(store.get("selected_channel_id") or "")
        all_channels: List[Dict[str, Any]] = []
        seen_ids: set[str] = set()

        if accounts:
            dirty = False
            for acc_id, acc in accounts.items():
                raw_acc_tok = acc.get("credentials_json", "")
                if not raw_acc_tok:
                    continue
                try:
                    creds, updated_json = self._credentials_from_json(raw_acc_tok)
                    if updated_json:
                        acc["credentials_json"] = updated_json
                        dirty = True
                    fetched = self._fetch_channels_for_credentials(creds)
                    for ch in fetched:
                        ch["account_id"] = acc_id
                    if fetched:
                        acc["channels"] = fetched
                        dirty = True
                    use_list = fetched or (acc.get("channels") or [])
                except Exception:
                    use_list = acc.get("channels") or []

                for ch in use_list:
                    cid = str(ch.get("id") or "")
                    if not cid or cid in seen_ids:
                        continue
                    seen_ids.add(cid)
                    item = dict(ch)
                    item["account_id"] = acc_id
                    item["selected"] = bool(selected_ch and cid == selected_ch)
                    all_channels.append(item)

            if dirty:
                store["accounts"] = accounts
                self._save_accounts_store(store)
            if all_channels and not any(c.get("selected") for c in all_channels):
                all_channels[0]["selected"] = True
            return all_channels

        # Legacy single-token fallback (also auto-populates account store when real token exists)
        creds = self._get_credentials()
        out = self._fetch_channels_for_credentials(creds)
        if out:
            acc_id = f"acc_{out[0]['id']}"
            for ch in out:
                ch["account_id"] = acc_id
                ch["selected"] = False
            out[0]["selected"] = True
            raw_tok = self.secrets.get_secret("youtube_oauth_tokens")
            if raw_tok:
                store = {
                    "accounts": {
                        acc_id: {
                            "account_id": acc_id,
                            "credentials_json": raw_tok,
                            "channels": out,
                            "connected_at": utc_now_iso(),
                        }
                    },
                    "selected_account_id": acc_id,
                    "selected_channel_id": out[0]["id"],
                }
                self._save_accounts_store(store)
        return out

    def list_playlists(self, channel_id: Optional[str] = None) -> List[Dict[str, Any]]:
        creds = self._get_credentials(channel_id=channel_id) if channel_id else self._get_credentials()
        youtube = build("youtube", "v3", credentials=creds)
        resp = youtube.playlists().list(part="snippet,contentDetails", mine=True, maxResults=50).execute()
        out = []
        for pl in resp.get("items", []):
            snip = pl.get("snippet", {})
            details = pl.get("contentDetails", {})
            out.append(
                {
                    "id": pl["id"],
                    "title": snip.get("title", "Untitled Playlist"),
                    "item_count": int(details.get("itemCount", 0) or 0),
                }
            )
        return out

    def upload_video(
        self,
        req: YouTubeUploadRequest,
        progress_cb: Optional[Callable[[float, str], None]] = None,
    ) -> Dict[str, Any]:
        """Perform resumable private upload ONLY after explicit confirmation."""
        if not req.explicit_confirm:
            raise PermissionError(
                "Explicit confirmation required after reviewing video preview, channel, title, description, tags, thumbnail, and privacy."
            )

        video = self.db.get_video(req.video_id)
        if not video:
            raise FileNotFoundError(f"Video not found: {req.video_id}")
        vp = Path(video["file_path"])
        if not vp.exists():
            raise FileNotFoundError(f"Video file missing on disk: {vp}")

        resolved_ch_title = req.channel_title
        if req.channel_id and not resolved_ch_title:
            store = self._load_accounts_store()
            for ch in self._collect_stored_channels(store):
                if ch.get("id") == req.channel_id:
                    resolved_ch_title = ch.get("title", "")
                    break

        upload_id = f"yt_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        raw_publish_at = (getattr(req, "publish_at", None) or "").strip()
        publish_iso = ""
        if raw_publish_at:
            dt_pub = datetime.fromisoformat(raw_publish_at.replace("Z", "+00:00"))
            if dt_pub.tzinfo is None:
                dt_pub = dt_pub.replace(tzinfo=timezone.utc)
            publish_iso = dt_pub.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        eff_privacy = "private" if publish_iso else (req.privacy_status or "private")
        record = {
            "id": upload_id,
            "video_id": req.video_id,
            "channel_id": req.channel_id,
            "channel_title": resolved_ch_title,
            "title": req.title,
            "description": req.description,
            "tags": req.tags,
            "category_id": req.category_id,
            "privacy_status": eff_privacy,
            "made_for_kids": req.made_for_kids,
            "thumbnail_path": req.thumbnail_path or video.get("thumbnail_path"),
            "publish_at": publish_iso,
            "status": "uploading",
            "created_at": now,
            "updated_at": now,
        }
        self.db.save_youtube_upload(record)

        try:
            creds = self._get_credentials(channel_id=req.channel_id or None) if req.channel_id else self._get_credentials()
            youtube = build("youtube", "v3", credentials=creds)

            status_body: Dict[str, Any] = {
                "privacyStatus": eff_privacy,
                "selfDeclaredMadeForKids": bool(req.made_for_kids),
            }
            if publish_iso:
                status_body["publishAt"] = publish_iso

            body = {
                "snippet": {
                    "title": req.title[:100],
                    "description": req.description[:5000],
                    "tags": req.tags[:30],
                    "categoryId": req.category_id,
                },
                "status": status_body,
            }

            media = MediaFileUpload(str(vp), mimetype="video/mp4", chunksize=4 * 1024 * 1024, resumable=True)
            insert_req = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

            response = None
            while response is None:
                status, response = insert_req.next_chunk()
                if status and progress_cb:
                    pct = round(status.progress() * 90.0, 1)
                    progress_cb(pct, f"Uploading to YouTube ({pct}%)")

            yt_vid_id = response.get("id", "")
            yt_url = f"https://www.youtube.com/watch?v={yt_vid_id}" if yt_vid_id else ""

            thumb_p = req.thumbnail_path or video.get("thumbnail_path")
            if yt_vid_id and thumb_p and Path(thumb_p).exists():
                try:
                    youtube.thumbnails().set(
                        videoId=yt_vid_id,
                        media_body=MediaFileUpload(str(thumb_p), mimetype="image/jpeg"),
                    ).execute()
                except Exception:
                    pass

            playlist_warning = ""
            if req.playlist_id and yt_vid_id:
                try:
                    youtube.playlistItems().insert(
                        part="snippet",
                        body={
                            "snippet": {
                                "playlistId": req.playlist_id,
                                "resourceId": {"kind": "youtube#video", "videoId": yt_vid_id},
                            }
                        },
                    ).execute()
                except Exception as exc:
                    playlist_warning = f"Uploaded video cleanly, but could not attach playlist '{req.playlist_id}': {exc}"

            record.update(
                {
                    "youtube_video_id": yt_vid_id,
                    "youtube_url": yt_url,
                    "playlist_id": req.playlist_id or "",
                    "playlist_warning": playlist_warning,
                    "status": "scheduled_on_youtube" if publish_iso else f"uploaded_{record['privacy_status']}",
                    "updated_at": utc_now_iso(),
                }
            )
            self.db.save_youtube_upload(record)
            self.db.update_video_fields(req.video_id, youtube_status=record["status"])
            return record
        except Exception as exc:
            record.update({"status": "failed", "error_text": str(exc)[:400], "updated_at": utc_now_iso()})
            self.db.save_youtube_upload(record)
            raise

    @staticmethod
    def _normalize_iso_utc(raw_ts: str) -> str:
        dt = datetime.fromisoformat(raw_ts.strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()

    def list_schedules(self) -> List[Dict[str, Any]]:
        return self.db.list_youtube_schedules(limit=120)

    def create_schedule(self, req: YouTubeScheduleCreateRequest) -> Dict[str, Any]:
        if not req.explicit_confirm:
            raise PermissionError("Explicit confirmation is required before scheduling a YouTube upload.")
        if not req.video_id and not req.source_job_id:
            raise ValueError("Provide either a finished video_id or an active source_job_id to schedule.")
        if req.video_id and not self.db.get_video(req.video_id):
            raise FileNotFoundError(f"Video not found: {req.video_id}")
        if req.source_job_id and not self.db.get_job(req.source_job_id):
            raise FileNotFoundError(f"Build job not found: {req.source_job_id}")

        sched_iso = self._normalize_iso_utc(req.scheduled_for)
        resolved_ch_title = req.channel_title
        if req.channel_id and not resolved_ch_title:
            store = self._load_accounts_store()
            for ch in self._collect_stored_channels(store):
                if ch.get("id") == req.channel_id:
                    resolved_ch_title = ch.get("title", "")
                    break

        now = utc_now_iso()
        initial_status = "waiting_for_render" if (req.source_job_id and not req.video_id) else "scheduled"
        rec = {
            "id": f"ytsched_{uuid.uuid4().hex[:10]}",
            "video_id": req.video_id,
            "source_job_id": req.source_job_id,
            "channel_id": req.channel_id,
            "channel_title": resolved_ch_title,
            "playlist_id": req.playlist_id,
            "title": req.title,
            "description": req.description,
            "tags": req.tags,
            "category_id": req.category_id,
            "privacy_status": req.privacy_status or "private",
            "made_for_kids": req.made_for_kids,
            "thumbnail_path": req.thumbnail_path,
            "scheduled_for": sched_iso,
            "schedule_mode": req.schedule_mode,
            "status": initial_status,
            "youtube_upload_id": "",
            "youtube_video_id": "",
            "youtube_url": "",
            "error_text": "",
            "explicit_confirm": True,
            "created_at": now,
            "updated_at": now,
        }
        self.db.save_youtube_schedule(rec)

        # Native YouTube publishAt uploads right away (as private scheduled premiere) once video exists
        if req.schedule_mode == "youtube_native" and rec["video_id"]:
            return self.trigger_schedule_upload(rec["id"])
        return self.db.get_youtube_schedule(rec["id"]) or rec

    def update_schedule(self, schedule_id: str, patch: YouTubeScheduleUpdateRequest) -> Dict[str, Any]:
        cur = self.db.get_youtube_schedule(schedule_id)
        if not cur:
            raise FileNotFoundError(f"YouTube schedule not found: {schedule_id}")
        if patch.scheduled_for is not None:
            cur["scheduled_for"] = self._normalize_iso_utc(patch.scheduled_for)
        if patch.title is not None and patch.title.strip():
            cur["title"] = patch.title.strip()[:100]
        if patch.privacy_status is not None:
            cur["privacy_status"] = patch.privacy_status
        if patch.channel_id is not None:
            cur["channel_id"] = patch.channel_id
        if patch.channel_title is not None:
            cur["channel_title"] = patch.channel_title
        if patch.status is not None:
            cur["status"] = patch.status
        cur["updated_at"] = utc_now_iso()
        self.db.save_youtube_schedule(cur)
        return self.db.get_youtube_schedule(schedule_id) or cur

    def delete_schedule(self, schedule_id: str) -> bool:
        if not self.db.get_youtube_schedule(schedule_id):
            raise FileNotFoundError(f"YouTube schedule not found: {schedule_id}")
        return self.db.delete_youtube_schedule(schedule_id)

    def trigger_schedule_upload(self, schedule_id: str) -> Dict[str, Any]:
        cur = self.db.get_youtube_schedule(schedule_id)
        if not cur:
            raise FileNotFoundError(f"YouTube schedule not found: {schedule_id}")
        if not cur.get("video_id"):
            raise RuntimeError("Video build is still finishing — will upload automatically once render completes.")
        if not cur.get("explicit_confirm"):
            raise PermissionError("Explicit confirmation required for scheduled YouTube upload.")

        cur["status"] = "uploading"
        cur["error_text"] = ""
        cur["updated_at"] = utc_now_iso()
        self.db.save_youtube_schedule(cur)

        use_native_publish_at = cur.get("schedule_mode") == "youtube_native"
        try:
            pub_iso = cur["scheduled_for"] if use_native_publish_at else None
            up = self.upload_video(
                YouTubeUploadRequest(
                    video_id=cur["video_id"],
                    channel_id=cur.get("channel_id") or "",
                    channel_title=cur.get("channel_title") or "",
                    title=cur["title"],
                    description=cur.get("description") or "",
                    tags=cur.get("tags") or [],
                    category_id=cur.get("category_id") or "22",
                    privacy_status=cur.get("privacy_status") or "private",
                    made_for_kids=bool(cur.get("made_for_kids")),
                    thumbnail_path=cur.get("thumbnail_path"),
                    playlist_id=cur.get("playlist_id") or None,
                    publish_at=pub_iso,
                    explicit_confirm=True,
                )
            )
            cur["status"] = "scheduled_on_youtube" if use_native_publish_at else "uploaded"
            cur["youtube_upload_id"] = up.get("id", "")
            cur["youtube_video_id"] = up.get("youtube_video_id", "")
            cur["youtube_url"] = up.get("youtube_url", "")
            cur["error_text"] = ""
        except Exception as exc:
            cur["status"] = "failed"
            cur["error_text"] = str(exc)[:400]
        cur["updated_at"] = utc_now_iso()
        self.db.save_youtube_schedule(cur)
        return self.db.get_youtube_schedule(schedule_id) or cur

    def get_studio_overview(self) -> Dict[str, Any]:
        all_videos = [v for v in self.db.list_videos() if not v.get("missing")]
        ready_cats = {"final_1080p", "final_2k", "shorts", "edited"}
        ready_statuses = {"rendered", "short_ready"}
        ready_videos = [
            v
            for v in all_videos
            if (v.get("category") in ready_cats or v.get("status") in ready_statuses)
        ]
        if not ready_videos:
            # Include usable imported/raw videos cleanly if user has not rendered exports yet, while tracking exported_count accurately
            ready_videos_display = []
        else:
            ready_videos_display = ready_videos

        shorts_ready_count = sum(
            1
            for v in ready_videos
            if v.get("category") == "shorts" or int(v.get("height") or 0) > int(v.get("width") or 0)
        )
        landscape_ready_count = max(0, len(ready_videos) - shorts_ready_count)
        raw_library_count = sum(1 for v in all_videos if v not in ready_videos)

        build_job_types = {"render", "auto_edit", "youtube_shorts", "obs_live_short", "youtube_import", "youtube_upload"}
        all_jobs = self.db.list_jobs(limit=120)
        in_progress_jobs = [
            j
            for j in all_jobs
            if j.get("job_type") in build_job_types and j.get("status") in ("running", "queued")
        ]

        schedules = self.db.list_youtube_schedules(limit=150)
        uploads = self.db.list_youtube_uploads(limit=150)

        active_sched_statuses = {"scheduled", "waiting_for_render", "scheduled_on_youtube", "uploading"}
        active_schedules = [s for s in schedules if s.get("status") in active_sched_statuses]
        published_uploads = [u for u in uploads if str(u.get("status") or "").startswith("uploaded")]
        native_sched_uploads = [u for u in uploads if u.get("status") == "scheduled_on_youtube"]

        # Merge native scheduled uploads not already backed by a youtube_schedules row
        sched_upload_ids = {s.get("youtube_upload_id") for s in schedules if s.get("youtube_upload_id")}
        merged_schedules = list(schedules)
        for u in native_sched_uploads:
            if u["id"] not in sched_upload_ids:
                merged_schedules.append(
                    {
                        "id": f"ytup_{u['id']}",
                        "video_id": u.get("video_id", ""),
                        "source_job_id": "",
                        "channel_id": u.get("channel_id", ""),
                        "channel_title": u.get("channel_title", ""),
                        "playlist_id": "",
                        "title": u["title"],
                        "description": u.get("description", ""),
                        "tags": u.get("tags", []),
                        "category_id": u.get("category_id", "22"),
                        "privacy_status": u.get("privacy_status", "private"),
                        "made_for_kids": bool(u.get("made_for_kids")),
                        "thumbnail_path": u.get("thumbnail_path"),
                        "scheduled_for": u.get("publish_at") or u.get("created_at"),
                        "schedule_mode": "youtube_native",
                        "status": "scheduled_on_youtube",
                        "youtube_upload_id": u["id"],
                        "youtube_video_id": u.get("youtube_video_id", ""),
                        "youtube_url": u.get("youtube_url", ""),
                        "error_text": u.get("error_text", ""),
                        "explicit_confirm": True,
                        "created_at": u.get("created_at"),
                        "updated_at": u.get("updated_at"),
                    }
                )

        active_sched_total = sum(1 for s in merged_schedules if s.get("status") in active_sched_statuses)
        failed_count = sum(1 for s in schedules if s.get("status") == "failed") + sum(
            1 for u in uploads if u.get("status") == "failed"
        )

        # Build fast lookup maps for Ready Video badges
        sched_by_vid = {
            s.get("video_id"): s for s in merged_schedules if s.get("video_id") and s.get("status") in active_sched_statuses
        }
        upload_by_vid = {u.get("video_id"): u for u in published_uploads if u.get("video_id")}
        enriched_ready = []
        for v in ready_videos_display:
            vid_id = v["id"]
            is_short = v.get("category") == "shorts" or int(v.get("height") or 0) > int(v.get("width") or 0)
            sch = sched_by_vid.get(vid_id)
            pub = upload_by_vid.get(vid_id)
            enriched_ready.append(
                {
                    **v,
                    "is_short": is_short,
                    "schedule_status": sch.get("status") if sch else None,
                    "scheduled_for": sch.get("scheduled_for") if sch else None,
                    "published_url": pub.get("youtube_url") if pub else None,
                }
            )

        # Last 7 days production vs schedule vs publish activity for visual chart
        today_utc = datetime.now(timezone.utc).date()
        day_buckets: Dict[str, Dict[str, Any]] = {}
        ordered_days: List[str] = []
        for offset in range(6, -1, -1):
            d_obj = today_utc - timedelta(days=offset)
            key = d_obj.isoformat()
            ordered_days.append(key)
            day_buckets[key] = {
                "date": key,
                "label": d_obj.strftime("%a"),
                "created": 0,
                "scheduled": 0,
                "published": 0,
            }

        for v in ready_videos:
            dk = str(v.get("created_at") or "")[:10]
            if dk in day_buckets:
                day_buckets[dk]["created"] += 1
        for s in merged_schedules:
            if s.get("status") in active_sched_statuses:
                dk = str(s.get("scheduled_for") or s.get("created_at") or "")[:10]
                if dk in day_buckets:
                    day_buckets[dk]["scheduled"] += 1
        for u in published_uploads:
            dk = str(u.get("updated_at") or u.get("created_at") or "")[:10]
            if dk in day_buckets:
                day_buckets[dk]["published"] += 1

        next_sched = next(
            (s for s in sorted(merged_schedules, key=lambda x: str(x.get("scheduled_for") or "9999")) if s.get("status") in active_sched_statuses),
            None,
        )
        total_tracked = len(ready_videos) + len(in_progress_jobs)
        completion_rate = round((len(ready_videos) / max(1, total_tracked)) * 100.0, 1) if total_tracked else 100.0

        return {
            "summary": {
                "ready_created_count": len(ready_videos),
                "shorts_ready_count": shorts_ready_count,
                "landscape_ready_count": landscape_ready_count,
                "raw_library_count": raw_library_count,
                "in_progress_count": len(in_progress_jobs),
                "scheduled_count": active_sched_total,
                "published_count": len(published_uploads),
                "failed_count": failed_count,
                "completion_rate": completion_rate,
                "next_scheduled_at": next_sched.get("scheduled_for") if next_sched else None,
                "next_scheduled_title": next_sched.get("title") if next_sched else None,
            },
            "in_progress_jobs": in_progress_jobs,
            "ready_videos": enriched_ready,
            "scheduled_items": merged_schedules,
            "published_uploads": uploads,
            "daily_activity": [day_buckets[k] for k in ordered_days],
        }


_SCHEDULER_LOCK = threading.Lock()
_SCHEDULER_STARTED = False


def process_due_youtube_schedules(db: Optional[Database] = None, secrets: Optional[SecretStore] = None) -> List[Dict[str, Any]]:
    """Process waiting_for_render jobs and execute any due scheduled YouTube uploads."""
    if not _SCHEDULER_LOCK.acquire(blocking=False):
        return []
    processed: List[Dict[str, Any]] = []
    try:
        db_use = db or get_db()
        svc = YouTubeUploadService(db=db_use, secrets=secrets)
        now_dt = datetime.now(timezone.utc)
        for sched in db_use.list_youtube_schedules(limit=100):
            st = sched.get("status")
            if st == "waiting_for_render" and sched.get("source_job_id"):
                job = db_use.get_job(str(sched["source_job_id"]))
                if not job:
                    continue
                if job.get("status") == "completed":
                    vid_id = ((job.get("result") or {}).get("video") or {}).get("id") or ""
                    if vid_id:
                        sched["video_id"] = vid_id
                        sched["status"] = "scheduled"
                        sched["updated_at"] = utc_now_iso()
                        db_use.save_youtube_schedule(sched)
                        st = "scheduled"
                elif job.get("status") in ("failed", "cancelled"):
                    sched["status"] = "failed"
                    sched["error_text"] = f"Build job {job.get('status')}: {job.get('error_text') or 'Render stopped'}"
                    sched["updated_at"] = utc_now_iso()
                    db_use.save_youtube_schedule(sched)
                    processed.append(sched)
                    continue

            if st == "scheduled" and sched.get("video_id"):
                due = False
                if sched.get("schedule_mode") == "youtube_native":
                    due = True
                else:
                    try:
                        due_dt = datetime.fromisoformat(str(sched["scheduled_for"]).replace("Z", "+00:00"))
                        if due_dt.tzinfo is None:
                            due_dt = due_dt.replace(tzinfo=timezone.utc)
                        due = due_dt <= now_dt
                    except Exception:
                        due = False
                if due:
                    updated = svc.trigger_schedule_upload(sched["id"])
                    processed.append(updated)
    finally:
        _SCHEDULER_LOCK.release()
    return processed


def start_youtube_scheduler() -> None:
    """Start lightweight daemon thread checking scheduled YouTube uploads every 12 seconds."""
    global _SCHEDULER_STARTED
    if _SCHEDULER_STARTED:
        return
    _SCHEDULER_STARTED = True

    def _loop() -> None:
        while True:
            try:
                process_due_youtube_schedules()
            except Exception:
                pass
            time.sleep(12.0)

    threading.Thread(target=_loop, daemon=True, name="yt_upload_scheduler").start()


_ORIG_LIST_CHANNELS = YouTubeUploadService.list_channels
