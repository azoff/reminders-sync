import os
import tempfile
import unittest
import urllib.parse

import gkeepapi
import requests
from gkeepapi.node import List

from reminders_sync.model import COMPLETED, DELETED, Item
from gkeepapi import exception as kx

from reminders_sync.providers.keep import Audit, Keep, KeepAuthError, KeepGuardError, allowed, guard


class FakeKeep:
    """gkeepapi.Keep without Google: real list nodes, syncs counted."""

    def __init__(self, *lists):
        self.lists, self.syncs = list(lists), 0

    def all(self):
        return self.lists

    def sync(self, resync=False):
        self.syncs += 1


def grocery(title="Grocery List 🛒", items=()):
    lst = List()
    lst.title = title
    for text in items:
        lst.add(text)
    return lst


class KeepTest(unittest.TestCase):
    def test_reads_the_named_list_with_indented_items(self):
        lst = grocery(items=["Costco"])
        costco = lst.items[0]
        rice = costco.add("Rice")
        done = lst.add("Bread")
        done.checked = True
        k = Keep("a", "t", "grocery list", keep=FakeKeep(grocery("Other", ["Nope"]), lst))
        self.assertEqual(sorted(k.open_items(), key=lambda i: i.title),
                         [Item(costco.id, "Costco"), Item(rice.id, "Rice", costco.id)])

    def test_create_nested_rename_complete_delete(self):
        fake = FakeKeep(grocery(items=["Costco"]))
        k = Keep("a", "t", "Grocery List", keep=fake)
        costco = k.open_items()[0]
        rice = k.create("Rice", costco)
        self.assertEqual(rice.parent, costco.id)
        k.rename(rice, "Brown rice")
        self.assertIn(Item(rice.id, "Brown rice", costco.id), k.open_items())
        k.complete(rice)
        k.delete(costco)
        self.assertEqual(k.open_items(), [])
        self.assertEqual((k.state(rice.id), k.state(costco.id), k.state("gone")), (COMPLETED, DELETED, DELETED))
        self.assertGreaterEqual(fake.syncs, 4)  # every change is sent at once

    def test_reads_keep_once_per_poll_interval(self):
        fake = FakeKeep(grocery(items=["Milk"]))
        k = Keep("a", "t", "Grocery List", keep=fake, poll_seconds=3600)
        k.open_items()
        k.open_items()
        self.assertEqual(fake.syncs, 1)
        k.complete(k.open_items()[0])  # a change is sent at once
        self.assertEqual(fake.syncs, 2)
        k.last_sync -= 3600
        k.open_items()
        self.assertEqual(fake.syncs, 3)

    def test_a_refused_token_is_never_retried(self):
        class Refusing(FakeKeep):
            def sync(self, resync=False):
                self.syncs += 1
                raise kx.LoginException("BadAuthentication")
        fake = Refusing(grocery())
        k = Keep("a", "t", "Grocery List", keep=fake)
        for _ in range(3):
            with self.assertRaises(KeepAuthError):
                k.open_items()
        self.assertEqual(fake.syncs, 1)

    def test_a_missing_list_fails_the_pass(self):
        k = Keep("a", "t", "Grocery List", keep=FakeKeep(grocery("Other")))
        with self.assertRaises(RuntimeError):
            k.open_items()


def auth_form(service, app="com.google.android.keep"):
    return urllib.parse.urlencode({"EncryptedPasswd": "secret", "service": service, "app": app})


class GuardTest(unittest.TestCase):
    def test_only_keeps_requests_pass(self):
        auth, sync = "https://android.clients.google.com/auth", "https://www.googleapis.com/notes/v1/changes"
        keep_scopes = gkeepapi.Keep.OAUTH_SCOPES
        self.assertTrue(allowed("POST", sync, b"{}")[0])
        self.assertTrue(allowed("POST", auth, auth_form(keep_scopes))[0])
        self.assertFalse(allowed("POST", auth, auth_form("oauth2:https://mail.google.com/"))[0])
        self.assertFalse(allowed("POST", auth, auth_form(keep_scopes, app="com.google.android.gm"))[0])
        self.assertFalse(allowed("GET", "https://www.googleapis.com/drive/v3/files", None)[0])
        self.assertNotIn("secret", allowed("POST", auth, auth_form(keep_scopes))[1])

    def test_guard_blocks_and_counts(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "audit.json")
            guard(Audit(path))
            with self.assertRaises(KeepGuardError):
                requests.get("https://gmail.googleapis.com/gmail/v1/users/me/messages")
            self.assertEqual(Audit(path).data["blocked"], {"GET gmail.googleapis.com/gmail/v1/users/me/messages": 1})


if __name__ == "__main__":
    unittest.main()
