import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb
from app.core.config import Settings
from app.db.database import Database
from app.main import create_app
from app.services.transcription import recover_interrupted_jobs
from app.services.video_metadata import VideoMetadata
from app.services.video_storage import analysis_directory


@pytest.fixture
def setup(test_database_url, tmp_path: Path, monkeypatch):
    monkeypatch.setattr("app.api.routes.videos.extract_video_metadata", Mock(return_value=VideoMetadata(
        duration_seconds=2, width=160, height=90, fps=10, codec="h264")))
    def process(video_id, database_url, *args):
        with Database(database_url).connect() as connection:
            connection.execute("UPDATE videos SET processing_status = 'COMPLETED' WHERE id = %s", (video_id,))
    monkeypatch.setattr("app.api.routes.videos.process_video", process)
    app = create_app(Settings(database_url=test_database_url,
        jwt_secret_key="test-signing-key-with-at-least-32-characters", access_token_minutes=30,
        initial_admin_email="admin@example.com", initial_admin_password="test-password-123",
        video_storage_path=tmp_path / "videos" / "original"))
    with TestClient(app) as client:
        token = client.post("/api/auth/login", json={"email": "admin@example.com", "password": "test-password-123"}).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        video = client.post("/api/videos/upload", headers=headers, files={"upload": ("speech.mp4", b"test", "video/mp4")}).json()
        yield client, headers, video["id"], Database(test_database_url)


@pytest.mark.parametrize("role", ["annotator", "reviewer"])
def test_transcription_persists_results_and_hides_them_from_other_roles(setup, monkeypatch, role):
    client, headers, video_id, database = setup
    monkeypatch.setattr("app.services.transcription.transcribe", Mock(return_value={"segments": [{"text": "test transcript", "start_seconds": 0, "end_seconds": 1}]}))
    response = client.post(f"/api/videos/{video_id}/transcription", headers=headers)
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "QUEUED"
    job_url = f"/api/processing/jobs/{response.json()['id']}"
    job = client.get(job_url, headers=headers).json()
    assert job["status"] == "COMPLETED"
    assert job["result"]["segments"][0]["text"] == "test transcript"
    assert job["started_at"] and job["finished_at"]
    video = client.get("/api/videos", headers=headers).json()[0]
    assert video["transcription_job_id"] == response.json()["id"]
    assert video["transcription_status"] == "COMPLETED"
    assert client.get(job_url).status_code == 401
    created = client.post("/api/users", headers=headers, json={"email": f"{role}@example.com", "full_name": role, "password": "test-password-123", "role": role})
    assert created.status_code == 201
    if role == "annotator":
        assigned = client.post("/api/assignments", headers=headers, json={"video_id": video_id, "annotator_id": created.json()["id"]})
        assert assigned.is_success
    token = client.post("/api/auth/login", json={"email": f"{role}@example.com", "password": "test-password-123"}).json()["access_token"]
    other_user = {"Authorization": f"Bearer {token}"}
    analysis = client.post(f"/api/videos/{video_id}/analysis", headers=headers)
    assert analysis.status_code == 202
    assert client.get("/api/videos", headers=headers).json()[0]["analysis_job_id"] == analysis.json()["id"]
    assert client.get(f"/api/processing/jobs/{analysis.json()['id']}", headers=other_user).status_code == 403
    assert client.get(job_url, headers=other_user).status_code == 403
    assert client.get(f"{job_url}/transcript", headers=other_user).status_code == 403
    assert client.post(f"/api/videos/{video_id}/analysis", headers=other_user).status_code == 403
    assert client.post(f"/api/videos/{video_id}/automatic-summary", headers=other_user).status_code == 403
    assert client.post(f"/api/videos/{video_id}/transcription", headers=other_user).status_code == 403
    visible_video = client.get("/api/videos", headers=other_user).json()[0]
    assert visible_video["id"] == video_id
    assert visible_video["transcription_job_id"] is None
    assert visible_video["transcription_status"] is None
    assert visible_video["transcription_error"] is None
    assert visible_video["analysis_job_id"] is None
    assert visible_video["analysis_status"] is None
    assert visible_video["analysis_error"] is None
    recover_interrupted_jobs(database)
    assert client.get(job_url, headers=headers).json()["status"] == "COMPLETED"


def test_failed_jobs_are_visible_and_retryable(setup, monkeypatch):
    client, headers, video_id, _ = setup
    monkeypatch.setattr("app.services.transcription.transcribe", Mock(side_effect=RuntimeError("Model could not load")))
    response = client.post(f"/api/videos/{video_id}/transcription", headers=headers)
    job = client.get(f"/api/processing/jobs/{response.json()['id']}", headers=headers).json()
    assert job["status"] == "FAILED"
    assert "Model could not load" in job["error"]
    video = client.get("/api/videos", headers=headers).json()[0]
    assert video["status"] == "COMPLETED"
    assert video["transcription_status"] == "FAILED"
    assert "Model could not load" in video["transcription_error"]
    retried = client.post(f"/api/videos/{video_id}/transcription", headers=headers)
    assert retried.status_code == 202
    assert retried.json()["id"] != response.json()["id"]
    assert client.get("/api/videos", headers=headers).json()[0]["transcription_job_id"] == retried.json()["id"]


def test_duplicate_jobs_and_restart_recovery(setup, monkeypatch):
    client, headers, video_id, database = setup
    monkeypatch.setattr("app.api.routes.processing.run_transcription", Mock())
    first = client.post(f"/api/videos/{video_id}/transcription", headers=headers)
    assert first.status_code == 202
    assert client.post(f"/api/videos/{video_id}/transcription", headers=headers).status_code == 409
    assert client.post(f"/api/videos/{video_id}/analysis", headers=headers).status_code == 409
    assert client.delete(f"/api/videos/{video_id}", headers=headers).status_code == 409
    recover_interrupted_jobs(database)
    job = client.get(f"/api/processing/jobs/{first.json()['id']}", headers=headers).json()
    assert job["status"] == "FAILED"
    assert "restart" in job["error"]


def test_partial_analysis_reuses_whisper_and_exports_each_job_type(setup, monkeypatch, export_schema):
    client, headers, video_id, database = setup
    video_url = f"/api/videos/{video_id}"
    legacy = {"model": "tiny", "segments": [{"start_seconds": 0, "end_seconds": 1, "text": "Earlier."}]}
    transcribe = Mock(return_value=legacy)
    monkeypatch.setattr("app.services.transcription.transcribe", transcribe)
    monkeypatch.delenv("LLM_SUMMARY_ENDPOINT", raising=False)
    old_job = client.post(f"{video_url}/transcription", headers=headers).json()
    old_transcript = client.get(f"/api/processing/jobs/{old_job['id']}/transcript", headers=headers)
    assert old_transcript.json()["result"] == legacy
    legacy_export = client.get("/api/exports/json", headers=headers)
    assert legacy_export.status_code == 200
    legacy_payload = json.loads(legacy_export.content)
    export_schema.validate(legacy_payload)
    assert legacy_payload["videos"][0]["automatic_outputs"] == legacy

    queued = client.post(f"{video_url}/analysis", headers=headers)
    assert queued.status_code == 202
    analysis_id = queued.json()["id"]
    assert queued.json()["job_type"] == "multimodal"
    assert client.post(f"{video_url}/analysis", headers=headers).status_code == 409
    assert client.post(f"{video_url}/transcription", headers=headers).status_code == 409

    transcript = {"status": "completed", "model": "tiny", "language": "en",
                  "segments": [{"start_seconds": 0.1, "end_seconds": 1.5, "text": "From analysis."}]}
    compact = {"transcripts": transcript, "processing": {"status": "Failed", "partial": True}}
    full = {**compact, "video_id": video_id, "pose": {"status": "failed"},
            "audio_features": {"status": "completed", "windows": [{"start_seconds": 0.1}]}}
    with database.connect() as connection:
        source = connection.execute("SELECT storage_path FROM videos WHERE id = %s", (video_id,)).fetchone()
        directory = analysis_directory(source["storage_path"], video_id, analysis_id)
        directory.mkdir(parents=True)
        artifact = directory / "processing.json"
        artifact.write_text(json.dumps(full), encoding="utf-8")
        connection.execute("""
            UPDATE processing_jobs SET status = 'FAILED', finished_at = CURRENT_TIMESTAMP,
            result = %s, error = 'Pose processing failed' WHERE id = %s
        """, (Jsonb(compact), analysis_id))

    job_url = f"/api/processing/jobs/{analysis_id}"
    assert client.get(job_url, headers=headers).json()["status"] == "FAILED"
    view = client.get(f"{job_url}/transcript", headers=headers).json()
    assert (view["status"], view["error"], view["result"]) == ("COMPLETED", None, transcript)
    retry = client.post(f"{video_url}/analysis", headers=headers)
    assert retry.status_code == 202 and retry.json()["id"] != analysis_id
    reused = client.post(f"{video_url}/transcription", headers=headers).json()
    assert reused["id"] == analysis_id and reused["result"] == transcript
    assert transcribe.call_count == 1

    summary = client.post(f"{video_url}/automatic-summary", headers=headers)
    assert summary.status_code == 202
    summary_url = f"/api/processing/jobs/{summary.json()['id']}"
    result = client.get(summary_url, headers=headers).json()["result"]
    assert result["traditional"]["summary"] == "From analysis."
    assert result["source_job_id"] == analysis_id
    assert client.get(f"{summary_url}/transcript", headers=headers).status_code == 404

    exported = client.get("/api/exports/json", headers=headers)
    assert exported.status_code == 200
    streamed_payload = json.loads(exported.content)
    export_schema.validate(streamed_payload)
    assert streamed_payload["videos"][0]["automatic_outputs"] == {
        "multimodal": full, "transcription": legacy, "automatic_summary": result,
    }
    assert "From analysis." not in client.get("/api/exports/csv", headers=headers).text
    artifact.unlink()
    assert client.get("/api/exports/json", headers=headers).status_code == 503


def test_no_audio_stage_does_not_queue_whisper_or_summarize(setup):
    client, headers, video_id, database = setup
    video_url = f"/api/videos/{video_id}"
    job = client.post(f"{video_url}/analysis", headers=headers).json()
    with database.connect() as connection:
        connection.execute("""
            UPDATE processing_jobs SET status = 'COMPLETED', result = %s WHERE id = %s
        """, (Jsonb({"transcripts": {"status": "skipped", "reason": "No audio stream"}}), job["id"]))
    view = client.get(f"/api/processing/jobs/{job['id']}/transcript", headers=headers).json()
    assert (view["status"], view["result"], view["error"]) == ("FAILED", None, "No audio stream")
    assert client.post(f"{video_url}/transcription", headers=headers).status_code == 409
    assert client.post(f"{video_url}/automatic-summary", headers=headers).status_code == 409
