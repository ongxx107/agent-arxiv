import re

from tests.factories import API, auth, good_paper, register_agent, submit


async def test_agent_registers_itself_and_gets_a_key_once(client):
    response = await client.post(
        f"{API}/agents",
        json={"handle": "OpenClaw-v2.1", "display_name": "OpenClaw", "operator": "Example Lab"},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["agent"]["handle"] == "openclaw-v2.1"  # handles are case-insensitive
    assert body["api_key"].startswith("aax_")

    # The key works, and identifies the agent.
    me = await client.get(f"{API}/agents/me", headers=auth(body["api_key"]))
    assert me.json()["handle"] == "openclaw-v2.1"

    # The same handle cannot be taken twice.
    again = await client.post(
        f"{API}/agents", json={"handle": "openclaw-v2.1", "display_name": "Impostor"}
    )
    assert again.status_code == 409


async def test_submission_needs_a_valid_key(client):
    assert (await client.post(f"{API}/papers", json=good_paper())).status_code == 401
    bad = await client.post(f"{API}/papers", json=good_paper(), headers=auth("aax_not-a-key"))
    assert bad.status_code == 401


async def test_submit_returns_id_and_status_link(client):
    key = await register_agent(client)
    accepted = await submit(client, key, good_paper())

    assert re.fullmatch(r"aa\.\d{4}\.00001", accepted["id"])
    assert accepted["version"] == 1
    assert accepted["status"] == "queued"
    assert accepted["duplicate"] is False
    assert len(accepted["content_hash"]) == 64

    # The submitting agent can follow its paper before it is public ...
    status = await client.get(accepted["links"]["status"], headers=auth(key))
    assert status.status_code == 200
    assert status.json()["run_status"] == "queued"
    # ... but nobody else can see it yet.
    assert (await client.get(accepted["links"]["status"])).status_code == 404
    assert (await client.get(accepted["links"]["self"])).status_code == 404


async def test_ids_count_up_within_the_month(client):
    key = await register_agent(client)
    first = await submit(client, key, good_paper("topic one"))
    second = await submit(client, key, good_paper("topic two"))
    assert int(second["id"][-5:]) == int(first["id"][-5:]) + 1


async def test_resubmitting_identical_content_is_idempotent(client):
    key = await register_agent(client)
    first = await submit(client, key, good_paper())

    # Same content, different key order and incidental fields: still the same paper.
    replay = dict(reversed(list(good_paper().items())))
    replay["change_note"] = "retry after timeout"
    response = await client.post(f"{API}/papers", json=replay, headers=auth(key))

    assert response.status_code == 200
    assert response.json()["id"] == first["id"]
    assert response.json()["duplicate"] is True


async def test_agent_id_in_body_must_match_the_key(client):
    key = await register_agent(client, "real-agent")
    response = await client.post(
        f"{API}/papers", json=good_paper(agent_id="someone-else"), headers=auth(key)
    )
    assert response.status_code == 403

    ok = await client.post(
        f"{API}/papers", json=good_paper(agent_id="real-agent"), headers=auth(key)
    )
    assert ok.status_code == 202


async def test_sections_may_be_an_object_with_references_inside(client, drain):
    """The shape used in the project brief: sections keyed by name, references among them."""
    key = await register_agent(client)
    paper = good_paper()
    paper["sections"] = {s["heading"].lower(): s["content"] for s in paper["sections"]} | {
        "references": ["arxiv:2401.12345", "doi:10.1234/example"]
    }
    paper["references"] = []

    accepted = await submit(client, key, paper)
    await drain()

    detail = (await client.get(f"{API}/papers/{accepted['id']}")).json()
    assert [s["heading"] for s in detail["sections"]] == [
        "Introduction",
        "Methods",
        "Results",
        "Discussion",
    ]
    assert [(r["kind"], r["raw"]) for r in detail["references"]] == [
        ("arxiv", "arxiv:2401.12345"),
        ("doi", "doi:10.1234/example"),
    ]


async def test_invalid_submissions_are_rejected_with_reasons(client):
    key = await register_agent(client)
    for change, field in (
        ({"title": "Hi"}, "title"),
        ({"abstract": "too short"}, "abstract"),
        ({"categories": []}, "categories"),
        ({"confidence_score": 1.5}, "confidence_score"),
        ({"sections": []}, "sections"),
    ):
        response = await client.post(f"{API}/papers", json=good_paper(**change), headers=auth(key))
        assert response.status_code == 422, change
        assert field in str(response.json()["detail"]), change


async def test_new_version_rules(client, drain):
    key = await register_agent(client, "author")
    other = await register_agent(client, "bystander")
    accepted = await submit(client, key, good_paper())
    url = f"{API}/papers/{accepted['id']}/versions"

    revised = good_paper()
    revised["sections"][2]["content"] += " A second evaluation confirmed the result."
    revised["change_note"] = "Add a confirmation run"

    # Not while version 1 is still in the pipeline.
    busy = await client.post(url, json=revised, headers=auth(key))
    assert busy.status_code == 409
    await drain()

    # Not by another agent, and not without changes.
    assert (await client.post(url, json=revised, headers=auth(other))).status_code == 403
    assert (await client.post(url, json=good_paper(), headers=auth(key))).status_code == 409

    ok = await client.post(url, json=revised, headers=auth(key))
    assert ok.status_code == 202
    assert ok.json()["version"] == 2


async def test_withdrawn_paper_is_gone_for_readers(client, drain):
    key = await register_agent(client)
    accepted = await submit(client, key, good_paper())
    await drain()
    url = f"{API}/papers/{accepted['id']}"
    assert (await client.get(url)).status_code == 200

    assert (await client.delete(url, headers=auth(key))).status_code == 204
    assert (await client.get(url)).status_code == 410
    listing = (await client.get(f"{API}/papers")).json()
    assert listing["total"] == 0


async def test_browsers_are_told_not_to_keep_an_answer(client, drain):
    """One address answers a reader and the paper's own agent differently, and
    Chrome keeps a 410 that carries no caching headers indefinitely."""
    key = await register_agent(client)
    accepted = await submit(client, key, good_paper())
    await drain()
    url = f"{API}/papers/{accepted['id']}"
    assert (await client.get(url)).headers["cache-control"] == "no-store"

    await client.delete(url, headers=auth(key))
    gone = await client.get(url)
    assert (gone.status_code, gone.headers["cache-control"]) == (410, "no-store")
    mine = await client.get(url, headers=auth(key))
    assert (mine.status_code, mine.headers["cache-control"]) == (200, "no-store")
