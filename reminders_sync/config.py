"""Settings, all from the environment."""

from __future__ import annotations

import os
from dataclasses import dataclass


def _int(name: str, default: int) -> int:
    value = os.environ.get(name, "").strip()
    return int(value) if value else default


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read().strip()


@dataclass(frozen=True)
class Config:
    state_dir: str
    apple_id: str
    apple_password: str
    # Another pyicloud session file (or icloud-photos-sync's .trust-token.json)
    # whose trust token lets this service sign in without a 2FA code.
    shared_trust_token_file: str | None
    reminders_list: str
    ticktick_project: str
    ticktick_client_file: str
    ticktick_token_file: str
    poll_seconds: int
    # Another pyicloud service's session directory (read-only): copied in
    # whenever ours is missing or refused, so both share one sign-in.
    shared_session_dir: str | None

    @classmethod
    def from_env(cls) -> "Config":
        state = os.environ.get("STATE_DIR", "/state")
        return cls(
            state_dir=state,
            apple_id=_read(os.environ["APPLE_ID_USER_FILE"]),
            apple_password=_read(os.environ["APPLE_ID_PWD_FILE"]),
            shared_trust_token_file=os.environ.get("SHARED_TRUST_TOKEN_FILE") or None,
            reminders_list=os.environ.get("REMINDERS_LIST", "Grocery List"),
            ticktick_project=os.environ.get("TICKTICK_PROJECT", "Grocery List"),
            ticktick_client_file=os.environ.get("TICKTICK_CLIENT_FILE", os.path.join(state, "ticktick-client.json")),
            ticktick_token_file=os.environ.get("TICKTICK_TOKEN_FILE", os.path.join(state, "ticktick-token.json")),
            poll_seconds=_int("POLL_SECONDS", 60),
            shared_session_dir=os.environ.get("SHARED_SESSION_DIR") or None,
        )

