import json
import os
import tempfile
import unittest

from reminders_sync.order import sync_order
from reminders_sync.store import Store
from reminders_sync.sync import reconcile
from tests.test_sync import Fake


class Ordered(Fake):
    """A provider that shows its items in an order someone can change."""

    def __init__(self, name, *titles):
        self.seq = []
        self.reorders = 0
        super().__init__(name, *titles)

    def create(self, title, parent):
        it = super().create(title, parent)
        if parent is None:
            self.seq.append(it.id)
        return it

    def order(self):
        return [i for i in self.seq if i in self.items]

    def reorder(self, ids):
        self.reorders += 1
        self.seq = list(ids) + [i for i in self.seq if i not in ids]

    def titles(self):
        return [self.items[i].title for i in self.order()]

    def move(self, title, to):
        i = next(i for i in self.seq if self.items[i].title == title)
        self.seq.remove(i)
        self.seq.insert(len(self.seq) if to == -1 else to, i)


class OrderTest(unittest.TestCase):
    def setUp(self):
        self.store = Store(os.path.join(tempfile.mkdtemp(), "db"))

    def run_pass(self, *ps):
        reconcile(list(ps), self.store)
        return sync_order(list(ps), self.store)

    def test_first_pass_follows_the_first_provider(self):
        a, b = Ordered("a", "milk", "eggs", "bread"), Ordered("b")
        self.run_pass(a, b)
        b.move("bread", 0)  # b got its copies in a's order; then b's order is left alone...
        self.assertEqual(self.run_pass(a, b), 1)  # ...until someone reorders it, which a follows
        self.assertEqual(a.titles(), ["bread", "milk", "eggs"])
        self.assertEqual(b.titles(), ["bread", "milk", "eggs"])

    def test_a_reorder_anywhere_carries_over(self):
        a, b = Ordered("a", "milk", "eggs", "Goodwill"), Ordered("b")
        self.run_pass(a, b)
        a.move("Goodwill", 0)
        self.run_pass(a, b)
        self.assertEqual(b.titles(), ["Goodwill", "milk", "eggs"])
        b.move("Goodwill", -1)
        self.run_pass(a, b)
        self.assertEqual(a.titles(), ["milk", "eggs", "Goodwill"])
        self.assertEqual(self.run_pass(a, b), 0)  # settled: nothing moves again

    def test_new_items_go_to_the_bottom_everywhere(self):
        a, b = Ordered("a", "milk", "eggs"), Ordered("b")
        self.run_pass(a, b)
        b.create("chips", None)
        b.move("chips", 0)  # a list that adds at the top
        self.run_pass(a, b)
        self.assertEqual(a.titles(), ["milk", "eggs", "chips"])
        self.assertEqual(b.titles(), ["milk", "eggs", "chips"])

    def test_providers_without_order_are_left_alone(self):
        a, plain = Ordered("a", "milk", "eggs"), Fake("plain")
        self.run_pass(a, plain)
        self.assertEqual(len(plain.items), 2)
        self.assertEqual(json.loads(self.store.get("order:a")), [1, 2])

    def test_a_failing_reorder_does_not_stop_the_others(self):
        a, b, c = Ordered("a", "milk", "eggs"), Ordered("b"), Ordered("c")
        self.run_pass(a, b, c)
        a.move("eggs", 0)
        b.reorder = lambda ids: (_ for _ in ()).throw(RuntimeError("nope"))
        with self.assertLogs("reminders_sync.order", "WARNING"):
            self.run_pass(a, b, c)
        self.assertEqual(c.titles(), ["eggs", "milk"])

    def test_nested_items_are_not_ordered(self):
        a, b = Ordered("a", "Goodwill"), Ordered("b")
        g = next(iter(a.items.values()))
        a.create("helmet", g)
        self.run_pass(a, b)
        self.assertEqual(b.titles(), ["Goodwill"])


if __name__ == "__main__":
    unittest.main()
