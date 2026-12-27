from tests.conftest import approval


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and "available" in r.json()["docker"]


def test_run_lifecycle_and_reviews(client):
    r = client.post("/api/runs", json={"name": "demo", "cobol_source": "X", "python_source": "a=1\n"})
    assert r.status_code == 201
    rid = r.json()["id"]
    assert r.json()["status"] == "pending"

    r = client.patch(f"/api/runs/{rid}", json={
        "status": "completed",
        "verification": {"total": 2, "passed": 2},
        "mutation": {"killed": 3, "survived": 1}})
    assert r.status_code == 200
    assert r.json()["verification"] == {"total": 2, "passed": 2}

    r = client.post(f"/api/runs/{rid}/reviews",
                    json=approval(client, rid, reviewer="alice", target="rule:R1"))
    assert r.status_code == 409  # no versioned evidence, so not ready for review
    r = client.post(f"/api/runs/{rid}/reviews",
                    json={"reviewer": "alice", "decision": "needs_changes", "target": "rule:R1"})
    assert r.status_code == 201
    assert len(client.get(f"/api/runs/{rid}/reviews").json()) == 1
    assert len(client.get("/api/runs").json()) == 1
    assert client.get("/api/runs/999").status_code == 404


def test_execute_validation(client):
    assert client.post("/api/execute", json={"language": "java", "source": "x",
                       "test_cases": [{"id": "1"}]}).status_code == 422
    assert client.post("/api/execute", json={"language": "python", "source": "x",
                       "test_cases": []}).status_code == 422
