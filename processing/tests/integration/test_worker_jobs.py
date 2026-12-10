import json
import os
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
import pytest

from backend.app.db.database import Database
from backend.tests.conftest import test_database_url
from processing import worker

pytestmark = pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="requires a PostgreSQL test database")


@pytest.fixture
def worker_db(test_database_url):
    Database(test_database_url).initialize()
    with psycopg.connect(test_database_url, autocommit=True, row_factory=dict_row) as connection:
        yield connection


def insert_job(connection, original, kind="multimodal", status="QUEUED"):
    user_id, video_id, job_id = uuid4(), uuid4(), uuid4()
    connection.execute("""
        INSERT INTO users (id, email, full_name, password_hash) VALUES (%s, %s, 'Test', 'unused')
    """, (user_id, f"{user_id}@example.test"))
    connection.execute("""
        INSERT INTO videos (id, title, original_filename, stored_filename, storage_path, uploader_id,
            upload_time, file_size_bytes, mime_type, processing_status, metadata_extracted, updated_at)
        VALUES (%s, 'fixture', 'clip.mp4', %s, %s, %s, now(), 0, 'video/mp4', 'COMPLETED', true, now())
    """, (video_id, original.name, str(original), user_id))
    connection.execute("""
        INSERT INTO processing_jobs (id, video_id, job_type, status, model) VALUES (%s, %s, %s, %s, 'tiny')
    """, (job_id, video_id, kind, status))
    return job_id


def job_row(connection, job_id):
    return connection.execute("SELECT * FROM processing_jobs WHERE id = %s", (job_id,)).fetchone()


def test_worker_reclaims_its_own_jobs_only_after_previous_session_disconnects(
        worker_db, test_database_url, tmp_path):
    job_id = insert_job(worker_db, tmp_path / "source.mp4")
    other = insert_job(worker_db, tmp_path / "other.mp4", kind="transcription", status="RUNNING")
    with psycopg.connect(test_database_url, autocommit=True, row_factory=dict_row) as previous:
        assert worker.acquire_worker(previous)
        assert worker.claim_job(previous)["id"] == job_id
        assert worker.acquire_worker(worker_db) is False
        assert job_row(worker_db, job_id)["status"] == "RUNNING"
    assert worker.acquire_worker(worker_db)
    assert job_row(worker_db, job_id)["status"] == "QUEUED"
    assert job_row(worker_db, other)["status"] == "RUNNING"
    assert worker.claim_job(worker_db)["id"] == job_id
    assert worker.claim_job(worker_db) is None


def test_worker_keeps_partial_outputs_separate_for_each_video(worker_db, tmp_path, monkeypatch):
    def extract(job, staging, timeout):
        compact = {
            "transcripts": {"status": "completed", "segments": []},
            "processing": {"status": "Failed", "partial": True, "artifacts": {"waveform": "waveform.json"},
                           "errors": ["Face processing failed."]},
        }
        full = {**compact, "video_id": str(job["video_id"]), "pose": {"frames": []}}
        (staging / "processing.json").write_text(json.dumps(full))
        (staging / "waveform.json").write_text("{}")
        return compact

    monkeypatch.setattr(worker, "_extract", extract)
    for name in ("first.mp4", "second.mp4"):
        job_id = insert_job(worker_db, tmp_path / "original" / name)
        job = worker.claim_job(worker_db)
        worker.process_job(worker_db, job, 30)
        saved = job_row(worker_db, job_id)
        assert saved["status"] == "FAILED"
        assert saved["error"] == "Face processing failed."
        assert set(saved["result"]) == {"transcripts", "processing"}
        destination = tmp_path / "analysis" / str(job["video_id"]) / str(job_id)
        assert json.loads((destination / "processing.json").read_text())["video_id"] == str(job["video_id"])
        assert (destination / "waveform.json").is_file()
    assert len(list((tmp_path / "analysis").glob("*/*/processing.json"))) == 2
    assert not (tmp_path / "original" / "artifacts").exists()


def test_worker_marks_missing_inputs_failed_without_leaking_paths(worker_db, tmp_path):
    job_id = insert_job(worker_db, tmp_path / "sensitive.mp4")
    worker.process_job(worker_db, worker.claim_job(worker_db), 30)
    saved = job_row(worker_db, job_id)
    assert saved["status"] == "FAILED"
    assert "missing" in saved["error"] and str(tmp_path) not in saved["error"]
    assert saved["result"] is None
