import io
import unittest
import urllib.error
from unittest import mock

from reminders_sync.model import COMPLETED, DELETED, Item
from reminders_sync.providers import gtasks
from reminders_sync.providers.gtasks import GoogleTasks, NotFound, TasksAuthError


class FakeTasks(GoogleTasks):
    """The Tasks API in memory: one default list renamed to the grocery list."""

    def __init__(self):
        super().__init__("cid", "secret", "refresh", "grocery list")
        self.tasks, self.n = {}, 0

    def _request(self, method, path, body=None, query=None):
        if path == "/users/@me/lists":
            return {"items": [{"id": "L0", "title": "Work"}, {"id": "L1", "title": "Grocery List 🛒"}]}
        parts = path.split("/")
        self.calls.append((method, parts[2]))
        if method == "GET" and len(parts) == 4:
            return {"items": list(self.tasks.values())}
        if method == "POST":
            self.n += 1
            t = {"id": f"t{self.n}", "title": body["title"], "status": "needsAction", **({"parent": query["parent"]} if query else {})}
            self.tasks[t["id"]] = t
            return t
        t = self.tasks.get(parts[4])
        if t is None:
            raise NotFound(path)
        if method == "GET":
            return t
        if method == "PATCH":
            t.update(body)
            return t
        if method == "DELETE":
            del self.tasks[parts[4]]
            return {}

    calls = []


class GoogleTasksTest(unittest.TestCase):
    def test_reads_open_tasks_of_the_named_list(self):
        g = FakeTasks()
        costco = g.create("Costco", None)
        rice = g.create("Rice", costco)
        g.complete(g.create("Bread", None))
        self.assertEqual(g.open_items(), [Item(costco.id, "Costco"), Item(rice.id, "Rice", costco.id)])
        self.assertEqual(g.list_id, "L1")

    def test_rename_complete_delete_and_where_items_went(self):
        g = FakeTasks()
        milk, eggs = g.create("Milk", None), g.create("Eggs", None)
        g.rename(milk, "Oat milk")
        g.complete(milk)
        g.delete(eggs)
        g.delete(eggs)  # already gone: fine
        self.assertEqual((g.open_items(), g.state(milk.id), g.state(eggs.id)), ([], COMPLETED, DELETED))

    def test_a_refused_refresh_token_is_an_auth_error(self):
        g = GoogleTasks("cid", "secret", "refresh", "Grocery List")
        err = urllib.error.HTTPError(gtasks.TOKEN_URL, 400, "Bad Request", {}, io.BytesIO(b'{"error": "invalid_grant"}'))
        with mock.patch.object(gtasks, "_post_form", side_effect=err):
            with self.assertRaisesRegex(TasksAuthError, "invalid_grant"):
                g.open_items()

    def test_the_approval_link_asks_for_tasks_only_with_pkce(self):
        url = gtasks.authorize_url("cid", "st", "v" * 50)
        self.assertIn("scope=https%3A%2F%2Fwww.googleapis.com%2Fauth%2Ftasks&", url)
        self.assertIn("code_challenge_method=S256", url)
        self.assertIn("access_type=offline", url)


if __name__ == "__main__":
    unittest.main()
