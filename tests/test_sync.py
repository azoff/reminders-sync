import itertools
import os
import tempfile
import unittest

from reminders_sync.model import Item, same_name
from reminders_sync.store import Store
from reminders_sync.sync import reconcile

ids = itertools.count(1)


class Fake:
    """A provider: open items, plus where closed ones went."""

    def __init__(self, name, *titles):
        self.name = name
        self.items: dict[str, Item] = {}
        self.where: dict[str, str] = {}
        for t in titles:
            self.create(t, None)

    def open_items(self):
        return list(self.items.values())

    def state(self, item_id):
        return self.where.get(item_id, "unknown")

    def create(self, title, parent):
        it = Item(f"{self.name}{next(ids)}", title, parent.id if parent else None)
        self.items[it.id] = it
        return it

    def rename(self, item, title):
        self.items[item.id] = Item(item.id, title, item.parent)

    def complete(self, item):
        self.close(item, "completed")

    def delete(self, item):
        self.close(item, "deleted")

    def close(self, item, how):
        del self.items[item.id]
        self.where[item.id] = how

    def find(self, title):
        return next(i for i in self.items.values() if i.title == title)

    def titles(self):
        return sorted(i.title for i in self.items.values())

    def tree(self):
        return sorted((self.items[i.parent].title if i.parent else "", i.title) for i in self.items.values())


class SyncTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "s.db"))

    def tearDown(self):
        self.store.db.close()
        self.dir.cleanup()

    def sync(self, *providers):
        return reconcile(list(providers), self.store)

    def test_first_pass_merges_and_adopts_same_names(self):
        a, b = Fake("a", "Milk", "eggs"), Fake("b", "Eggs ", "Bread")
        self.sync(a, b)
        self.assertEqual(a.titles(), ["Bread", "Milk", "eggs"])
        self.assertEqual(b.titles(), ["Bread", "Eggs ", "Milk"])
        self.assertEqual(len(self.store.items()), 3)

    def test_second_pass_changes_nothing(self):
        a, b = Fake("a", "Milk"), Fake("b", "Bread")
        self.sync(a, b)
        self.assertFalse(self.sync(a, b).changed())

    def test_checked_off_anywhere_checks_off_everywhere(self):
        a, b, c = Fake("a", "Milk"), Fake("b"), Fake("c")
        self.sync(a, b, c)
        b.complete(b.find("Milk"))
        res = self.sync(a, b, c)
        self.assertEqual((a.titles(), c.titles(), res.completed), ([], [], 1))
        self.assertEqual(set(a.where.values()) | set(c.where.values()), {"completed"})
        self.assertEqual(self.store.items(), [])

    def test_deleted_or_moved_deletes_everywhere(self):
        a, b = Fake("a", "Milk", "Eggs"), Fake("b")
        self.sync(a, b)
        a.delete(a.find("Milk"))
        a.close(a.find("Eggs"), "elsewhere")
        res = self.sync(a, b)
        self.assertEqual((b.titles(), res.deleted), ([], 2))
        self.assertEqual(set(b.where.values()), {"deleted"})

    def test_a_failing_optional_provider_sits_out(self):
        a, b, c = Fake("a", "Milk"), Fake("b"), Fake("c")
        self.sync(a, b, c)
        c.open_items = lambda: (_ for _ in ()).throw(RuntimeError("down"))
        a.create("Eggs", None)
        res = reconcile([a, b, c], self.store, optional=frozenset({"c"}))
        self.assertEqual((b.titles(), list(res.failed)), (["Eggs", "Milk"], ["c"]))
        with self.assertRaises(RuntimeError):
            reconcile([c, a], self.store)  # a required provider still fails the pass

    def test_closed_while_a_provider_was_away_closes_there_on_return(self):
        a, b, c = Fake("a", "Milk", "Eggs"), Fake("b"), Fake("c")
        self.sync(a, b, c)
        a.complete(a.find("Milk"))
        a.delete(a.find("Eggs"))
        self.sync(a, b)  # c is away
        self.assertEqual((b.titles(), c.titles()), ([], ["Eggs", "Milk"]))
        res = self.sync(a, b, c)
        self.assertEqual((a.titles(), b.titles(), c.titles(), res.created), ([], [], [], 0))
        self.assertEqual(sorted(c.where.values()), ["completed", "deleted"])
        self.assertEqual((self.store.items(), self.store.done_items()), ([], []))

    def test_failed_lookup_waits(self):
        a, b = Fake("a", "Milk"), Fake("b")
        self.sync(a, b)
        del a.items[a.find("Milk").id]  # gone, but state() can't say where
        res = self.sync(a, b)
        self.assertEqual((b.titles(), res.skipped, len(self.store.items())), (["Milk"], 1, 1))

    def test_rename_first_provider_wins_a_tie(self):
        a, b = Fake("a", "Milk"), Fake("b")
        self.sync(a, b)
        b.rename(b.find("Milk"), "Oat milk")
        self.sync(a, b)
        self.assertEqual(a.titles(), ["Oat milk"])
        a.rename(a.find("Oat milk"), "2% milk")
        b.rename(b.find("Oat milk"), "Whole milk")
        self.sync(a, b)
        self.assertEqual((a.titles(), b.titles()), (["2% milk"], ["2% milk"]))

    def test_nesting_is_copied_and_kept(self):
        a, b = Fake("a", "Costco"), Fake("b")
        a.create("Paper towels", a.find("Costco"))
        self.sync(a, b)
        self.assertEqual(b.tree(), [("", "Costco"), ("Costco", "Paper towels")])
        b.create("Rice", b.find("Costco"))
        self.sync(a, b)
        self.assertEqual(a.tree(), [("", "Costco"), ("Costco", "Paper towels"), ("Costco", "Rice")])
        self.assertFalse(self.sync(a, b).changed())

    def test_same_child_name_under_different_parents_stays_separate(self):
        a, b = Fake("a", "Costco", "Safeway"), Fake("b")
        a.create("Milk", a.find("Costco"))
        a.create("Milk", a.find("Safeway"))
        self.sync(a, b)
        self.assertEqual(sorted(p for p, t in b.tree() if t == "Milk"), ["Costco", "Safeway"])

    def test_a_list_that_joins_later_is_adopted_not_duplicated(self):
        a, b = Fake("a", "Milk", "Eggs"), Fake("b")
        self.sync(a, b)
        c = Fake("c", "milk")
        res = self.sync(a, b, c)
        self.assertEqual((c.titles(), res.adopted), (["Eggs", "milk"], 1))
        self.assertEqual(a.titles(), ["Eggs", "Milk"])

    def test_blank_items_are_left_alone(self):
        a, b = Fake("a"), Fake("b", "  ")
        self.sync(a, b)
        self.assertEqual(a.titles(), [])

    def test_same_name(self):
        self.assertTrue(same_name("🍎Grocery List", "grocery list"))
        self.assertFalse(same_name("Groceries", "grocery list"))


if __name__ == "__main__":
    unittest.main()
