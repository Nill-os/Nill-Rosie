import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import hub
import inbox
import tasks


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(hub.router)
    return TestClient(app)


def test_deleting_a_missing_task_is_a_404(client):
    t = tasks.add("water plants")
    assert client.delete(f"/api/tasks/{t['id']}").json() == {"ok": True}
    r = client.delete(f"/api/tasks/{t['id']}")
    assert r.status_code == 404 and r.json() == {"error": "No such task"}


def test_cancelling_a_missing_reminder_is_a_404(client):
    rid = inbox.add_reminder("stretch", "in 2 hours")["id"]
    assert client.delete(f"/api/reminders/{rid}").json() == {"status": "cancelled", "id": rid}
    r = client.delete(f"/api/reminders/{rid}")
    assert r.status_code == 404 and r.json()["error"].startswith("No waiting reminder has that id")
