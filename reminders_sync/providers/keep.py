"""A Google Keep checklist, through gkeepapi (Keep's Android sync API; unofficial).

Signed in with a Google master token (KEEP_MASTER_TOKEN, from `keep-login`).
Indented Keep items are sub-items. Keep is read at most once per poll
interval (an hour by default: Google disabled an account polled every
minute); changes from the other lists are sent right away, so a stored link
never points at an item Google hasn't seen. A refused token is never retried.

A master token opens the whole Google account, so guard() lets this process
send Google only Keep's two requests and counts every one it sees.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import time
import urllib.parse

import gkeepapi
import requests
from gkeepapi import exception as kx
from gkeepapi.node import List, ListItem, NewListItemPlacementValue

from ..model import COMPLETED, DELETED, OPEN, Item, same_name

log = logging.getLogger(__name__)


class KeepAuthError(Exception):
    """Google refused the master token: run `keep-login` again."""


class KeepGuardError(Exception):
    """Something tried to send Google a request that isn't Keep's."""


KEEP_APP = "com.google.android.keep"
# Keep's sync, and the hourly token for Keep's scopes only (memento is Keep's API name).
ALLOWED = {("android.clients.google.com", "/auth"), ("www.googleapis.com", "/notes/v1/changes")}


def _google(host: str) -> bool:
    return any(host == d or host.endswith("." + d) for d in ("google.com", "googleapis.com", "gstatic.com", "youtube.com"))


def allowed(method: str, url: str, body) -> tuple[bool, str]:
    """Whether a request may go out, and what to count it as."""
    u = urllib.parse.urlsplit(url)
    key = f"{method} {u.hostname}{u.path}"
    if method != "POST" or (u.hostname, u.path) not in ALLOWED:
        return False, key
    if u.path == "/auth":
        text = body.decode() if isinstance(body, bytes) else (body or "")
        form = urllib.parse.parse_qs(text)
        scopes = form.get("service", ["?"])[0]
        return scopes == gkeepapi.Keep.OAUTH_SCOPES and form.get("app") == [KEEP_APP], f"{key} {scopes}"
    return True, key


class Audit:
    """Counts of Google requests, sent and blocked, kept in the state directory."""

    def __init__(self, path: str):
        self.path = path
        try:
            with open(path, encoding="utf-8") as f:
                self.data = json.load(f)
        except (OSError, ValueError):
            self.data = {"since": int(time.time()), "sent": {}, "blocked": {}}

    def note(self, key: str, ok: bool) -> None:
        bucket = self.data["sent" if ok else "blocked"]
        bucket[key] = bucket.get(key, 0) + 1
        self.data["last"] = int(time.time())
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=1, sort_keys=True)
        os.replace(tmp, self.path)


def guard(audit: Audit) -> None:
    """Make every requests session in this process refuse Google requests that aren't Keep's."""
    if getattr(requests.Session.send, "keep_guard", False):
        return
    send = requests.Session.send

    def guarded(self, request, **kw):
        host = urllib.parse.urlsplit(request.url).hostname or ""
        if _google(host):
            ok, key = allowed(request.method, request.url, request.body)
            audit.note(key, ok)
            if not ok:
                log.error("blocked a Google request that isn't Keep's: %s", key)
                raise KeepGuardError(key)
        return send(self, request, **kw)

    guarded.keep_guard = True
    requests.Session.send = guarded


def device_id(email: str) -> str:
    """A stable Android-style id, so Google sees one device, not a new one per restart."""
    return hashlib.sha1(email.casefold().encode()).hexdigest()[:16]


class Keep:
    name = "keep"

    def __init__(self, email: str, master_token: str, list_name: str, keep=None, poll_seconds: int = 3600):
        self.email, self.token, self.list_name = email, master_token, list_name
        self.keep = keep or gkeepapi.Keep()
        self.signed_in = keep is not None
        self.refused = False
        self.poll_seconds = poll_seconds
        self.last_sync = -math.inf
        self.list: List | None = None

    # -- Keep --
    def _sync(self) -> None:
        if self.refused:
            raise KeepAuthError("Google refused the Keep token")
        try:
            if not self.signed_in:
                self.keep.authenticate(self.email, self.token, device_id=device_id(self.email))
                self.signed_in = True
            else:
                self.keep.sync()
        except kx.ResyncRequiredException:
            self.keep.sync(resync=True)
        except kx.LoginException as e:
            self.signed_in, self.refused = False, True
            raise KeepAuthError(f"Google refused the Keep sign-in ({type(e).__name__})") from None
        self.last_sync = time.monotonic()

    def _find_list(self) -> List:
        found = [n for n in self.keep.all() if isinstance(n, List) and not n.trashed and not n.deleted
                 and same_name(n.title, self.list_name)]
        if not found:
            raise RuntimeError(f"no Keep list named {self.list_name!r} (is it shared with the sync account?)")
        return sorted(found, key=lambda n: n.archived)[0]

    def _node(self, item_id: str) -> ListItem | None:
        node = self.list.get(item_id) if self.list else None
        return node if isinstance(node, ListItem) and not node.deleted else None

    # -- Provider --
    def open_items(self) -> list[Item]:
        if not self.signed_in or time.monotonic() - self.last_sync >= self.poll_seconds:
            self._sync()
        self.list = self._find_list()
        return [Item(n.id, n.text, n.parent_item.id if n.parent_item is not None else None)
                for n in self.list.unchecked]

    def state(self, item_id: str) -> str:
        node = self._node(item_id)
        if node is None:
            return DELETED
        return COMPLETED if node.checked else OPEN

    def create(self, title: str, parent: Item | None) -> Item:
        parent_node = self._node(parent.id) if parent else None
        if parent and parent_node is None:
            raise RuntimeError("the parent item left Keep")
        node = (parent_node or self.list).add(title, False, NewListItemPlacementValue.Bottom)
        self._sync()
        return Item(node.id, title, parent.id if parent else None)

    def rename(self, item: Item, title: str) -> None:
        node = self._node(item.id)
        if node is not None:
            node.text = title
            self._sync()

    def complete(self, item: Item) -> None:
        node = self._node(item.id)
        if node is not None:
            node.checked = True
            self._sync()

    def delete(self, item: Item) -> None:
        node = self._node(item.id)
        if node is not None:
            node.delete()
            self._sync()


def exchange(email: str, oauth_token: str) -> str:
    """Turn the browser's one-time oauth_token cookie into a lasting master token."""
    import gpsoauth

    res = gpsoauth.exchange_token(email, oauth_token, device_id(email))
    if "Token" not in res:
        raise KeepAuthError(f"Google didn't issue a master token ({res.get('Error', 'no reason given')})")
    return res["Token"]
