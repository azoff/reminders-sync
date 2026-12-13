import html
import json
import unittest

from reminders_sync.model import COMPLETED, DELETED, Item
from reminders_sync.providers.amazon import Amazon


def page(items, complete=False):
    """A list page as amazon.com renders it, reduced to what the provider reads."""
    out = ['<meta name="anti-csrftoken-a2z" content="tok"/>']
    for iid, title in items:
        ext = f"NON_ASIN:L|X{iid}"
        params = html.escape(json.dumps({"listType": "WishList", "itemExternalId": ext}))
        delete = html.escape(json.dumps({"itemId": iid, "itemName": title, "itemExternalId": ext}))
        out.append(f'<li data-id="L" data-itemId="{iid}" data-price="-Infinity" data-reposition-action-params="{params}">'
                   f'<span data-reg-item-delete="{delete}"></span></li>')
    out.append('{&quot;lastEvaluatedKey&quot;:&quot;&quot;,&quot;showMoreUrl&quot;:&quot;/x&quot;}')
    return "".join(out)


class FakeAmazon(Amazon):
    def __init__(self, open_items, done=()):
        super().__init__("session-id=1; a=b", "L")
        self.lists = {"unpurchased": dict(open_items), "purchased": dict(done)}
        self.posts = []

    def _request(self, path, form=None):
        if form is None:
            which = "purchased" if "filter=purchased" in path else "unpurchased"
            return page(self.lists[which].items())
        self.posts.append((path, form))
        if path.endswith("addkeyword"):
            self.lists["unpurchased"][f"N{len(self.posts)}"] = form["keyword"]
        if path.endswith("updatekeyword"):
            iid = next(k for k, v in self._items.items() if v["itemExternalId"] == form["itemExternalId"])
            self.lists["unpurchased"][iid] = form["keyword"]
        if path.endswith("markitemcomplete"):
            self.lists["purchased"][form["itemId"]] = self.lists["unpurchased"].pop(form["itemId"])
        return "{}"


class AmazonTest(unittest.TestCase):
    def test_bracketed_names_nest_under_their_parent(self):
        a = FakeAmazon([("I1", "Costco"), ("I2", "[Costco] Rice"), ("I3", "[Nowhere] Eggs")])
        self.assertEqual(a.open_items(), [Item("I1", "Costco"), Item("I2", "Rice", "I1"), Item("I3", "[Nowhere] Eggs")])
        self.assertEqual(a.csrf, "tok")

    def test_create_nested_and_rename_parent_renames_children(self):
        a = FakeAmazon([("I1", "Costco")])
        costco = a.open_items()[0]
        rice = a.create("Rice", costco)
        self.assertEqual((rice.title, rice.parent), ("Rice", "I1"))
        a.open_items()
        a.rename(costco, "Costco Business")
        self.assertEqual(sorted(a.lists["unpurchased"].values()), ["Costco Business", "[Costco Business] Rice"])

    def test_checked_off_versus_deleted(self):
        a = FakeAmazon([("I1", "Milk")], done=[("I9", "Bread")])
        milk = a.open_items()[0]
        a.complete(milk)
        a.open_items()
        self.assertEqual((a.state("I1"), a.state("I9"), a.state("I5")), (COMPLETED, COMPLETED, DELETED))


if __name__ == "__main__":
    unittest.main()
