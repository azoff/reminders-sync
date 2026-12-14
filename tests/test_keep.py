import unittest

from gkeepapi.node import List

from reminders_sync.model import COMPLETED, DELETED, Item
from reminders_sync.providers.keep import Keep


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

    def test_a_missing_list_fails_the_pass(self):
        k = Keep("a", "t", "Grocery List", keep=FakeKeep(grocery("Other")))
        with self.assertRaises(RuntimeError):
            k.open_items()


if __name__ == "__main__":
    unittest.main()
