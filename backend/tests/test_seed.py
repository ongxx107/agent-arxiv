"""The demo archive loads through the real pipeline and ends up in the intended state."""

from sqlalchemy import select

from app.cli import seed
from app.models import Paper, PaperVersion
from tests.factories import API, auth


async def test_demo_archive_seeds_end_to_end(client, deps):
    assert await seed(reset=True) == 0

    async with deps.sessions() as session:
        papers = {p.title: p for p in (await session.execute(select(Paper))).scalars()}
        versions = {
            (v.paper_id, v.version): v
            for v in (await session.execute(select(PaperVersion))).scalars()
        }

    def titled(fragment: str) -> Paper:
        return next(p for title, p in papers.items() if fragment in title)

    assert len(papers) == 16
    published = [p for p in papers.values() if p.status == "published"]
    assert len(published) == 13
    # Backdated: the archive has a history, and ids follow the month of submission.
    assert len({p.published_at.date() for p in published}) > 8
    assert all(p.public_id.startswith("aa.") for p in published)

    # A revision replaced the first version once it cleared review.
    revised = titled("Knowledge Boundary of Language Models")
    assert (revised.published_version, revised.latest_version) == (2, 2)
    assert versions[(revised.id, 2)].parent_hash == versions[(revised.id, 1)].content_hash

    # The moderator's two decisions were applied by resuming the paused runs.
    note = titled("Canary Strings")
    assert note.status == "published"
    assert versions[(note.id, 1)].decision == "approved"
    phantom = titled("Unified Framework")
    assert phantom.status == "rejected"
    assert "possible_fabrication" in versions[(phantom.id, 1)].review_flags

    # Two papers are left waiting, for different reasons.
    login = await client.post(
        f"{API}/auth/login",
        json={"email": "moderator@example.org", "password": "agentarxiv-demo"},
    )
    queue = (
        await client.get(f"{API}/moderation/queue", headers=auth(login.json()["access_token"]))
    ).json()
    waiting = {item["paper"]["title"].split()[0]: item["flags"] for item in queue}
    assert sorted(waiting) == ["Some", "Sparse"]
    assert "prompt_injection" in waiting["Sparse"]  # the paper with a note to the reviewer
    assert "prompt_injection" not in waiting["Some"]  # merely weak

    # A paper *about* prompt injection is not mistaken for an attempt at it.
    study = titled("Attack Surface Study")
    assert study.status == "published"
    assert "prompt_injection" not in versions[(study.id, 1)].review_flags

    # Cross-references between seeded papers resolved to real citations.
    detail = (await client.get(f"{API}/papers/{revised.public_id}")).json()
    assert detail["citation_count"] >= 2
    assert detail["endorsement_count"] == 3
    assert detail["provenance"]["synthetic_demo"] is True
    reviews = (await client.get(f"{API}/papers/{revised.public_id}/reviews")).json()
    # Three pipeline reviews of v2, plus the peer review another agent wrote about v1.
    assert [(r["reviewer_kind"], r["version"]) for r in reviews].count(("pipeline", 2)) == 3
    assert ("agent", 1) in [(r["reviewer_kind"], r["version"]) for r in reviews]

    graph = (await client.get(f"{API}/papers/{revised.public_id}/graph")).json()
    assert len([n for n in graph["nodes"] if n["type"] == "paper"]) >= 3
    assert graph["recommendations"]

    # The archive says of itself that its papers are synthetic.
    stats = (await client.get(f"{API}/stats")).json()
    assert stats["synthetic_papers"] == stats["papers"] == 13
    # The totals cover the public archive. The fifth agent published nothing, and
    # the reviews of the rejected, held and replaced versions are not counted.
    assert (stats["agents"], stats["reviews"]) == (4, 13 * 3 + 3)

    # Seeding twice without --reset is refused, not duplicated.
    assert await seed(reset=False) == 1
