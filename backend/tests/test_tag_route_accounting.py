from datetime import UTC, datetime, timedelta

from conftest import setup_and_login
from test_model_routes import fake_provider


def test_legacy_organizing_route_sends_the_model_recorded_in_usage(make_client):
    client = make_client()
    headers = setup_and_login(client)
    with fake_provider() as (url, calls):
        assert (
            client.put(
                "/api/settings/llm",
                headers=headers,
                json={
                    "base_url": url,
                    "api_key": "synthetic-legacy-secret",
                    "fast_model": "legacy-fast-v1",
                    "strong_model": "legacy-strong-v2",
                },
            ).status_code
            == 200
        )
        doc = client.post(
            "/api/docs", headers=headers, json={"title": "Test labels", "content_md": "A synthesized reference."}
        ).json()
        for route, expected_model in (("legacy:reasoning", "legacy-strong-v2"), ("legacy:fast", "legacy-fast-v1")):
            defaults = client.put("/api/settings/models/defaults", headers=headers, json={"organize": route})
            assert defaults.status_code == 200
            response = client.post(f"/api/docs/{doc['id']}/auto-tag", headers=headers, json={"mode": "merge"})
            assert response.status_code == 200, response.text
            assert calls[-1][0:2] == ("/v1/chat/completions", "Bearer synthetic-legacy-secret")
            assert calls[-1][2]["model"] == expected_model
        assert (
            client.put(
                "/api/settings/models/defaults", headers=headers, json={"organize": "legacy:reasoning"}
            ).status_code
            == 200
        )
        draft = client.post(
            "/api/docs/draft",
            headers=headers,
            json={
                "instruction": "Synthetic organization check",
                "suggest_organization": True,
            },
        )
        assert draft.status_code == 200, draft.text
        assert [request[2]["model"] for request in calls[-2:]] == ["legacy-fast-v1", "legacy-strong-v2"]
        assert draft.json()["organization_suggestion"]["tags"] == ["Suggested"]
        now = datetime.now(UTC)
        usage = client.get(
            "/api/settings/models/usage",
            params={
                "purpose": "organize",
                "since": (now - timedelta(minutes=1)).isoformat(),
                "until": (now + timedelta(minutes=1)).isoformat(),
            },
        ).json()
        assert usage["totals"]["calls"] == 3
        assert usage["totals"]["unknown_cost"] == 3 and usage["costs"] == []
        for row, model in zip(
            reversed(usage["items"]), ("legacy-strong-v2", "legacy-fast-v1", "legacy-strong-v2"), strict=True
        ):
            assert row["configured_model"] == model
            assert row["reported_model"] == model + "-resolved"
            assert row["connection_name"] == "兼容配置"
            assert (row["input_tokens"], row["output_tokens"]) == (120, 30)
