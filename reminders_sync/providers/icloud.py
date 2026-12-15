"""Apple Reminders through pyicloud, signed in with another service's session."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import time
from datetime import datetime, timezone

from ..model import COMPLETED, DELETED, ELSEWHERE, OPEN, UNKNOWN, Item, same_name

log = logging.getLogger(__name__)


class NeedsLogin(Exception):
    """Neither our session nor the shared one is accepted, and Apple wants 2FA."""


def _stem(apple_id: str) -> str:
    # pyicloud's file naming: the Apple ID's word characters
    return "".join(c for c in apple_id if re.match(r"\w", c))


def copy_shared_session(shared_dir: str, session_dir: str, apple_id: str) -> bool:
    """Copy another pyicloud service's session (cookies + tokens) into ours.

    Returns True when there was one to copy.
    """
    stem = _stem(apple_id)
    copied = False
    os.makedirs(session_dir, mode=0o700, exist_ok=True)
    for ext in (".session", ".cookiejar"):
        src = os.path.join(shared_dir, stem + ext)
        if os.path.exists(src):
            dst = os.path.join(session_dir, stem + ext)
            shutil.copyfile(src, dst + ".tmp")
            os.chmod(dst + ".tmp", 0o600)
            os.replace(dst + ".tmp", dst)
            copied = True
    return copied


def seed_trust_token(session_dir: str, apple_id: str, token_file: str) -> bool:
    """Put a trust token (pyicloud's or icloud-photos-sync's) into our session data."""
    with open(token_file, encoding="utf-8") as f:
        data = json.load(f)
    token = data.get("trust_token") or data.get("trustToken")
    if not token:
        return False
    path = os.path.join(session_dir, _stem(apple_id) + ".session")
    os.makedirs(session_dir, mode=0o700, exist_ok=True)
    ours: dict = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            try:
                ours = json.load(f)
            except ValueError:
                ours = {}
    if ours.get("trust_token") == token:
        return False
    ours["trust_token"] = token
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(ours, f)
    return True


def _bare(item_id: str) -> str:
    """The list record keeps reminder ids without their "Reminder/" prefix."""
    return item_id.split("/", 1)[-1]


class Reminders:
    name = "icloud"

    def __init__(self, apple_id: str, password: str, state_dir: str, list_name: str,
                 shared_session_dir: str | None = None, shared_trust_token_file: str | None = None):
        self.apple_id = apple_id
        self.password = password
        self.session_dir = os.path.join(state_dir, "session")
        self.list_name = list_name
        self.shared_session_dir = shared_session_dir
        self.shared_trust_token_file = shared_trust_token_file
        self.api = None
        self.list = None
        self._raw: dict = {}  # Item id -> pyicloud Reminder, from the last read
        self._tops: list[str] = []
        self._order: list[str] = []
        self._order_tag: str | None = None

    def _service(self):
        from pyicloud import PyiCloudService  # heavy import, kept out of tests

        api = PyiCloudService(self.apple_id, self.password, cookie_directory=self.session_dir, with_family=False)
        return None if api.requires_2fa else api

    def connect(self):
        """Sign in: our own session, else a fresh copy of the shared one."""
        os.makedirs(self.session_dir, mode=0o700, exist_ok=True)
        have_own = os.path.exists(os.path.join(self.session_dir, _stem(self.apple_id) + ".session"))
        api = None
        if have_own:
            try:
                api = self._service()
            except Exception as e:  # noqa: BLE001 - any refusal: fall back to the shared session
                log.warning("own iCloud session refused: %s", self.redact(str(e))[:200])
        if api is None and self.shared_session_dir and copy_shared_session(
                self.shared_session_dir, self.session_dir, self.apple_id):
            log.info("using the shared iCloud session")
            api = self._service()
        if api is None and self.shared_trust_token_file and seed_trust_token(
                self.session_dir, self.apple_id, self.shared_trust_token_file):
            log.info("using the shared trust token")
            api = self._service()
        if api is None:
            raise NeedsLogin("Apple wants a 2FA code; sign the shared service in again")
        self.api = api
        self.list = self._find_list()
        return api

    def redact(self, text: str) -> str:
        return text.replace(self.apple_id, "<apple-id>")

    def _find_list(self):
        lists = [l for l in self.api.reminders.lists() if not l.deleted and same_name(l.title, self.list_name)]
        if len(lists) != 1:
            raise LookupError(f"{len(lists)} Reminders lists match the name {self.list_name!r}")
        return lists[0]

    @property
    def r(self):
        if self.api is None:
            self.connect()
        return self.api.reminders

    def open_items(self) -> list[Item]:
        res = self.r.list_reminders(self.list, include_completed=False, download_assets=False)
        live = [x for x in res.reminders if not x.completed and not x.deleted and x.list_id == self.list.id]
        self._raw = {x.id: x for x in live}
        items = [Item(x.id, x.title, x.parent_reminder_id if x.parent_reminder_id in self._raw else None) for x in live]
        self._tops = [i.id for i in items if i.parent is None]
        return items

    # -- order: the list record's ReminderIDs (manual lists only) --
    def _list_record(self):
        svc = self.r
        w = svc._writes
        raw = w._get_raw()
        rec = raw.lookup(record_names=[self.list.id], zone_id=w._zone_id).records[0]
        return svc, w, raw, rec

    def order(self) -> list[str]:
        svc, _, _, rec = self._list_record()
        if rec.fields.get_value("SortingStyle") != "manual":
            return []
        if rec.recordChangeTag != self._order_tag:
            self._order = svc._mapper.reminder_ids_for_list_record(rec)
            self._order_tag = rec.recordChangeTag
        pos = {x: n for n, x in enumerate(self._order)}
        return sorted(self._tops, key=lambda i: pos.get(_bare(i), len(pos)))

    def reorder(self, ids: list[str]) -> None:
        svc, w, raw, rec = self._list_record()
        order = svc._mapper.reminder_ids_for_list_record(rec)
        want = [_bare(i) for i in ids]
        moving = set(want)
        slots = [n for n, x in enumerate(order) if x in moving]  # their places in the full list, in turn
        rest = [x for x in want if x not in set(order)]
        new = list(order)
        for n, x in zip(slots, [x for x in want if x in set(order)]):
            new[n] = x
        new += rest
        # pyicloud's own order writer appends one id to what its mapper reads: hand it ours
        mapper = w._mapper
        mapper.reminder_ids_for_list_record = lambda _rec: new[:-1]
        try:
            op = w._build_list_order_update(rec, new[-1])
        finally:
            del mapper.reminder_ids_for_list_record
        res = raw.modify(operations=[op], zone_id=w._zone_id, atomic=True)
        errors = [r for r in res.records if getattr(r, "serverErrorCode", None)]
        if errors:
            raise RuntimeError(f"Reminders refused the new order: {errors[0].serverErrorCode}")
        self._order_tag = None

    def state(self, reminder_id: str) -> str:
        try:
            rem = self.r.get(reminder_id, list_context=self.list)
        except LookupError:
            return DELETED
        except Exception as e:  # noqa: BLE001
            if "NOT_FOUND" in str(e) or "not found" in str(e).lower():
                return DELETED
            log.warning("reminder lookup failed: %s", self.redact(str(e))[:200])
            return UNKNOWN
        if rem.deleted:
            return DELETED
        if rem.list_id != self.list.id:
            return ELSEWHERE
        return COMPLETED if rem.completed else OPEN

    def create(self, title: str, parent: Item | None) -> Item:
        made = self.r.create(self.list, title, parent_reminder_id=parent.id if parent else None)
        self._raw[made.id] = made
        return Item(made.id, made.title, parent.id if parent else None)

    def rename(self, item: Item, title: str) -> None:
        self.r.update(self._raw[item.id].model_copy(update={"title": title}))

    def complete(self, item: Item) -> None:
        self.r.update(self._raw[item.id].model_copy(update={"completed": True, "completed_date": datetime.now(timezone.utc)}))

    def delete(self, item: Item) -> None:
        self.r.delete(self._raw[item.id])
