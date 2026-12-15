"""A Google Tasks list, through the official Tasks API (OAuth, the tasks scope only).

Gemini adds to the default list, so name that list as the grocery list (TASKS_LIST).
Subtasks are sub-items. A task moved to another list counts as deleted.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

from ..model import COMPLETED, DELETED, OPEN, Item, same_name

API = "https://tasks.googleapis.com/tasks/v1"
TOKEN_URL = "https://oauth2.googleapis.com/token"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
SCOPE = "https://www.googleapis.com/auth/tasks"
REDIRECT = "http://localhost:8765/callback"


class TasksAuthError(Exception):
    """Google refused the refresh token: run `tasks-login` again."""


class NotFound(Exception):
    pass


class GoogleTasks:
    name = "tasks"

    def __init__(self, client_id: str, client_secret: str, refresh_token: str, list_name: str):
        self.client_id, self.client_secret, self.refresh_token = client_id, client_secret, refresh_token
        self.list_name = list_name
        self.token: str | None = None
        self.token_expires = 0.0
        self.list_id: str | None = None
        self._positions: dict[str, str] = {}

    # -- HTTP --
    def _access_token(self) -> str:
        if self.token and time.time() < self.token_expires - 60:
            return self.token
        try:
            res = _post_form(TOKEN_URL, {"client_id": self.client_id, "client_secret": self.client_secret,
                                         "refresh_token": self.refresh_token, "grant_type": "refresh_token"})
        except urllib.error.HTTPError as e:
            if e.code in (400, 401):
                raise TasksAuthError(f"Google refused the Tasks sign-in ({_error(e)})") from None
            raise
        self.token, self.token_expires = res["access_token"], time.time() + int(res.get("expires_in", 3600))
        return self.token

    def _request(self, method: str, path: str, body: dict | None = None, query: dict | None = None) -> dict:
        url = API + path + ("?" + urllib.parse.urlencode(query) if query else "")
        for attempt in (1, 2):
            req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                         headers={"Authorization": f"Bearer {self._access_token()}",
                                                  "Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    raw = resp.read()
                    return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    raise NotFound(path) from None
                if e.code == 401 and attempt == 1:
                    self.token = None  # expired early: refresh once
                    continue
                raise
        raise AssertionError("unreachable")

    def _list(self) -> str:
        if self.list_id is None:
            lists = self._request("GET", "/users/@me/lists", query={"maxResults": 100}).get("items", [])
            match = next((tl for tl in lists if same_name(tl.get("title", ""), self.list_name)), None)
            if match is None:
                raise RuntimeError(f"no Google Tasks list named {self.list_name!r}")
            self.list_id = match["id"]
        return self.list_id

    # -- Provider --
    def open_items(self) -> list[Item]:
        out, page = [], None
        self._positions = {}
        while True:
            q = {"showCompleted": "false", "showHidden": "false", "maxResults": 100}
            if page:
                q["pageToken"] = page
            try:
                res = self._request("GET", f"/lists/{self._list()}/tasks", query=q)
            except NotFound:
                self.list_id = None  # the list was deleted or recreated: look it up again next pass
                raise
            for t in res.get("items", []):
                if t.get("status") == "needsAction" and not t.get("deleted"):
                    out.append(Item(t["id"], t.get("title", ""), t.get("parent")))
                    if not t.get("parent"):
                        self._positions[t["id"]] = t.get("position", "")
            page = res.get("nextPageToken")
            if not page:
                return out

    # -- order: Google's position strings; moves go after a given task --
    def order(self) -> list[str]:
        return sorted(self._positions, key=self._positions.get)

    def reorder(self, ids: list[str]) -> None:
        cur = [i for i in self.order() if i in set(ids)]
        prev = None
        for tid in ids:
            at = 0 if prev is None else cur.index(prev) + 1
            if cur.index(tid) != at:
                self._request("POST", f"/lists/{self._list()}/tasks/{tid}/move", None, {"previous": prev} if prev else None)
                cur.remove(tid)
                cur.insert(0 if prev is None else cur.index(prev) + 1, tid)
            prev = tid

    def state(self, item_id: str) -> str:
        try:
            t = self._request("GET", f"/lists/{self._list()}/tasks/{item_id}")
        except NotFound:
            return DELETED
        if t.get("deleted"):
            return DELETED
        return COMPLETED if t.get("status") == "completed" else OPEN

    def create(self, title: str, parent: Item | None) -> Item:
        q = {"parent": parent.id} if parent else None
        t = self._request("POST", f"/lists/{self._list()}/tasks", {"title": title}, q)
        return Item(t["id"], t.get("title", title), parent.id if parent else None)

    def rename(self, item: Item, title: str) -> None:
        self._request("PATCH", f"/lists/{self._list()}/tasks/{item.id}", {"title": title})

    def complete(self, item: Item) -> None:
        self._request("PATCH", f"/lists/{self._list()}/tasks/{item.id}", {"status": "completed"})

    def delete(self, item: Item) -> None:
        try:
            self._request("DELETE", f"/lists/{self._list()}/tasks/{item.id}")
        except NotFound:
            pass


def _post_form(url: str, form: dict) -> dict:
    req = urllib.request.Request(url, data=urllib.parse.urlencode(form).encode(), method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def _error(e: urllib.error.HTTPError) -> str:
    try:
        return json.loads(e.read()).get("error", str(e.code))
    except ValueError:
        return str(e.code)


def authorize_url(client_id: str, state: str, verifier: str) -> str:
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": client_id, "redirect_uri": REDIRECT, "response_type": "code", "scope": SCOPE,
        "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})


def exchange_code(client_id: str, client_secret: str, code: str, verifier: str) -> str:
    """The refresh token for an approval's code."""
    res = _post_form(TOKEN_URL, {"client_id": client_id, "client_secret": client_secret, "code": code,
                                 "code_verifier": verifier, "redirect_uri": REDIRECT, "grant_type": "authorization_code"})
    if "refresh_token" not in res:
        raise TasksAuthError("Google sent no refresh token")
    return res["refresh_token"]


def new_verifier() -> str:
    return secrets.token_urlsafe(48)
