"""One order for the list's top-level items, everywhere it can be shown.

A provider that can show and change order has order() (its top-level open item
ids, top first) and reorder(ids). The store keeps the shared order and the
order each provider showed last pass. A provider whose order changed since
then, ignoring items added or removed, was reordered by someone: its order
wins (the first such provider, in configured order). Otherwise the shared order
stands, with new items at the bottom. Providers that differ are rearranged.
"""

from __future__ import annotations

import json
import logging

log = logging.getLogger(__name__)


def _within(seq: list, keep: set) -> list:
    return [x for x in seq if x in keep]


def sync_order(providers, store) -> int:
    """Returns how many providers were rearranged."""
    tops = {uid for uid, _, parent in store.items() if parent is None}
    seen = {}
    for p in providers:
        if not hasattr(p, "order"):
            continue
        try:
            ids = p.order()
        except Exception as e:  # noqa: BLE001 - order is a nicety: never stop the sync for it
            log.warning("%s: couldn't read the order: %s", p.name, str(e)[:200])
            continue
        uids = (store.uid_for(p.name, i) for i in ids)
        seen[p] = [u for u in dict.fromkeys(uids) if u in tops]
    if not seen:
        return 0

    shared = _within(json.loads(store.get("order") or "[]"), tops)
    source = None
    for p, seq in seen.items():
        last = store.get(f"order:{p.name}")
        if last is None:
            continue
        common = set(json.loads(last)) & set(seq)
        if _within(seq, common) != _within(json.loads(last), common):
            source = p
            break
    if source is not None:
        log.info("%s was reordered; following it", source.name)
        shared = seen[source] + [u for u in shared if u not in seen[source]]
    for seq in seen.values():  # new items at the bottom; the first time, the first provider's order
        shared += [u for u in seq if u not in shared]

    moved = 0
    for p, seq in seen.items():
        want = _within(shared, set(seq))
        if seq != want:
            try:
                p.reorder([store.links(u)[p.name] for u in want])
                seq = want
                moved += 1
            except Exception as e:  # noqa: BLE001
                log.warning("%s: couldn't reorder: %s", p.name, str(e)[:200])
        store.put(f"order:{p.name}", json.dumps(seq))
    store.put("order", json.dumps(shared))
    return moved
