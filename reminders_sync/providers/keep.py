"""A Google Keep checklist, through gkeepapi (Keep's Android sync API; unofficial).

Signed in with a Google master token (KEEP_MASTER_TOKEN, from `keep-login`).
Indented Keep items are sub-items. Every change is sent right away, so a
stored link never points at an item Google hasn't seen.
"""

from __future__ import annotations

import hashlib
import logging

import gkeepapi
from gkeepapi import exception as kx
from gkeepapi.node import List, ListItem, NewListItemPlacementValue

from ..model import COMPLETED, DELETED, OPEN, Item, same_name

log = logging.getLogger(__name__)


class KeepAuthError(Exception):
    """Google refused the master token: run `keep-login` again."""


def device_id(email: str) -> str:
    """A stable Android-style id, so Google sees one device, not a new one per restart."""
    return hashlib.sha1(email.casefold().encode()).hexdigest()[:16]


class Keep:
    name = "keep"

    def __init__(self, email: str, master_token: str, list_name: str, keep=None):
        self.email, self.token, self.list_name = email, master_token, list_name
        self.keep = keep or gkeepapi.Keep()
        self.signed_in = keep is not None
        self.list: List | None = None

    # -- Keep --
    def _sync(self) -> None:
        try:
            if not self.signed_in:
                self.keep.authenticate(self.email, self.token, device_id=device_id(self.email))
                self.signed_in = True
            else:
                self.keep.sync()
        except kx.ResyncRequiredException:
            self.keep.sync(resync=True)
        except kx.LoginException as e:
            self.signed_in = False
            raise KeepAuthError(f"Google refused the Keep sign-in ({type(e).__name__})") from None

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
