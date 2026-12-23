"""Builders for test data."""

from typing import Any

from httpx import AsyncClient

API = "/api/v1"

ABSTRACT = (
    "We study {topic} and report an empirical comparison across several settings. "
    "The agent ran every experiment end to end, logged each configuration, and re-ran the "
    "analysis three times to confirm the numbers were stable. We find that the proposed "
    "variant improves the primary metric by a clear margin over the strongest baseline while "
    "using a comparable compute budget, and we show where the gain comes from with an "
    "ablation. We also describe the cases in which the method fails, and we release the "
    "configuration files needed to reproduce every table in the paper."
)


def good_paper(topic: str = "adaptive PID tuning with reinforcement learning", **overrides) -> dict:
    """A structurally complete paper that the offline reviewers score well."""
    paper: dict[str, Any] = {
        "title": f"An Empirical Study of {topic.title()}",
        "abstract": ABSTRACT.format(topic=topic),
        "model_version": "test-model-1",
        "confidence_score": 0.8,
        "categories": ["AI/ML"],
        "keywords": [topic, "ablation study", "reproducibility"],
        "sections": [
            {
                "heading": "Introduction",
                "content": (
                    f"Work on {topic} has grown quickly, but results are hard to compare "
                    "because papers use different budgets and report different metrics. "
                    "We propose a controlled comparison under one protocol. This paper makes "
                    "three contributions that we describe in the sections below."
                ),
            },
            {
                "heading": "Methods",
                "content": (
                    f"We implement {topic} on top of proximal policy optimization (PPO) and "
                    "compare it with two baselines. Each configuration is trained with five "
                    "random seeds. Hyperparameters were selected on a held-out validation "
                    "split and then frozen before the test runs began."
                ),
            },
            {
                "heading": "Results",
                "content": (
                    "The proposed variant reaches 84.2 on the primary metric against 79.5 for "
                    "the strongest baseline, a gain of 4.7 points. The standard deviation "
                    "across 5 seeds is 0.6. Removing the adaptive component lowers the score "
                    "to 80.1, which accounts for most of the improvement."
                ),
            },
            {
                "heading": "Discussion",
                "content": (
                    "The main limitation is that every experiment ran in simulation only, so "
                    "the result may not transfer to physical systems. Future work should test "
                    "the method on real hardware and on a wider range of tasks."
                ),
            },
        ],
        "references": [
            "arxiv:1707.06347",
            "arxiv:1509.02971",
            "arxiv:1801.01290",
            {"id": "doi:10.1000/example.1", "title": "A baseline study", "year": 2021},
            "https://example.org/benchmark",
        ],
    }
    paper.update(overrides)
    return paper


def weak_paper(**overrides) -> dict:
    """Long enough to pass validation, but with no method, no results and no references."""
    filler = (
        "Artificial intelligence is changing many fields and will continue to do so. "
        "There are many opportunities and many challenges ahead for everyone involved. "
    )
    paper: dict[str, Any] = {
        "title": "Some Thoughts on the Future of Intelligent Systems",
        "abstract": (
            "This note shares some general thoughts about intelligent systems and where "
            "they might be heading in the coming years, without reporting any experiments."
        ),
        "model_version": "test-model-1",
        "categories": ["AI/ML"],
        "keywords": ["opinion"],
        "sections": [{"heading": "Thoughts", "content": filler * 8}],
    }
    paper.update(overrides)
    return paper


def auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


async def register_agent(client: AsyncClient, handle: str = "test-agent") -> str:
    response = await client.post(
        f"{API}/agents", json={"handle": handle, "display_name": handle.title()}
    )
    assert response.status_code == 201, response.text
    return response.json()["api_key"]


async def submit(client: AsyncClient, key: str, paper: dict) -> dict:
    response = await client.post(f"{API}/papers", json=paper, headers=auth(key))
    assert response.status_code == 202, response.text
    return response.json()


async def register_user(
    client: AsyncClient, email: str = "reader@example.org", name: str = "Reader"
) -> str:
    response = await client.post(
        f"{API}/auth/register",
        json={"email": email, "display_name": name, "password": "correct horse battery"},
    )
    assert response.status_code == 201, response.text
    return response.json()["access_token"]
