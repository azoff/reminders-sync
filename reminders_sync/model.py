"""What every list service (a provider) looks like to the sync."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

# Where an item that left a provider's open list went.
OPEN, COMPLETED, DELETED, ELSEWHERE, UNKNOWN = "open", "completed", "deleted", "elsewhere", "unknown"


@dataclass(frozen=True)
class Item:
    id: str  # the provider's own id
    title: str
    parent: str | None = None  # the provider's id of the item this one nests under


class Provider(Protocol):
    name: str

    def open_items(self) -> list[Item]:
        """Every unchecked item, nested ones included (parents listed too)."""

    def state(self, item_id: str) -> str:
        """For an item missing from open_items(): COMPLETED, DELETED, ELSEWHERE, OPEN or UNKNOWN."""

    def create(self, title: str, parent: Item | None) -> Item: ...

    def rename(self, item: Item, title: str) -> None: ...

    def complete(self, item: Item) -> None: ...

    def delete(self, item: Item) -> None: ...


def norm(title: str) -> str:
    return " ".join(title.split()).casefold()


def same_name(a: str, b: str) -> bool:
    """List names match ignoring case, spaces, punctuation and emoji."""
    def key(s: str) -> str:
        return "".join(c for c in s.casefold() if c.isalnum())
    return key(a) == key(b)
