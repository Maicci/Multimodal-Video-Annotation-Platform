from __future__ import annotations

import hashlib
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from pathlib import Path
from typing import cast
from unittest.mock import Mock
from uuid import uuid4

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response

from app.core.config import Settings
from app.main import create_app
from app.repositories.video_repository import complete_video_processing
from app.services.video_metadata import VideoMetadata, VideoMetadataError

ADMIN_EMAIL = "video-admin@example.com"
ADMIN_PASSWORD = "initial-admin-password-123"
VIDEO_BYTES = b"unchanged video bytes"


@pytest.fixture
def client(test_database_url: str, tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(
        Settings(
            database_url=test_database_url,
            jwt_secret_key="test-signing-key-with-at-least-32-characters",
            access_token_minutes=30,
            initial_admin_email=ADMIN_EMAIL,
            initial_admin_password=ADMIN_PASSWORD,
            video_storage_path=tmp_path / "storage" / "videos" / "original",
            max_video_size_bytes=64,
        )
    )
    with TestClient(app) as test_client:
        yield test_client


def _token(client: TestClient) -> str:
    response = client.post(
        "/api/auth/login",
        json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD},
    )
    assert response.status_code == 200
    return response.json()["access_token"]


def _app(client: TestClient) -> FastAPI:
    return cast(FastAPI, client.app)


def _upload(
    client: TestClient,
    token: str,
    filename: str = "sample.mp4",
    content: bytes = VIDEO_BYTES,
    title: str | None = None,
) -> Response:
    return client.post(
        "/api/videos/upload",
        headers={"Authorization": f"Bearer {token}"},
        files={"upload": (filename, content, "video/mp4")},
        data={"title": title} if title is not None else None,
    )


def _video_row(client: TestClient, video_id: str) -> dict:
    connection = _app(client).state.database.connect()
    try:
        return connection.execute(
            "SELECT * FROM videos WHERE id = %s", (video_id,)
        ).fetchone()
    finally:
        connection.close()


def _metadata() -> VideoMetadata:
    return VideoMetadata(
        duration_seconds=12.5,
        width=1920,
        height=1080,
        fps=29.97,
        codec="h264",
    )


def _metadata_for_existing_file(path: Path) -> VideoMetadata:
    assert path.is_file()
    return _metadata()


def _patch_upload_dependencies(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.api.routes.videos.extract_video_metadata",
        Mock(side_effect=_metadata_for_existing_file),
    )
    monkeypatch.setattr("app.api.routes.videos.process_video", Mock())


def test_upload_requires_authentication(client: TestClient) -> None:
    response = client.post(
        "/api/videos/upload",
        files={"upload": ("sample.mp4", VIDEO_BYTES, "video/mp4")},
    )
    assert response.status_code == 401


@pytest.mark.parametrize("filename", ["sample.mp4", "sample.MOV"])
def test_upload_video_persists_bytes_metadata_and_uploader(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    filename: str,
) -> None:
    queued = Mock()
    monkeypatch.setattr(
        "app.api.routes.videos.extract_video_metadata",
        Mock(side_effect=_metadata_for_existing_file),
    )
    monkeypatch.setattr("app.api.routes.videos.process_video", queued)
    token = _token(client)

    response = _upload(client, token, filename)

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["filename"] == filename
    assert body["status"] == "QUEUED"
    assert body["duration"] == 12.5
    connection = _app(client).state.database.connect()
    try:
        row = connection.execute(
            "SELECT * FROM videos WHERE id = %s", (body["id"],)
        ).fetchone()
        user = connection.execute(
            "SELECT id FROM users WHERE email = %s", (ADMIN_EMAIL,)
        ).fetchone()
    finally:
        connection.close()

    assert row["uploader_id"] == user["id"]
    assert row["original_filename"] == filename
    assert row["duration_seconds"] == 12.5
    assert row["width"] == 1920
    assert row["height"] == 1080
    assert row["fps"] == 29.97
    assert row["codec"] == "h264"
    assert row["processing_status"] == "QUEUED"
    assert row["content_hash"] == hashlib.sha256(VIDEO_BYTES).hexdigest()
    stored_path = Path(row["storage_path"])
    assert stored_path.read_bytes() == VIDEO_BYTES
    queued.assert_called_once()
    args = queued.call_args.args
    assert args[0] == body["id"]
    assert args[1] == _app(client).state.settings.database_url
    assert args[2] == stored_path
    assert args[3] == stored_path.parent.parent / "timelines" / f"{stored_path.stem}.npy"
    assert args[4] == stored_path.parent.parent / "thumbnails" / stored_path.stem


def test_upload_uses_given_title(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_upload_dependencies(monkeypatch)
    response = _upload(client, _token(client), title="  Kitchen scene 1  ")

    assert response.status_code == 201, response.text
    row = _video_row(client, response.json()["id"])
    assert row["title"] == "Kitchen scene 1"
    assert row["original_filename"] == "sample.mp4"


def test_admin_sets_study_group_on_upload_and_changes_existing_video(client, monkeypatch):
    _patch_upload_dependencies(monkeypatch)
    headers = {"Authorization": f"Bearer {_token(client)}"}
    response = client.post("/api/videos/upload", headers=headers,
        files={"upload": ("shared.mp4", VIDEO_BYTES, "video/mp4")}, data={"protocol_group": "shared"})
    assert response.status_code == 201
    video_id = response.json()["id"]
    assert client.get("/api/videos", headers=headers).json()[0]["protocol_group"] == "shared"
    path = f"/api/videos/{video_id}/protocol-group"
    assert client.patch(path, json={"protocol_group": "individual"}).status_code == 401
    reviewer = {"email": "study-reviewer@example.com", "password": "test-reviewer-password"}
    assert client.post("/api/users", headers=headers, json={
        **reviewer, "full_name": "Study reviewer", "role": "reviewer",
    }).status_code == 201
    reviewer_token = client.post("/api/auth/login", json=reviewer).json()["access_token"]
    assert client.patch(path, headers={"Authorization": f"Bearer {reviewer_token}"},
                        json={"protocol_group": "individual"}).status_code == 403
    assert client.patch(path, headers=headers, json={"protocol_group": "unknown"}).status_code == 422
    assert client.patch(path, headers=headers, json={"protocol_group": "individual"}).status_code == 204
    assert _video_row(client, video_id)["protocol_group"] == "individual"


def test_upload_title_defaults_to_filename(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_upload_dependencies(monkeypatch)
    token = _token(client)

    no_title = _upload(client, token, filename="a.mp4", content=b"video a")
    blank_title = _upload(client, token, filename="b.mp4", content=b"video b", title="   ")

    assert _video_row(client, no_title.json()["id"])["title"] == "a.mp4"
    assert _video_row(client, blank_title.json()["id"])["title"] == "b.mp4"


def test_rejects_title_over_120_characters(client: TestClient) -> None:
    response = _upload(client, _token(client), title="x" * 121)

    assert response.status_code == 422
    assert list(_app(client).state.settings.video_storage_path.glob("*")) == []


def test_rejects_unsupported_file_type(client: TestClient) -> None:
    response = _upload(client, _token(client), "notes.txt")
    assert response.status_code == 415
    assert response.json() == {"error": "Unsupported video format"}


def test_rejects_upload_over_configured_size(client: TestClient) -> None:
    response = _upload(client, _token(client), content=b"x" * 65)
    assert response.status_code == 413
    assert response.json() == {"error": "File too large"}
    assert list(_app(client).state.settings.video_storage_path.glob("*")) == []


def test_duplicate_content_does_not_replace_original(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_upload_dependencies(monkeypatch)
    token = _token(client)
    first = _upload(client, token, content=b"first upload")
    assert first.status_code == 201
    row = _video_row(client, first.json()["id"])
    first_path = Path(row["storage_path"])

    duplicate = _upload(client, token, content=b"first upload")

    assert duplicate.status_code == 409
    assert duplicate.json()["action_required"] is True
    assert duplicate.json()["video_id"] == first.json()["id"]
    assert first_path.read_bytes() == b"first upload"
    assert len(list(first_path.parent.iterdir())) == 1


def test_same_content_under_another_filename_is_rejected(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_upload_dependencies(monkeypatch)
    token = _token(client)
    first = _upload(client, token, filename="original.mp4", content=b"same bytes")
    renamed = _upload(client, token, filename="renamed.mp4", content=b"same bytes")

    assert first.status_code == 201
    assert renamed.status_code == 409
    assert renamed.json()["video_id"] == first.json()["id"]


def test_same_name_needs_a_decision_and_never_replaces_the_original(client, monkeypatch):
    _patch_upload_dependencies(monkeypatch)
    token = _token(client)
    original = _upload(client, token)
    existing_id = original.json()["id"]
    conflict = _upload(client, token, content=b"new bytes")
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "filename_conflict"
    assert conflict.json()["video_id"] == existing_id
    directory = _app(client).state.settings.video_storage_path
    assert len(list(directory.iterdir())) == 1

    def decide(action, content=b"new bytes"):
        return client.post(
            "/api/videos/upload",
            headers={"Authorization": f"Bearer {token}"},
            files={"upload": ("sample.mp4", content, "video/mp4")},
            data={"filename_action": action, "title": "Second recording", "protocol_group": "shared"},
        )

    assert decide("replace").status_code == 422
    assert decide("keep_both", VIDEO_BYTES).status_code == 409
    second = decide("keep_both")
    assert second.status_code == 201
    assert second.json()["id"] != existing_id
    saved = _video_row(client, second.json()["id"])
    assert saved["title"] == "Second recording"
    assert saved["protocol_group"] == "shared"
    assert saved["original_filename"] == "sample.mp4"
    assert Path(saved["storage_path"]).read_bytes() == b"new bytes"
    assert Path(_video_row(client, existing_id)["storage_path"]).read_bytes() == VIDEO_BYTES
    assert len(list(directory.iterdir())) == 2


def test_concurrent_uploads_with_the_same_name_require_a_decision(client, monkeypatch):
    _patch_upload_dependencies(monkeypatch)
    token = _token(client)
    ready = Barrier(2)

    def upload(content):
        ready.wait(timeout=5)
        return _upload(client, token, content=content)

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = sorted(pool.map(upload, [b"first", b"second"]), key=lambda item: item.status_code)
    assert [r.status_code for r in responses] == [201, 409]
    assert responses[1].json()["video_id"] == responses[0].json()["id"]
    assert len(list(_app(client).state.settings.video_storage_path.iterdir())) == 1


def test_metadata_failure_returns_500_and_removes_file(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.api.routes.videos.extract_video_metadata",
        Mock(side_effect=VideoMetadataError("ffprobe failed")),
    )
    response = _upload(client, _token(client))

    assert response.status_code == 500
    assert response.json() == {"error": "Metadata extraction failed"}
    assert list(_app(client).state.settings.video_storage_path.glob("*")) == []


def test_storage_failure_returns_500(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.api.routes.videos.store_video",
        Mock(side_effect=OSError("disk unavailable")),
    )
    response = _upload(client, _token(client))

    assert response.status_code == 500
    assert response.json() == {"error": "Storage failure"}


def test_database_failure_returns_500_and_removes_file(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "app.api.routes.videos.extract_video_metadata",
        Mock(side_effect=_metadata_for_existing_file),
    )
    monkeypatch.setattr(
        "app.api.routes.videos.create_video",
        Mock(side_effect=psycopg.OperationalError("database unavailable")),
    )
    response = _upload(client, _token(client))

    assert response.status_code == 500
    assert response.json() == {"error": "Database failure"}
    assert list(_app(client).state.settings.video_storage_path.glob("*")) == []


def test_concurrent_identical_uploads_create_one_video(client, monkeypatch):
    monkeypatch.setattr("app.api.routes.videos.extract_video_metadata", _metadata_for_existing_file)
    monkeypatch.setattr("app.api.routes.videos.process_video", Mock())
    token = _token(client)
    ready = Barrier(2)

    def upload(content):
        ready.wait(timeout=5)
        return _upload(client, token, content=content)

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = sorted(
            pool.map(upload, [b"same bytes", b"same bytes"]),
            key=lambda response: response.status_code,
        )
    created, duplicate = responses
    assert [created.status_code, duplicate.status_code] == [201, 409]
    assert duplicate.json()["video_id"] == created.json()["id"]
    assert len(list(_app(client).state.settings.video_storage_path.iterdir())) == 1


def test_existing_jobs_survive_job_type_migration(client, monkeypatch):
    """Recreate the pre-worker jobs schema in this test's disposable database."""
    _patch_upload_dependencies(monkeypatch)
    video_id = _upload(client, _token(client)).json()["id"]
    database = _app(client).state.database
    with database.connect() as connection:
        connection.execute("ALTER TABLE processing_jobs DROP COLUMN job_type")
        connection.execute("""
            CREATE UNIQUE INDEX one_active_transcription ON processing_jobs(video_id)
            WHERE status IN ('QUEUED', 'RUNNING')
        """)
        for model in ("tiny", "automatic-summary"):
            connection.execute("""
                INSERT INTO processing_jobs (id, video_id, model, status, result)
                VALUES (%s, %s, %s, 'COMPLETED', '{"existing": true}')
            """, (uuid4(), video_id, model))

    database.initialize()
    database.initialize()
    with database.connect() as connection:
        rows = connection.execute("SELECT model, job_type, result FROM processing_jobs").fetchall()
    assert {row["model"]: row["job_type"] for row in rows} == {
        "tiny": "transcription", "automatic-summary": "automatic_summary",
    }
    assert all(row["result"] == {"existing": True} for row in rows)


def test_delete_preserves_source_while_media_is_in_use(client, monkeypatch):
    _patch_upload_dependencies(monkeypatch)
    token = _token(client)
    video_id = _upload(client, token).json()["id"]
    database = _app(client).state.database
    with database.connect() as connection:
        connection.execute("UPDATE videos SET processing_status = 'RUNNING' WHERE id = %s", (video_id,))
    response = client.delete(f"/api/videos/{video_id}", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 409
    assert Path(_video_row(client, video_id)["storage_path"]).read_bytes() == VIDEO_BYTES


def test_readiness_rolls_back_if_the_queue_write_fails(client, monkeypatch):
    _patch_upload_dependencies(monkeypatch)
    video_id = _upload(client, _token(client)).json()["id"]
    database = _app(client).state.database
    with database.connect() as connection:
        connection.execute("UPDATE videos SET processing_status = 'RUNNING' WHERE id = %s", (video_id,))
    monkeypatch.setattr("app.repositories.video_repository.enqueue_analysis",
                        Mock(side_effect=psycopg.OperationalError("queue unavailable")))
    with pytest.raises(psycopg.OperationalError, match="queue unavailable"):
        complete_video_processing(database.connect(), video_id)
    assert _video_row(client, video_id)["processing_status"] == "RUNNING"
