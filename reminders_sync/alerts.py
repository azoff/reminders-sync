"""Tells you when a list stops syncing and when it's back: one message each, not one per pass.

Messages go to NOTICE_URL (e.g. imessage-server's /notice, which shows them as
a text from "Server notices"). Unset: the log only.
"""

from __future__ import annotations

import json
import logging
import urllib.request

log = logging.getLogger(__name__)

NAMES = {"icloud": "Apple Reminders", "ticktick": "TickTick", "alexa": "Alexa", "keep": "Google Keep", "tasks": "Google Tasks",
         "pass": "The grocery sync"}


class Alerts:
    def __init__(self, url: str, token: str, store):
        self.url, self.token, self.store = url, token, store

    def down(self, key: str, why: str) -> None:
        if self.store.get(f"down:{key}"):
            return
        self.store.put(f"down:{key}", why)
        self.send(f"{NAMES.get(key, key)} stopped syncing: {why}")

    def up(self, key: str) -> None:
        if not self.store.get(f"down:{key}"):
            return
        self.store.put(f"down:{key}", "")
        self.send(f"{NAMES.get(key, key)} is syncing again.")

    def send(self, text: str) -> None:
        text = f"Grocery sync: {text}"
        log.info("notice: %s", text)
        if not self.url:
            return
        req = urllib.request.Request(self.url, data=json.dumps({"text": text}).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "X-Notice-Token": self.token})
        try:
            urllib.request.urlopen(req, timeout=15).close()
        except Exception as e:  # noqa: BLE001 - a lost notice must never stop the sync
            log.warning("couldn't send the notice: %s", e)
