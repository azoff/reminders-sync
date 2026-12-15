import unittest

from reminders_sync.model import COMPLETED, DELETED, OPEN, Item
from reminders_sync.providers.ticktick import TickTick


class FakeAPI(TickTick):
    """TickTick with its HTTP calls answered from memory."""

    def __init__(self):
        super().__init__("unused", "Grocery List")
        self.project_id = "P"
        self.server = {"T1": {"id": "T1", "projectId": "P", "title": "Costco", "status": 0,
                              "items": [{"id": "c1", "title": "Rice", "status": 0}]}}
        self.n = 0

    def _call(self, method, path, body=None):
        if method == "GET" and path == "/project/P/data":
            return {"tasks": list(self.server.values())}
        if method == "GET" and path.startswith("/project/P/task/"):
            return self.server.get(path.rsplit("/", 1)[1])
        if method == "POST" and path.startswith("/task/"):
            task = self.server[path.rsplit("/", 1)[1]]
            items = []
            for c in body.get("items", task.get("items", [])):
                if "id" not in c:
                    self.n += 1
                    c = {**c, "id": f"new{self.n}"}
                items.append(c)
            task.update({k: v for k, v in body.items() if k != "items"}, items=items)
            return dict(task)
        raise AssertionError((method, path, body))


class TickTickTest(unittest.TestCase):
    def test_checklist_items_are_nested_items(self):
        tt = FakeAPI()
        self.assertEqual(tt.open_items(), [Item("T1", "Costco"), Item("T1/c1", "Rice", "T1")])

    def test_create_rename_complete_delete_a_checklist_item(self):
        tt = FakeAPI()
        costco, rice = tt.open_items()
        made = tt.create("Eggs", costco)
        self.assertEqual(made, Item("T1/new1", "Eggs", "T1"))
        self.assertEqual(tt.server["T1"]["kind"], "CHECKLIST")
        tt.rename(made, "Brown eggs")
        tt.complete(rice)
        self.assertEqual(tt.open_items(), [Item("T1", "Costco"), Item("T1/new1", "Brown eggs", "T1")])
        self.assertEqual(tt.state("T1/c1"), COMPLETED)
        tt.delete(made)
        self.assertEqual(tt.state("T1/new1"), DELETED)
        self.assertEqual(tt.state("T1"), OPEN)

class TickTickOrderTest(unittest.TestCase):
    def test_reorder_reuses_the_tasks_sort_slots_and_keeps_checklists(self):
        tt = FakeAPI()
        tt.server["T1"]["sortOrder"] = 10
        tt.server["T2"] = {"id": "T2", "projectId": "P", "title": "Milk", "status": 0, "sortOrder": 20}
        tt.server["T3"] = {"id": "T3", "projectId": "P", "title": "Eggs", "status": 0, "sortOrder": 30}
        tt.open_items()
        self.assertEqual(tt.order(), ["T1", "T2", "T3"])
        tt.reorder(["T2", "T3", "T1"])
        self.assertEqual([t["sortOrder"] for t in (tt.server["T2"], tt.server["T3"], tt.server["T1"])], [10, 20, 30])
        self.assertEqual([c["title"] for c in tt.server["T1"]["items"]], ["Rice"])
        tt.open_items()
        self.assertEqual(tt.order(), ["T2", "T3", "T1"])

    def test_tied_sort_orders_are_spread_out(self):
        tt = FakeAPI()
        tt.server["T2"] = {"id": "T2", "projectId": "P", "title": "Milk", "status": 0}
        tt.open_items()
        tt.reorder(["T2", "T1"])
        self.assertLess(tt.server["T2"]["sortOrder"], tt.server["T1"]["sortOrder"])


if __name__ == "__main__":
    unittest.main()
