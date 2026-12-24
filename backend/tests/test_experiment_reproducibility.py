"""Experiment records preserve reproducibility metadata and compare read-only."""

from __future__ import annotations


def _payload(name: str, horizon: int, **overrides) -> dict:
    payload = {
        "name": name,
        "notebook": "08_historical_backtesting.ipynb",
        "params": {"max_depth": 4},
        "dataset_version": "evaluated-outcomes-v1",
        "dataset_start": "2024-01-01T00:00:00Z",
        "dataset_end": "2024-12-31T00:00:00Z",
        "feature_config": {"text": "tfidf", "market": ["mom_5d", "vol_20d"]},
        "target_definition": "3d benchmark-adjusted abnormal return",
        "horizon_days": horizon,
        "split_methodology": "chronological 70/15/15 with embargo",
        "embargo_config": {"days": 5, "counted_as": "business days"},
        "sample_sizes": {"train": 100, "test": 20},
        "runtime_environment": {"python": "3.11", "platform": "linux"},
        "protocol_version": "research-validation-v1",
    }
    payload.update(overrides)
    return payload


def test_experiment_snapshot_and_readonly_comparison(seeded_db, client, experiment_headers):
    first = client.post("/api/ml/experiments", json=_payload("exp-a", 3), headers=experiment_headers)
    assert first.status_code == 200, first.text
    first_id = first.json()["id"]
    second = client.post("/api/ml/experiments", json=_payload("exp-b", 5), headers=experiment_headers)
    assert second.status_code == 200, second.text
    second_id = second.json()["id"]

    fetched = client.get(f"/api/ml/experiments/{first_id}")
    assert fetched.status_code == 200
    body = fetched.json()
    assert body["dataset_version"] == "evaluated-outcomes-v1"
    assert body["horizon_days"] == 3
    assert body["embargo_config"]["days"] == 5
    assert body["sample_sizes"]["train"] == 100
    assert body["protocol_version"] == "research-validation-v1"

    listing = client.get("/api/ml/experiments")
    assert listing.status_code == 200
    assert {first_id, second_id} <= {row["id"] for row in listing.json()}

    comparison = client.get(f"/api/ml/experiments/compare?ids={first_id}&ids={second_id}")
    assert comparison.status_code == 200, comparison.text
    compared = comparison.json()
    assert len(compared["experiments"]) == 2
    assert compared["differing_fields"]["horizon_days"] == [3, 5]
    assert compared["differing_fields"]["name"] == ["exp-a", "exp-b"]
    assert "never modified" in compared["note"].lower() or "read-only" in compared["note"].lower()

    # Comparison must not mutate the historical record.
    again = client.get(f"/api/ml/experiments/{first_id}").json()
    assert again["metrics"] == body["metrics"]
    assert again["params"] == body["params"]
    assert again["horizon_days"] == 3


def test_comparison_validation(seeded_db, client, experiment_headers):
    created = client.post("/api/ml/experiments", json=_payload("exp-single", 3), headers=experiment_headers).json()
    one = client.get(f"/api/ml/experiments/compare?ids={created['id']}")
    assert one.status_code == 422

    missing = client.get(f"/api/ml/experiments/compare?ids={created['id']}&ids=does-not-exist")
    assert missing.status_code == 404
