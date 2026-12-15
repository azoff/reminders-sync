"""One reconcile pass across every provider's copy of the list.

The store keeps the shared list (title + nesting) and each provider's id for
every item. A pass compares that with what each provider shows open now, so
a missed or repeated pass changes nothing:

1. adopt: an unlinked item with the same name and parent as a stored item
   the provider has no copy of becomes that copy (no duplicates when a list
   joins later)
2. stored items:
   - gone from a provider: ask it where the item went. Checked off anywhere
     checks it off everywhere; deleted or moved elsewhere deletes it
     everywhere; a lookup that fails leaves it for the next pass
   - renamed: the first provider (in configured order) with a new title wins
   - no copy in a provider yet: create one there (under its parent's copy)
3. new items: anything still unlinked is added to the store and created in
   every other provider

An optional provider that fails to list its items sits the pass out. An item
closed while it was away is kept as "done" until its copy there is closed too,
so the copy doesn't come back as a new item.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from .model import COMPLETED, DELETED, OPEN, UNKNOWN, Item, Provider, norm

log = logging.getLogger(__name__)


@dataclass
class Result:
    created: int = 0
    renamed: int = 0
    completed: int = 0
    deleted: int = 0
    adopted: int = 0
    skipped: int = 0
    failed: dict = field(default_factory=dict)  # optional provider name -> the exception

    def counts(self) -> dict:
        return {k: v for k, v in vars(self).items() if k != "failed" and v}

    def changed(self) -> bool:
        return any(v for k, v in self.counts().items() if k != "skipped")


def _parents_first(items) -> list[Item]:
    return sorted(items, key=lambda i: i.parent is not None)


def reconcile(providers: list[Provider], store, optional: frozenset[str] = frozenset()) -> Result:
    res = Result()
    cur = {}
    for p in providers:
        try:
            cur[p.name] = {i.id: i for i in p.open_items()}
        except Exception as e:  # noqa: BLE001 - only optional providers may sit out
            if p.name not in optional:
                raise
            res.failed[p.name] = e
    providers = [p for p in providers if p.name in cur]
    by_name = {p.name: p for p in providers}

    # 0. close the copies of items closed while their provider was away
    for uid, outcome in store.done_items():
        for pn, ext in store.links(uid).items():
            if pn not in cur:
                continue
            it = cur[pn].pop(ext, None)
            if it is not None:
                (by_name[pn].complete if outcome == COMPLETED else by_name[pn].delete)(it)
            store.unlink(uid, pn)
        if not store.links(uid):
            store.drop(uid)

    def copy_in(p: Provider, uid: int, title: str, parent_uid: int | None) -> bool:
        parent = None
        if parent_uid is not None:
            parent = cur[p.name].get(store.links(parent_uid).get(p.name, ""))
            if parent is None:
                return False  # its parent has no copy there yet: next pass
        twin = next((i for i in cur[p.name].values()
                     if store.uid_for(p.name, i.id) is None and norm(i.title) == norm(title)
                     and i.parent == (parent.id if parent else None)), None)
        if twin is not None:  # it already has an unlinked copy: adopt it
            store.link(uid, p.name, twin.id)
            return False
        made = p.create(title, parent)
        store.link(uid, p.name, made.id)
        cur[p.name][made.id] = made
        return True

    # 1. adopt
    for p in providers:
        for it in _parents_first(cur[p.name].values()):
            if store.uid_for(p.name, it.id) is not None:
                continue
            parent_uid = store.uid_for(p.name, it.parent) if it.parent else None
            if it.parent and parent_uid is None:
                continue
            for uid, title, parent in store.items():
                if parent == parent_uid and norm(title) == norm(it.title) and p.name not in store.links(uid):
                    store.link(uid, p.name, it.id)
                    res.adopted += 1
                    break

    # 2. stored items
    for uid, title, parent in store.items():
        links = store.links(uid)
        if not links:
            store.drop(uid)
            continue
        present = {pn: cur[pn][ext] for pn, ext in links.items() if pn in cur and ext in cur[pn]}
        missing = [pn for pn in links if pn in by_name and pn not in present]
        if missing:
            states = [by_name[pn].state(links[pn]) for pn in missing]
            if any(s in (UNKNOWN, OPEN) for s in states):
                res.skipped += 1
                continue
            done = COMPLETED in states
            for pn, it in present.items():
                (by_name[pn].complete if done else by_name[pn].delete)(it)
                cur[pn].pop(it.id, None)
            if done:
                res.completed += 1
            else:
                res.deleted += 1
            away = [pn for pn in links if pn not in by_name]
            if away:
                for pn in links:
                    if pn not in away:
                        store.unlink(uid, pn)
                store.set_done(uid, COMPLETED if done else DELETED)
            else:
                store.drop(uid)
            continue
        # (spacing and case differences don't count: same-name copies get adopted)
        new = next((present[p.name].title for p in providers
                    if p.name in present and norm(present[p.name].title) != norm(title)), None)
        if new is not None and new.strip():
            for pn, it in present.items():
                if norm(it.title) != norm(new):
                    by_name[pn].rename(it, new)
            store.set_title(uid, new)
            title = new
            res.renamed += 1
        for p in providers:
            if p.name not in links and copy_in(p, uid, title, parent):
                res.created += 1

    # 3. new items
    for p in providers:
        for it in _parents_first(list(cur[p.name].values())):
            if store.uid_for(p.name, it.id) is not None or not it.title.strip():
                continue
            parent_uid = store.uid_for(p.name, it.parent) if it.parent else None
            if it.parent and parent_uid is None:
                continue
            uid = store.new(it.title, parent_uid)
            store.link(uid, p.name, it.id)
            for q in providers:
                if q is not p:
                    copy_in(q, uid, it.title, parent_uid)
            res.created += 1
    return res
