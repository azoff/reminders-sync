"""Settings, all from the environment (credentials included: no auth files)."""

from __future__ import annotations

import base64
import os
from dataclasses import dataclass


def _int(name: str, default: int) -> int:
    value = os.environ.get(name, "").strip()
    return int(value) if value else default


def _env_or_file(name: str) -> str:
    """NAME, else the contents of NAME_FILE."""
    if os.environ.get(name):
        return os.environ[name].strip()
    path = os.environ.get(name + "_FILE")
    if path:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    return ""


def _b64(name: str) -> str:
    value = os.environ.get(name, "").strip()
    return base64.b64decode(value).decode().strip() if value else ""


@dataclass(frozen=True)
class Config:
    state_dir: str
    apple_id: str
    apple_password: str
    # Another pyicloud service's session directory (read-only): copied in
    # whenever ours is missing or refused, so both share one sign-in.
    shared_session_dir: str | None
    shared_trust_token_file: str | None
    reminders_list: str
    ticktick_project: str
    ticktick_client_id: str
    ticktick_client_secret: str
    ticktick_token: str
    ticktick_token_expires: int  # unix time, 0 = unknown
    amazon_cookies: str  # the Cookie header of a signed-in amazon.com browser
    amazon_list_id: str
    keep_email: str  # the Google account the Keep list is shared with
    keep_master_token: str
    keep_list: str
    keep_poll_seconds: int
    tasks_client_id: str  # Google Tasks: an OAuth desktop client of your own project
    tasks_client_secret: str
    tasks_refresh_token: str
    tasks_list: str
    poll_seconds: int
    notice_url: str  # where to post "stopped syncing" / "syncing again" messages; empty = log only
    notice_token: str

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            state_dir=os.environ.get("STATE_DIR", "/state"),
            apple_id=_env_or_file("APPLE_ID_USER"),
            apple_password=_env_or_file("APPLE_ID_PWD"),
            shared_session_dir=os.environ.get("SHARED_SESSION_DIR") or None,
            shared_trust_token_file=os.environ.get("SHARED_TRUST_TOKEN_FILE") or None,
            reminders_list=os.environ.get("REMINDERS_LIST", "Grocery List"),
            ticktick_project=os.environ.get("TICKTICK_PROJECT", "Grocery List"),
            ticktick_client_id=os.environ.get("TICKTICK_CLIENT_ID", ""),
            ticktick_client_secret=os.environ.get("TICKTICK_CLIENT_SECRET", ""),
            ticktick_token=os.environ.get("TICKTICK_TOKEN", ""),
            ticktick_token_expires=_int("TICKTICK_TOKEN_EXPIRES", 0),
            amazon_cookies=_b64("AMAZON_COOKIES_B64"),
            amazon_list_id=os.environ.get("AMAZON_LIST_ID", ""),
            keep_email=os.environ.get("KEEP_EMAIL", "").strip(),
            keep_master_token=os.environ.get("KEEP_MASTER_TOKEN", "").strip(),
            keep_list=os.environ.get("KEEP_LIST", "Grocery List"),
            keep_poll_seconds=_int("KEEP_POLL_SECONDS", 3600),
            tasks_client_id=os.environ.get("GOOGLE_TASKS_CLIENT_ID", "").strip(),
            tasks_client_secret=os.environ.get("GOOGLE_TASKS_CLIENT_SECRET", "").strip(),
            tasks_refresh_token=os.environ.get("GOOGLE_TASKS_REFRESH_TOKEN", "").strip(),
            tasks_list=os.environ.get("TASKS_LIST", "Grocery List"),
            poll_seconds=_int("POLL_SECONDS", 60),
            notice_url=os.environ.get("NOTICE_URL", "").strip(),
            notice_token=os.environ.get("NOTICE_TOKEN", "").strip(),
        )
