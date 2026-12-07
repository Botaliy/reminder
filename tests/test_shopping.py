"""The shopping list in the app: «Купленное», suggestions, items sent again from the offline outbox."""

from app.db import CANCELLED, DONE
from tests.conftest import ME, WIFE
from tests.test_shared_lists import shop
from tests.test_web import NOW, run, tma


def test_bought_shows_ticked_items_until_cleared(store, settings):
    lst = shop(store)
    milk = store.add(ME, ME, "молоко", None, NOW - 100, list_id=lst["id"])
    bread = store.add(ME, ME, "хлеб", None, NOW - 100, list_id=lst["id"])
    old = store.add(ME, ME, "сыр", None, NOW - 3 * 86400, list_id=lst["id"])
    gone = store.add(ME, ME, "соль", None, NOW - 100, list_id=lst["id"])
    store.finish(milk.id, DONE, NOW - 60, by=ME)
    store.finish(old.id, DONE, NOW - 2 * 86400, by=ME)  # a trip ago
    store.finish(gone.id, CANCELLED, NOW - 60, by=ME)  # deleted, not bought

    async def scenario(client, ctx):
        data = await (await client.get("/api/tasks", headers=tma(ME))).json()
        assert [t["text"] for t in data["bought"]] == ["молоко"]
        assert [t["text"] for t in data["tasks"]] == ["хлеб"]

        assert (await client.post(f"/api/lists/{lst['id']}/clear", json={}, headers=tma(ME))).status == 200
        data = await (await client.get("/api/tasks", headers=tma(ME))).json()
        assert data["bought"] == []
        # Not someone else's list.
        assert (await client.post(f"/api/lists/{lst['id']}/clear", json={}, headers=tma(WIFE))).status == 404

        # Ticked after clearing: shown; taken back, it's open again.
        ctx.clock.now += 10
        await client.post(f"/api/tasks/{bread.id}/done", json={}, headers=tma(ME))
        data = await (await client.get("/api/tasks", headers=tma(ME))).json()
        assert [t["text"] for t in data["bought"]] == ["хлеб"]
        await client.post(f"/api/tasks/{bread.id}/reopen", json={}, headers=tma(ME))
        data = await (await client.get("/api/tasks", headers=tma(ME))).json()
        assert data["bought"] == [] and [t["text"] for t in data["tasks"]] == ["хлеб"]
    run(store, settings, scenario)


def test_bought_in_a_shared_list(store, settings):
    lst = shop(store)
    store.share_list(lst["id"], ME, WIFE)
    milk = store.add(ME, ME, "молоко", None, NOW - 100, list_id=lst["id"])
    store.finish(milk.id, DONE, NOW - 10, by=WIFE)

    async def scenario(client, _ctx):
        data = await (await client.get("/api/tasks", headers=tma(WIFE))).json()
        assert [t["text"] for t in data["bought"]] == ["молоко"]
    run(store, settings, scenario)


def test_suggestions_by_how_often(store, settings):
    lst = shop(store)
    for text in ["Молоко", "хлеб", "молоко", "сыр", "хлеб", "молоко"]:
        store.add(ME, ME, text, None, NOW - 100, list_id=lst["id"])
    mistake = store.add(ME, ME, "малоко", None, NOW - 100, list_id=lst["id"])
    store.finish(mistake.id, CANCELLED, NOW - 50)
    # A purchase with a deadline is a task, not an item.
    store.add(ME, ME, "подарок", NOW + 86400, NOW - 100, list_id=lst["id"])

    async def scenario(client, ctx):
        data = await (await client.get("/api/tasks", headers=tma(ME))).json()
        # The latest spelling of each, the most frequent first.
        assert data["suggest"][str(lst["id"])] == ["молоко", "хлеб", "сыр"]
    run(store, settings, scenario)


def test_items_sent_again_are_not_added_twice(store, settings):
    lst = shop(store)

    async def scenario(client, ctx):
        body = {"texts": ["молоко", "хлеб"], "key": "abc"}
        first = await client.post(f"/api/lists/{lst['id']}/items", json=body, headers=tma(ME))
        assert first.status == 201
        again = await client.post(f"/api/lists/{lst['id']}/items", json=body, headers=tma(ME))
        assert again.status == 200
        assert [t["id"] for t in (await again.json())["tasks"]] == [t["id"] for t in (await first.json())["tasks"]]
        assert len(store.open_for(ME)) == 2
        # The same key from someone else is theirs.
        store.share_list(lst["id"], ME, WIFE)
        other = await client.post(f"/api/lists/{lst['id']}/items", json=body, headers=tma(WIFE))
        assert other.status == 201
        bad = await client.post(f"/api/lists/{lst['id']}/items", json={"texts": ["x"], "key": 5}, headers=tma(ME))
        assert bad.status == 400
    run(store, settings, scenario)
