"""TickTick's Open API (developer.ticktick.com): one OAuth token, plain HTTP."""

from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from ..model import COMPLETED, DELETED, ELSEWHERE, OPEN, UNKNOWN, Item, same_name

API = "https://api.ticktick.com/open/v1"
AUTHORIZE = "https://ticktick.com/oauth/authorize"
TOKEN = "https://ticktick.com/oauth/token"
SCOPE = "tasks:read tasks:write"
REDIRECT_URI = "http://localhost:8765/callback"


class TickTickAuthError(Exception):
    """The token was refused or is missing: run `ticktick-login`."""


def _write_private(path: str, data: dict) -> None:
    fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(path + ".tmp", path)


def authorize_url(client_id: str, state: str) -> str:
    return AUTHORIZE + "?" + urllib.parse.urlencode({
        "scope": SCOPE, "client_id": client_id, "state": state,
        "redirect_uri": REDIRECT_URI, "response_type": "code",
    })


def exchange_code(client_file: str, token_file: str, code: str) -> dict:
    with open(client_file, encoding="utf-8") as f:
        client = json.load(f)
    auth = base64.b64encode(f"{client['client_id']}:{client['client_secret']}".encode()).decode()
    body = urllib.parse.urlencode({
        "code": code, "grant_type": "authorization_code", "scope": SCOPE, "redirect_uri": REDIRECT_URI,
    }).encode()
    req = urllib.request.Request(TOKEN, data=body, headers={
        "Authorization": "Basic " + auth, "Content-Type": "application/x-www-form-urlencoded",
    })
    with urllib.request.urlopen(req, timeout=30) as resp:
        token = json.load(resp)
    token["obtained_at"] = int(time.time())
    _write_private(token_file, token)
    return token


class TickTick:
    """A TickTick list. Nested items are checklist items ("items") of their
    parent task; their Item id is "<task id>/<checklist item id>"."""

    name = "ticktick"

    def __init__(self, token_file: str, project_name: str):
        self.token_file = token_file
        self.project_name = project_name
        self.project_id: str | None = None
        self._tasks: dict[str, dict] = {}  # open tasks from the last read

    def _token(self) -> dict:
        try:
            with open(self.token_file, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError as e:
            raise TickTickAuthError("no TickTick token yet") from e

    def days_left(self) -> float | None:
        t = self._token()
        if not t.get("expires_in"):
            return None
        return (t.get("obtained_at", 0) + t["expires_in"] - time.time()) / 86400

    def _call(self, method: str, path: str, body: dict | None = None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(API + path, data=data, method=method, headers={
            "Authorization": "Bearer " + self._token()["access_token"],
            **({"Content-Type": "application/json"} if data is not None else {}),
        })
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise TickTickAuthError("TickTick refused the token") from e
            raise
        return json.loads(raw) if raw.strip() else None

    def project(self) -> str:
        if self.project_id is None:
            matches = [p for p in self._call("GET", "/project") if same_name(p.get("name", ""), self.project_name)]
            if len(matches) != 1:
                raise LookupError(f"{len(matches)} TickTick lists match the name {self.project_name!r}")
            self.project_id = matches[0]["id"]
        return self.project_id

    def open_items(self) -> list[Item]:
        data = self._call("GET", f"/project/{self.project()}/data") or {}
        self._tasks = {t["id"]: t for t in data.get("tasks", []) if t.get("status", 0) == 0}
        out = []
        for tid, t in self._tasks.items():
            out.append(Item(tid, t.get("title", "")))
            out += [Item(f"{tid}/{c['id']}", c.get("title", ""), tid)
                    for c in t.get("items") or [] if c.get("status", 0) == 0]
        return out

    def _task(self, task_id: str) -> dict | None:
        try:
            return self._call("GET", f"/project/{self.project()}/task/{task_id}")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise

    def state(self, item_id: str) -> str:
        tid, _, cid = item_id.partition("/")
        try:
            task = self._task(tid)
        except Exception:  # noqa: BLE001
            return UNKNOWN
        if not task or task.get("deleted") or task.get("status") == -1:
            return DELETED
        if task.get("projectId") and task["projectId"] != self.project():
            return ELSEWHERE
        if task.get("status") == 2:
            return COMPLETED
        if not cid:
            return OPEN
        child = next((c for c in task.get("items") or [] if c.get("id") == cid), None)
        if child is None:
            return DELETED
        return COMPLETED if child.get("status", 0) != 0 else OPEN

    def _set_items(self, tid: str, items: list[dict]) -> dict:
        task = self._call("POST", f"/task/{tid}", {
            "id": tid, "projectId": self.project(), "kind": "CHECKLIST", "items": items,
        }) or {}
        if task.get("id"):
            self._tasks[tid] = task
        return task

    def _items(self, tid: str) -> list[dict]:
        return [dict(c) for c in (self._tasks.get(tid) or {}).get("items") or []]

    def create(self, title: str, parent: Item | None) -> Item:
        if parent is None:
            task = self._call("POST", "/task", {"title": title, "projectId": self.project()})
            self._tasks[task["id"]] = task
            return Item(task["id"], title)
        before = {c.get("id") for c in self._items(parent.id)}
        task = self._set_items(parent.id, self._items(parent.id) + [{"title": title, "status": 0}])
        made = [c for c in task.get("items") or [] if c.get("id") not in before]
        if len(made) != 1:
            raise RuntimeError("TickTick didn't return the new checklist item")
        return Item(f"{parent.id}/{made[0]['id']}", title, parent.id)

    def _change_child(self, item: Item, change) -> None:
        tid, _, cid = item.id.partition("/")
        items = self._items(tid)
        self._set_items(tid, [c for c in (change(c) if c.get("id") == cid else c for c in items) if c is not None])

    def rename(self, item: Item, title: str) -> None:
        if item.parent is None:
            self._call("POST", f"/task/{item.id}", {"id": item.id, "projectId": self.project(), "title": title})
        else:
            self._change_child(item, lambda c: {**c, "title": title})

    def complete(self, item: Item) -> None:
        if item.parent is None:
            self._call("POST", f"/project/{self.project()}/task/{item.id}/complete")
        else:
            self._change_child(item, lambda c: {**c, "status": 1})

    def delete(self, item: Item) -> None:
        if item.parent is None:
            self._call("DELETE", f"/project/{self.project()}/task/{item.id}")
        else:
            self._change_child(item, lambda c: None)
