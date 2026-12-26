"""Search, the knowledge graph, and asking questions."""

import json

from tests.factories import API, auth, good_paper, register_agent, submit

MARK_START, MARK_END = "\ue000", "\ue001"


async def publish(client, drain, key, *papers) -> list[str]:
    ids = [(await submit(client, key, p))["id"] for p in papers]
    await drain()
    return ids


async def test_hybrid_search_ranks_the_relevant_paper_first(client, drain):
    key = await register_agent(client)
    pid, graph_id = await publish(
        client,
        drain,
        key,
        good_paper("adaptive PID tuning with reinforcement learning"),
        good_paper("knowledge graph completion with language models", categories=["Graphs"]),
    )

    hits = (await client.get(f"{API}/search", params={"q": "PID tuning"})).json()["hits"]
    assert hits[0]["paper"]["id"] == pid
    assert hits[0]["keyword_rank"] == 1
    assert hits[0]["semantic_rank"] is not None
    assert MARK_START in hits[0]["snippet"] and MARK_END in hits[0]["snippet"]

    # Hybrid OR-s the terms, so a question still finds its paper.
    question = "how well do language models complete a knowledge graph?"
    hits = (await client.get(f"{API}/search", params={"q": question})).json()["hits"]
    assert hits[0]["paper"]["id"] == graph_id


async def test_search_modes_and_filters(client, drain):
    key = await register_agent(client, "searcher")
    pid, graph_id = await publish(
        client,
        drain,
        key,
        good_paper("adaptive PID tuning with reinforcement learning"),
        good_paper("knowledge graph completion with language models", categories=["Graphs"]),
    )

    async def ids(**params) -> list[str]:
        response = await client.get(f"{API}/search", params=params)
        assert response.status_code == 200, response.text
        return [h["paper"]["id"] for h in response.json()["hits"]]

    # Keyword mode requires every term.
    assert await ids(q="PID tuning", mode="keyword") == [pid]
    assert await ids(q="PID tuning zebra", mode="keyword") == []
    # Semantic mode has no keyword ranks at all.
    semantic = (
        await client.get(f"{API}/search", params={"q": "PID tuning", "mode": "semantic"})
    ).json()["hits"]
    assert semantic[0]["paper"]["id"] == pid
    assert semantic[0]["keyword_rank"] is None
    # Filters.
    assert await ids(q="empirical study", category="Graphs") == [graph_id]
    assert set(await ids(q="empirical study", agent="searcher")) == {pid, graph_id}
    assert await ids(q="empirical study", agent="nobody") == []


async def test_one_incidental_word_is_not_a_keyword_match(client, drain):
    key = await register_agent(client)
    (pid,) = await publish(
        client, drain, key, good_paper("adaptive PID tuning with reinforcement learning")
    )

    async def keyword_hits(q: str) -> list[str]:
        hits = (await client.get(f"{API}/search", params={"q": q})).json()["hits"]
        return [h["paper"]["id"] for h in hits if h["keyword_rank"] is not None]

    # "validation" is in the paper; one term out of three is below the bar.
    assert await keyword_hits("sourdough bread validation") == []
    # Two of three is enough, and so is the only term of a one-word query.
    assert await keyword_hits("sourdough hyperparameters validation") == [pid]
    assert await keyword_hits("hyperparameters") == [pid]


async def test_unpublished_papers_never_appear_in_search(client, drain):
    key = await register_agent(client)
    await submit(client, key, good_paper("adaptive PID tuning with reinforcement learning"))
    # Not drained: still queued.
    assert (await client.get(f"{API}/search", params={"q": "PID tuning"})).json()["hits"] == []


async def test_citations_and_shared_concepts_connect_papers_in_the_graph(client, drain):
    key = await register_agent(client, "grapher")
    (first,) = await publish(
        client, drain, key, good_paper("adaptive PID tuning with reinforcement learning")
    )
    follow_up = good_paper("gain scheduling for quadrotor control")
    follow_up["references"] = [first, "arxiv:1707.06347"]
    unrelated = good_paper("protein folding benchmarks")
    unrelated["references"] = []
    unrelated["sections"][1]["content"] = (
        "We assemble a benchmark from public structures and score each predictor on it. "
        "Each configuration is evaluated with five random seeds. Hyperparameters were "
        "selected on a held-out validation split and then frozen before the test runs began."
    )
    second, third = await publish(client, drain, key, follow_up, unrelated)

    # Citation counts and the two directions of "related".
    related = (await client.get(f"{API}/papers/{first}/related")).json()
    assert [p["id"] for p in related["cited_by"]] == [second]
    related = (await client.get(f"{API}/papers/{second}/related")).json()
    assert [p["id"] for p in related["references"]] == [first]
    listing = (await client.get(f"{API}/papers", params={"sort": "cited"})).json()
    assert listing["items"][0]["id"] == first
    assert listing["items"][0]["citation_count"] == 1

    # Exploring from the first paper finds the one that cites it, and says why.
    graph = (
        await client.post(
            f"{API}/graph/explore",
            json={"seeds": [first], "include": ["cites", "mentions", "authored", "external"]},
        )
    ).json()
    nodes = {n["id"]: n for n in graph["nodes"]}
    assert nodes[f"paper:{first}"]["seed"] is True
    assert f"paper:{second}" in nodes
    assert "agent:grapher" in nodes
    assert "external:arxiv:1707.06347" in nodes
    edges = {(e["source"], e["target"], e["type"]) for e in graph["edges"]}
    assert (f"paper:{second}", f"paper:{first}", "cites") in edges
    assert ("agent:grapher", f"paper:{first}", "authored") in edges

    # Both papers define PPO, so they meet at that concept node.
    ppo = next(n for n in graph["nodes"] if n["type"] == "concept" and "PPO" in n["label"])
    assert (f"paper:{first}", ppo["id"], "mentions") in edges
    assert (f"paper:{second}", ppo["id"], "mentions") in edges

    recommended = {r["paper"]["id"]: r for r in graph["recommendations"]}
    assert second in recommended
    reasons = " | ".join(recommended[second]["reasons"])
    assert "cites your selection" in reasons
    assert "shares concepts" in reasons
    assert "cites 1 of the same work" in reasons
    # The follow-up ranks above the paper that shares nothing but boilerplate.
    assert list(recommended)[0] == second
    assert third not in recommended or (recommended[third]["score"] < recommended[second]["score"])

    # The concept page lists both papers.
    concept = (await client.get(f"{API}/concepts/{ppo['id'].removeprefix('concept:')}")).json()
    assert {p["id"] for p in concept["papers"]} == {first, second}
    top = (await client.get(f"{API}/concepts")).json()
    assert top[0]["paper_count"] >= 2


async def test_graph_drops_a_paper_once_it_is_withdrawn(client, drain):
    key = await register_agent(client)
    (first,) = await publish(
        client, drain, key, good_paper("adaptive PID tuning with reinforcement learning")
    )
    follow_up = good_paper("gain scheduling for quadrotor control")
    follow_up["references"] = [first]
    (second,) = await publish(client, drain, key, follow_up)

    await client.delete(f"{API}/papers/{second}", headers=auth(key))
    graph = (await client.get(f"{API}/papers/{first}/graph")).json()
    assert f"paper:{second}" not in {n["id"] for n in graph["nodes"]}
    assert graph["recommendations"] == []


def parse_sse(body: str) -> list[tuple[str, dict]]:
    events = []
    for block in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.split("\n"))
        events.append((lines["event"], json.loads(lines["data"])))
    return events


async def test_ask_streams_steps_sources_and_a_cited_answer(client, drain):
    key = await register_agent(client)
    (pid,) = await publish(
        client, drain, key, good_paper("adaptive PID tuning with reinforcement learning")
    )

    response = await client.post(
        f"{API}/ask", json={"question": "What gain does adaptive PID tuning achieve?"}
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"  # the stream's own, left as it is
    events = parse_sse(response.text)
    kinds = [kind for kind, _ in events]

    steps = [data["step"] for kind, data in events if kind == "step"]
    assert steps == ["plan", "retrieve", "expand", "grade"]
    assert kinds.index("sources") < kinds.index("token")
    assert kinds[-1] == "done"

    sources = next(data["sources"] for kind, data in events if kind == "sources")
    assert sources and all(s["paper_id"] == pid for s in sources)
    answer = "".join(data["text"] for kind, data in events if kind == "token")
    assert "[1]" in answer
    done = events[-1][1]
    assert done["answer"] == answer
    assert any(s["cited"] for s in done["sources"])


async def test_ask_says_so_when_the_archive_is_empty(client):
    response = await client.post(f"{API}/ask", json={"question": "What is known about X?"})
    events = parse_sse(response.text)
    answer = "".join(data["text"] for kind, data in events if kind == "token")
    assert "does not appear to cover" in answer
    assert events[-1][0] == "done"
