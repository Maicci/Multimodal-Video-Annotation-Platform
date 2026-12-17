from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.db.database import Database
from app.main import create_app


@pytest.fixture
def session(test_database_url):
    password = str(uuid4())
    settings = Settings(
        database_url=test_database_url,
        jwt_secret_key=uuid4().hex,
        access_token_minutes=30,
        initial_admin_email="admin@example.com",
        initial_admin_password=password,
    )
    with TestClient(create_app(settings)) as client:
        def sign_in(email):
            login = client.post("/api/auth/login", json={"email": email, "password": password})
            assert login.status_code == 200
            return {"Authorization": f"Bearer {login.json()['access_token']}"}

        yield client, sign_in(settings.initial_admin_email), password, sign_in


def test_instructions_are_private_to_each_role_and_only_admin_can_write(session):
    client, admin, password, sign_in = session
    for role, other in [("annotator", "reviewer"), ("reviewer", "annotator")]:
        path = f"/api/instructions/{role}"
        initial = {"text": "", "version": 0}
        assert client.get(path).status_code == 401
        assert client.put(path, json=initial).status_code == 401
        assert client.get(path, headers=admin).json() == initial
        text = f"Read this first, {role}.\nThen begin."
        saved = client.put(path, headers=admin, json={"text": f" {text} ", "version": 0})
        assert saved.status_code == 200
        assert saved.json() == {"text": text, "version": 1}

        email = f"{role}@example.com"
        created = client.post("/api/users", headers=admin, json={
            "email": email, "full_name": role, "role": role, "password": password,
        })
        assert created.status_code == 201
        reader = sign_in(email)
        assert client.get(path, headers=reader).json() == saved.json()
        assert client.get(f"/api/instructions/{other}", headers=reader).status_code == 403
        for audience in (role, other):
            response = client.put(f"/api/instructions/{audience}", headers=reader, json=saved.json())
            assert response.status_code == 403
        assert client.get(path, headers=admin).json() == saved.json()


def test_instructions_validate_changes_and_survive_restart(session, test_database_url):
    client, admin, _, _ = session
    path = "/api/instructions/annotator"
    text = "a" * 10000
    saved = client.put(path, headers=admin, json={"text": text, "version": 0})
    assert saved.status_code == 200
    Database(test_database_url).initialize()
    assert client.get(path, headers=admin).json() == {"text": text, "version": 1}
    stale = client.put(path, headers=admin, json={"text": "old draft", "version": 0})
    assert stale.status_code == 409
    for invalid in (
        {"version": 1, "text": text + "x"},
        {"version": 1, "text": "invalid\0text"},
        {"version": -1, "text": ""},
        {"version": True, "text": ""},
        {"version": 1, "text": "", "role": "reviewer"},
        {"text": "missing version"},
    ):
        assert client.put(path, headers=admin, json=invalid).status_code == 422
    assert client.get("/api/instructions/administrator", headers=admin).status_code == 422
    assert client.get(path, headers=admin).json() == saved.json()
    cleared = client.put(path, headers=admin, json={"text": "  ", "version": 1})
    assert cleared.status_code == 200
    assert cleared.json() == {"text": "", "version": 2}
