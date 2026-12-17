"""Verify stage retries through upload, persisted jobs, worker artifacts and research export."""

import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.services.video_storage import analysis_directory


def test_failed_stage_retry_after_restart_preserves_completed_outputs(
    test_database_url, tmp_path, monkeypatch, export_schema,
):
    repo_root = Path(__file__).resolve().parents[3]
    monkeypatch.syspath_prepend(str(repo_root))
    from processing import extract, worker
    from processing.multimodal_processing import MultimodalProcessingPipeline

    pose = Mock(return_value={
        "provider": "fixture pose", "status": "completed",
        "frames": [{"frame": 0, "timestamp_seconds": 0.0, "landmarks": []}],
    })
    acoustic = Mock(return_value={
        "provider": "fixture acoustic", "status": "completed",
        "windows": [{"start_seconds": 0.0, "end_seconds": 0.5, "features": {"loudness": 0.25}}],
    })
    speech = Mock(return_value={
        "provider": "fixture speech", "status": "completed", "model": "fixture", "language": "en",
        "segments": [{"start_seconds": 0.0, "end_seconds": 0.5, "text": "Retained speech."}],
    })
    face = Mock(side_effect=[
        RuntimeError("face model failed"),
        {"provider": "fixture face", "status": "completed",
         "frames": [{"frame": 0, "timestamp_seconds": 0.0, "blendshapes": []}]},
    ])
    monkeypatch.setattr(MultimodalProcessingPipeline, "_run_pose", pose)
    monkeypatch.setattr(MultimodalProcessingPipeline, "_run_opensmile", acoustic)
    monkeypatch.setattr(MultimodalProcessingPipeline, "_run_whisper", speech)
    monkeypatch.setattr(MultimodalProcessingPipeline, "_run_facial_expressions", face)

    # Keep model doubles in this process while exercising the worker's actual CLI
    # arguments, extractor, FFmpeg tools, artifact publication, and DB transactions.
    run = subprocess.run

    def run_with_fixture_models(command, *args, **kwargs):
        if command[:3] != [sys.executable, "-m", "processing.extract"]:
            return run(command, *args, **kwargs)
        with monkeypatch.context() as invocation:
            invocation.setattr(sys, "argv", command[2:])
            extract.main()
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", run_with_fixture_models)

    def finish_queued_job(client, job_id):
        with client.app.state.database.connect() as connection:
            connection.autocommit = True
            assert worker.acquire_worker(connection)
            job = worker.claim_job(connection)
            assert str(job["id"]) == job_id
            worker.process_job(connection, job, timeout=30)
            return analysis_directory(job["storage_path"], job["video_id"], job_id)

    def exported_analysis(client):
        response = client.get("/api/exports/json", params={"revision": "current"})
        assert response.status_code == 200, response.text
        payload = response.json()
        export_schema.validate(payload)
        return payload["videos"][0]["automatic_outputs"]["multimodal"]

    settings = Settings(
        database_url=test_database_url,
        jwt_secret_key="test-signing-key-with-at-least-32-characters",
        access_token_minutes=30,
        initial_admin_email="retry-admin@example.test", initial_admin_password="test-password-123",
        video_storage_path=tmp_path / "videos" / "original",
    )
    with TestClient(create_app(settings)) as client:
        login = client.post("/api/auth/login", json={
            "email": settings.initial_admin_email, "password": settings.initial_admin_password,
        })
        assert login.status_code == 200, login.text
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        client.headers.update(headers)
        clip = repo_root / "processing/tests/fixtures/benchmark/cfr.mp4"
        with clip.open("rb") as media:
            upload = client.post("/api/videos/upload", files={"upload": (clip.name, media, "video/mp4")})
        assert upload.status_code == 201, upload.text
        video_id = upload.json()["id"]
        first_id = client.get("/api/videos").json()[0]["analysis_job_id"]
        first_dir = finish_queued_job(client, first_id)
        job_url = f"/api/processing/jobs/{first_id}"
        assert client.get(job_url).json()["status"] == "FAILED"
        original = exported_analysis(client)
        assert original["facial_expressions"]["status"] == "failed"
        assert original["transcripts"]["segments"][0]["text"] == "Retained speech."
        original_waveform = (first_dir / "waveform.json").read_bytes()

    with TestClient(create_app(settings), headers=headers) as restarted:
        assert exported_analysis(restarted) == original
        stages = restarted.get("/api/videos").json()[0]["analysis_stages"]
        assert stages["facial_expressions"] == {
            "status": "failed", "reason": "Check the face model and video decoding.", "reused": False,
        }
        assert stages["transcripts"] == {"status": "completed", "reason": None, "reused": False}
        retry = restarted.post(f"/api/videos/{video_id}/analysis")
        assert retry.status_code == 202, retry.text
        retry_id = retry.json()["id"]
        assert retry_id != first_id
        assert retry.json()["retry_of_job_id"] == first_id
        assert restarted.get("/api/videos").json()[0]["analysis_stages"] is None
        assert exported_analysis(restarted) == original
        retry_dir = finish_queued_job(restarted, retry_id)
        assert restarted.get(f"/api/processing/jobs/{retry_id}").json()["status"] == "COMPLETED"
        assert restarted.get(job_url).json()["status"] == "FAILED"
        repaired = exported_analysis(restarted)
        stages = restarted.get("/api/videos").json()[0]["analysis_stages"]
        assert stages["facial_expressions"] == {"status": "completed", "reason": None, "reused": False}
        assert {name for name, stage in stages.items() if stage["reused"]} == {
            "waveform", "pose", "gestures", "audio_features", "transcripts",
        }

    assert repaired["facial_expressions"]["frames"][0]["frame"] == 0
    assert repaired["processing"]["errors"] == []
    for stage in ("waveform", "pose", "gestures", "audio_features", "transcripts"):
        assert original[stage]["status"] == "completed"
        assert repaired[stage] == original[stage]
    assert json.loads((first_dir / "processing.json").read_bytes()) == original
    assert json.loads((retry_dir / "processing.json").read_bytes()) == repaired
    assert (first_dir / "waveform.json").read_bytes() == original_waveform
    assert (retry_dir / "waveform.json").read_bytes() == original_waveform
    pose.assert_called_once()
    acoustic.assert_called_once()
    speech.assert_called_once()
    assert face.call_count == 2
