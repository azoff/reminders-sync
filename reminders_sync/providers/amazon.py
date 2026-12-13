"""Alexa's shopping list, through amazon.com's list pages (no public API).

Signed in with a browser's amazon.com cookies (AMAZON_COOKIES_B64); cookies
Amazon refreshes are kept in memory. No nesting on Amazon: a nested item is "[Parent] Child".
"""

from __future__ import annotations

import html as htmllib
import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from ..model import COMPLETED, DELETED, Item

log = logging.getLogger(__name__)

BASE = "https://www.amazon.com"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
NESTED = re.compile(r"^\[(?P<parent>[^\]]+)\]\s*(?P<title>.+)$")


class AmazonAuthError(Exception):
    """amazon.com sent the sign-in page: copy fresh cookies into the file."""


def parse_items(page: str) -> list[dict]:
    """Items on one list page: itemId, itemExternalId, title."""
    out = []
    for m in re.finditer(r"<li[^>]*data-itemId=\"([A-Z0-9]+)\"[^>]*data-reposition-action-params=\"([^\"]*)\"", page):
        item_id, params = m.group(1), json.loads(htmllib.unescape(m.group(2)))
        title = None
        t = re.search(r"data-reg-item-delete=\"([^\"]*" + item_id + r"[^\"]*)\"", page)
        if t:
            title = json.loads(htmllib.unescape(t.group(1))).get("itemName")
        if title is None:
            t = re.search(r"id=\"itemName_" + item_id + r"\"[^>]*>\s*([^<]*)<", page)
            title = htmllib.unescape(t.group(1)).strip() if t else ""
        out.append({"itemId": item_id, "itemExternalId": params.get("itemExternalId", ""), "title": title})
    return out


def next_page(page: str) -> str | None:
    m = re.search(r"\"lastEvaluatedKey\":\"([^\"]*)\",\"showMoreUrl\":\"([^\"]*)\"", htmllib.unescape(page))
    if not m or not m.group(1):
        return None
    url = re.sub(r"paginationToken=[^&]*", "paginationToken=" + urllib.parse.quote(m.group(1)), m.group(2))
    return url


class Amazon:
    name = "alexa"

    def __init__(self, cookies: str, list_id: str):
        self.jar = dict(p.strip().split("=", 1) for p in cookies.split(";") if "=" in p)
        self.list_id = list_id
        self.csrf: str | None = None
        self._items: dict[str, dict] = {}  # itemId -> parsed item, from the last read
        self._done: set[str] | None = None  # checked-off itemIds, read once per pass

    # -- HTTP --
    def _request(self, path: str, form: dict | None = None) -> str:
        headers = {"Cookie": "; ".join(f"{k}={v}" for k, v in self.jar.items()), "User-Agent": UA,
                   "Accept-Language": "en-US,en;q=0.9"}
        data = None
        if form is not None:
            data = urllib.parse.urlencode(form).encode()
            headers.update({
                "Content-Type": "application/x-www-form-urlencoded", "X-Requested-With": "XMLHttpRequest",
                "Origin": BASE, "Referer": f"{BASE}/hz/wishlist/ls/{self.list_id}",
                "Accept": "application/json, text/javascript, */*; q=0.01",
                "anti-csrftoken-a2z": self.csrf or "",
            })
        req = urllib.request.Request(BASE + path, data=data, headers=headers)
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read().decode("utf-8", "replace")
            final = resp.geturl()
            updates = {}
            for h in resp.headers.get_all("Set-Cookie") or []:
                k, _, rest = h.partition("=")
                v = rest.split(";", 1)[0]
                if v and v != '""' and "deleted" not in v.lower():
                    updates[k.strip()] = v
        self.jar.update(updates)
        if "/ap/signin" in final or ("/ap/signin" in body[:20000] and "itemName_" not in body):
            raise AmazonAuthError("amazon.com wants a sign-in")
        return body

    def _read(self, which: str = "unpurchased") -> list[dict]:
        """Open items ("unpurchased") or checked-off ones ("purchased")."""
        page = self._request(f"/hz/wishlist/ls/{self.list_id}?filter={which}&sort=date-added")
        m = re.search(r"<meta name=\"anti-csrftoken-a2z\" content=\"([^\"]+)\"", page)
        if m:
            self.csrf = m.group(1)
        items = parse_items(page)
        url, pages = next_page(page), 1
        while url and pages < 20:
            more = self._request(url)
            items += parse_items(more)
            url, pages = next_page(more), pages + 1
        return items

    def _sid(self) -> str:
        return self.jar.get("session-id", "")

    # -- Provider --
    def open_items(self) -> list[Item]:
        self._done = None
        raw = self._read()
        self._items = {r["itemId"]: r for r in raw}
        top = {r["title"].strip().casefold(): r["itemId"] for r in raw if not NESTED.match(r["title"])}
        out = []
        for r in raw:
            m = NESTED.match(r["title"])
            parent = top.get(m.group("parent").strip().casefold()) if m else None
            out.append(Item(r["itemId"], m.group("title").strip() if parent else r["title"], parent))
        return out

    def state(self, item_id: str) -> str:
        if self._done is None:
            self._done = {r["itemId"] for r in self._read("purchased")}
        return COMPLETED if item_id in self._done else DELETED

    def _full_title(self, title: str, parent: Item | None) -> str:
        return f"[{parent.title}] {title}" if parent else title

    def create(self, title: str, parent: Item | None) -> Item:
        full = self._full_title(title, parent)
        before = set(self._items)
        self._request("/hz/wishlist/addkeyword", {
            "listExternalId": self.list_id, "listType": "WishList", "vendorId": "desktop.aw.keyword.add",
            "isYourSavesView": "", "ref": "list_d_wl_kw_add", "keyword": full,
        })
        for _ in range(3):
            fresh = [r for r in self._read() if r["itemId"] not in before and r["title"] == full]
            if fresh:
                self._items[fresh[0]["itemId"]] = fresh[0]
                return Item(fresh[0]["itemId"], title, parent.id if parent else None)
            time.sleep(2)
        raise RuntimeError("Amazon didn't show the added item")

    def delete(self, item: Item) -> None:
        r = self._items[item.id]
        self._request("/hz/wishlist/removeitem", {
            "sid": self._sid(), "listExternalId": self.list_id, "itemTitle": r["title"],
            "itemExternalId": r["itemExternalId"], "itemId": item.id, "listType": "WishList",
            "sort": "date-added", "filter": "unpurchased",
        })
        self._items.pop(item.id, None)

    def complete(self, item: Item) -> None:
        r = self._items[item.id]
        self._request("/hz/wishlist/markitemcomplete", {
            "itemId": item.id, "itemExternalId": r["itemExternalId"],
            "listExternalId": self.list_id, "isComplete": "false",  # its state now: the request toggles it
        })
        self._items.pop(item.id, None)

    def _set_title(self, item_id: str, full: str) -> None:
        r = self._items[item_id]
        self._request("/hz/wishlist/updatekeyword", {
            "sid": self._sid(), "listExternalId": self.list_id, "itemExternalId": r["itemExternalId"],
            "vendorId": "wishlist.ul.desktop.edit.keyword.retail", "ref": "list_wl_ul_d_edt_kw", "keyword": full,
        })
        r["title"] = full

    def rename(self, item: Item, title: str) -> None:
        if item.parent is not None:
            parent = self._items.get(item.parent, {}).get("title", "")
            self._set_title(item.id, f"[{parent}] {title}" if parent else title)
            return
        old = self._items[item.id]["title"]
        self._set_title(item.id, title)
        for r in list(self._items.values()):  # children carry the parent's name
            m = NESTED.match(r["title"])
            if m and m.group("parent").strip().casefold() == old.strip().casefold():
                self._set_title(r["itemId"], f"[{title}] {m.group('title').strip()}")
