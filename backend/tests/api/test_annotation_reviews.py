"""Submission lifecycle, immutable review snapshots, permissions and persistence."""
import csv
import io
import json
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import numpy as np
import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from app.core.config import Settings
from app.db.database import Database
from app.main import create_app
from app.services.video_metadata import VideoMetadata


@pytest.fixture
def workflow(test_database_url, tmp_path, monkeypatch):
    monkeypatch.setattr("app.api.routes.videos.extract_video_metadata", Mock(return_value=VideoMetadata(
        duration_seconds=3, width=160, height=90, fps=10, codec="h264")))

    def process(video_id, database_url, video_path, timeline_path, thumbnails_dir):
        Path(timeline_path).parent.mkdir(parents=True, exist_ok=True)
        np.save(timeline_path, np.arange(0, 3, 0.1))
        with Database(database_url).connect() as connection:
            connection.execute(
                "UPDATE videos SET processing_status = 'COMPLETED', frame_count = 30, is_vfr = false WHERE id = %s",
                (video_id,),
            )

    monkeypatch.setattr("app.api.routes.videos.process_video", process)
    settings = Settings(database_url=test_database_url,
        jwt_secret_key="test-signing-key-with-at-least-32-characters", access_token_minutes=30,
        initial_admin_email="admin@example.com", initial_admin_password="test-password-123",
        video_storage_path=tmp_path / "videos" / "original")
    with TestClient(create_app(settings)) as client:
        def login(email):
            response = client.post("/api/auth/login", json={"email": email, "password": "test-password-123"})
            assert response.status_code == 200
            return {"Authorization": f"Bearer {response.json()['access_token']}"}

        admin = login("admin@example.com")
        users = {}
        for name, role in [("annotator", "annotator"), ("other", "annotator"), ("reviewer", "reviewer")]:
            response = client.post("/api/users", headers=admin, json={"email": f"{name}@example.com",
                "full_name": name, "password": "test-password-123", "role": role})
            assert response.status_code == 201
            users[name] = {"id": response.json()["id"], "headers": login(f"{name}@example.com")}
        video = client.post("/api/videos/upload", headers=admin, files={"upload": ("review.mp4", b"test", "video/mp4")}).json()
        assigned = client.post("/api/assignments", headers=admin, json={"video_id": video["id"], "annotator_id": users["annotator"]["id"]})
        assert assigned.status_code == 200
        yield client, admin, users, f"/api/videos/{video['id']}", settings


def save_work(client, base, headers):
    segment = client.post(f"{base}/segments", headers=headers, json={"title": "Opening", "start_time": 0.1,
        "end_time": 2.5, "description": "Visible action", "audio_description": "Audible speech"})
    assert segment.status_code == 201
    assert client.put(f"{base}/summary", headers=headers, json={"summary": "Whole video", "version": 0}).status_code == 200
    return segment.json()


def test_playback_token_respects_current_video_access_after_role_change(workflow):
    client, admin, users, base, _ = workflow
    reviewer = users["reviewer"]
    issued = client.post(f"{base}/media-token", headers=reviewer["headers"])
    assert issued.status_code == 200
    playback = {"media_token": issued.json()["token"]}
    assert client.get(f"{base}/stream", params=playback).status_code == 200

    changed = client.patch(f"/api/users/{reviewer['id']}/role", headers=admin,
                           json={"role": "annotator"})
    assert changed.status_code == 200
    assert client.get(f"{base}/stream", params=playback).status_code == 403
    assert client.post(f"{base}/media-token", headers=reviewer["headers"]).status_code == 403


def test_return_revise_resubmit_approve_and_restart(workflow):
    client, admin, users, base, settings = workflow
    author = users["annotator"]["headers"]
    reviewer = users["reviewer"]["headers"]
    segment = save_work(client, base, author)
    submitted = client.post(f"{base}/annotation-session/submit", headers=author, json={"expected_version": 0})
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "submitted"
    queue = client.get("/api/reviews", headers=reviewer).json()
    assert len(queue) == 1
    review = f"/api/reviews/{queue[0]['id']}"
    detail = client.get(review, headers=reviewer).json()
    assert detail["segments"][0]["description"] == "Visible action"
    assert detail["summary"] == "Whole video"
    assert detail["can_review"] is True
    assert client.post(f"{review}/return", headers=reviewer, json={"expected_version": 1, "comment": "  "}).status_code == 422
    returned = client.post(f"{review}/return", headers=reviewer, json={"expected_version": 1, "comment": " Describe the sound more precisely. "})
    assert returned.status_code == 200
    assert returned.json()["status"] == "returned"
    assert client.post(f"{review}/approve", headers=reviewer, json={"expected_version": 1}).status_code == 409
    edited = client.put(f"{base}/segments/{segment['id']}", headers=author, json={**segment, "audio_description": "Two people are speaking."})
    assert edited.status_code == 200
    assert client.get(f"{base}/annotation-session", headers=author).json()["status"] == "returned"
    # Reviewers see the previously submitted revision, never the live draft.
    assert client.get(review, headers=reviewer).json()["segments"][0]["audio_description"] == "Audible speech"
    assert client.post(f"{base}/annotation-session/submit", headers=author, json={"expected_version": 2}).status_code == 409
    assert client.post(f"{base}/annotation-session/resubmit", headers=author, json={"expected_version": 2}).status_code == 200
    assert client.get(review, headers=reviewer).json()["segments"][0]["audio_description"] == "Two people are speaking."
    approved = client.post(f"{review}/approve", headers=reviewer, json={"expected_version": 3, "comment": "Looks good."})
    assert approved.status_code == 200
    history = approved.json()["review_history"]
    assert [event["action"] for event in history] == ["submitted", "returned", "resubmitted", "approved"]
    assert [event["version"] for event in history] == [1, 2, 3, 4]
    assert history[1]["comment"] == "Describe the sound more precisely."
    assert history[1]["actor_id"] == users["reviewer"]["id"]
    assert history[0]["actor_id"] == users["annotator"]["id"]
    assert all(event["created_at"] for event in history)

    for name in ("annotator", "reviewer"):
        deletion = client.delete(f"/api/users/{users[name]['id']}", headers=admin)
        assert deletion.status_code == 409
    assert client.get(review, headers=reviewer).json()["review_history"] == history

    # A new application instance runs initialization/migrations against the same
    # stored database. The accepted revision, lock and audit history must survive.
    with TestClient(create_app(settings)) as restarted:
        persisted = restarted.get(review, headers=reviewer).json()
        assert persisted["status"] == "approved"
        assert persisted["review_history"] == history
        assert persisted["summary"] == "Whole video"
        assert persisted["segments"][0]["audio_description"] == "Two people are speaking."
        assert restarted.get("/api/me/assignments", headers=author).json()[0]["status"] == "approved"
        assert restarted.put(f"{base}/summary", headers=author, json={"summary": "Changed", "version": 1}).status_code == 409


@pytest.mark.parametrize("final_state", ["submitted", "approved"])
def test_submitted_and_approved_work_cannot_be_mutated(workflow, final_state):
    client, admin, users, base, _ = workflow
    author = users["annotator"]["headers"]
    reviewer = users["reviewer"]["headers"]
    segment = save_work(client, base, author)
    assert client.post(f"{base}/annotation-session/submit", headers=author, json={"expected_version": 0}).status_code == 200
    review_id = client.get("/api/reviews", headers=reviewer).json()[0]["id"]
    version = 1
    if final_state == "approved":
        assert client.post(f"/api/reviews/{review_id}/approve", headers=reviewer, json={"expected_version": 1}).status_code == 200
        version = 2
    assert client.post(f"{base}/segments", headers=author, json=segment).status_code == 409
    assert client.put(f"{base}/segments/{segment['id']}", headers=author, json=segment).status_code == 409
    assert client.delete(f"{base}/segments/{segment['id']}?version=1", headers=author).status_code == 409
    assert client.put(f"{base}/summary", headers=author, json={"summary": "Changed", "version": 1}).status_code == 409
    assert client.post(f"{base}/annotation-session/complete", headers=author).status_code == 409
    for action in ["submit", "resubmit", "skip"]:
        assert client.post(f"{base}/annotation-session/{action}", headers=author, json={"expected_version": version}).status_code == 409
    assert client.get(f"{base}/segments", headers=author).json()[0] == segment


def test_permissions_validation_and_skip_resume(workflow):
    client, admin, users, base, _ = workflow
    author = users["annotator"]["headers"]
    reviewer = users["reviewer"]["headers"]
    assert client.post(f"{base}/annotation-session/submit", json={"expected_version": 0}).status_code == 401
    for headers in [reviewer, admin, users["other"]["headers"]]:
        assert client.post(f"{base}/annotation-session/submit", headers=headers, json={"expected_version": 0}).status_code == 403
    assert client.post(f"{base}/annotation-session/submit", headers=author, json={"expected_version": 0}).status_code == 422
    assert client.post(f"{base}/annotation-session/resubmit", headers=author, json={"expected_version": 0}).status_code == 409
    skipped = client.post(f"{base}/annotation-session/skip", headers=author, json={"expected_version": 0, "comment": "Need to check the audio later."})
    assert skipped.status_code == 200
    assert client.get("/api/me/assignments", headers=author).json()[0]["status"] == "skipped"
    assert client.post(f"{base}/annotation-session/submit", headers=author, json={"expected_version": 1}).status_code == 409
    segment = save_work(client, base, author)
    assert client.get(f"{base}/annotation-session", headers=author).json()["status"] == "in_progress"
    assert client.post(f"{base}/annotation-session/submit", headers=author, json={"expected_version": 0}).status_code == 409
    assert client.post(f"{base}/annotation-session/submit", headers=author, json={"expected_version": 1}).status_code == 200
    review_id = client.get("/api/reviews", headers=reviewer).json()[0]["id"]
    assert client.get("/api/reviews", headers=author).status_code == 403
    assert client.get(f"/api/reviews/{review_id}", headers=users["other"]["headers"]).status_code == 403
    assert client.post(f"/api/reviews/{review_id}/approve", headers=author, json={"expected_version": 2}).status_code == 403
    assert client.put(f"{base}/segments/{segment['id']}", headers=reviewer, json=segment).status_code == 403
    # Role changes do not allow self-approval of a previously authored submission.
    assert client.patch(f"/api/users/{users['annotator']['id']}/role", headers=admin, json={"role": "reviewer"}).status_code == 200
    assert client.post(f"/api/reviews/{review_id}/approve", headers=author, json={"expected_version": 2}).status_code == 403
    assert client.post(f"/api/reviews/{review_id}/approve", headers=admin, json={"expected_version": 2}).status_code == 200


def test_admin_can_export_annotation_as_json(workflow):
    client, admin, users, base, _ = workflow
    author = users["annotator"]["headers"]
    save_work(client, base, author)
    assert client.post(f"{base}/annotation-session/submit", headers=author,
                       json={"expected_version": 0}).status_code == 200
    review_id = client.get("/api/reviews", headers=admin).json()[0]["id"]
    response = client.get(f"/api/reviews/{review_id}/export/json", headers=admin)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.headers["content-disposition"] == f'attachment; filename="annotation-{review_id}.json"'
    data = response.json()
    assert data["video"]["filename"] == "review.mp4"
    assert data["annotator"]["email"] == "annotator@example.com"
    assert data["annotation"]["summary"] == "Whole video"
    assert data["annotation"]["segments"][0]["title"] == "Opening"


def test_admin_can_export_annotation_as_csv(workflow):
    client, admin, users, base, _ = workflow
    author = users["annotator"]["headers"]
    save_work(client, base, author)
    assert client.post(f"{base}/annotation-session/submit", headers=author,
                       json={"expected_version": 0}).status_code == 200
    review_id = client.get("/api/reviews", headers=admin).json()[0]["id"]
    response = client.get(f"/api/reviews/{review_id}/export/csv", headers=admin)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["content-disposition"] == f'attachment; filename="annotation-{review_id}.csv"'
    assert "review.mp4" in response.text
    assert "annotator@example.com" in response.text
    assert "Opening" in response.text
    assert "Whole video" in response.text


@pytest.mark.parametrize("format", ["json", "csv"])
def test_annotator_cannot_export_annotations(workflow, format):
    client, admin, users, base, _ = workflow
    author = users["annotator"]["headers"]
    save_work(client, base, author)
    assert client.post(f"{base}/annotation-session/submit", headers=author,
                       json={"expected_version": 0}).status_code == 200
    review_id = client.get("/api/reviews", headers=admin).json()[0]["id"]
    assert client.get(f"/api/reviews/{review_id}/export/{format}",
                      headers=author).status_code == 403


def assign_agreement_pair(workflow, protocol_group="shared", peer_round=1):
    client, admin, users, base, settings = workflow
    video_id = base.rsplit("/", 1)[1]
    with Database(settings.database_url).connect() as connection:
        connection.execute("UPDATE videos SET protocol_group = %s WHERE id = %s", (protocol_group, video_id))
    assigned = client.post("/api/assignments", headers=admin, json={
        "video_id": video_id, "annotator_id": users["other"]["id"], "annotation_round": peer_round,
    })
    assert assigned.status_code == 200
    authors = [users["annotator"], users["other"]]
    for author in authors:
        save_work(client, base, author["headers"])
    return video_id, sorted(authors, key=lambda author: author["id"])


@pytest.mark.parametrize("extra_owner_index", [0, 1], ids=["first-author-extra", "second-author-extra"])
def test_shared_agreement_is_reproducible_from_the_submitted_export(workflow, export_schema, extra_owner_index):
    client, admin, users, base, _ = workflow
    video_id, authors = assign_agreement_pair(workflow)
    collection_url = "/api/exports/agreement"
    video_url = f"{collection_url}/{video_id}"
    reviewer = users["reviewer"]["headers"]
    for url in (collection_url, video_url):
        assert client.get(url).status_code == 401
        assert client.get(url, headers=authors[0]["headers"]).status_code == 403

    extra_owner = authors[extra_owner_index]
    extra = client.post(f"{base}/segments", headers=extra_owner["headers"], json={
        "title": "Unmatched ending", "start_time": 2.6, "end_time": 2.8,
        "description": "Raised hand", "audio_description": "Applause",
    })
    assert extra.status_code == 201
    for author in authors:
        before = client.get(video_url, headers=reviewer)
        assert before.status_code == 200
        assert before.json()["comparisons"] == []
        assert client.post(f"{base}/annotation-session/submit", headers=author["headers"],
                           json={"expected_version": 0}).status_code == 200

    queue = client.get("/api/reviews", headers=reviewer).json()
    review_id = next(item["id"] for item in queue if item["author_id"] == extra_owner["id"])
    assert client.post(f"/api/reviews/{review_id}/return", headers=reviewer,
                       json={"expected_version": 1, "comment": "Review the ending."}).status_code == 200
    assert client.delete(f"{base}/segments/{extra.json()['id']}", headers=extra_owner["headers"],
                         params={"version": extra.json()["version"]}).status_code == 204

    payload, _ = download_export(client, reviewer, export_schema, revision="submitted")
    video, = payload["videos"]
    assert video["protocol_group"] == "shared"
    assert video["frame_count"] == 30
    contributor_frames = {}
    for author in video["human_annotations"]:
        contributor_frames[author["annotator_id"]] = [
            set(range(segment["start_frame"], segment["end_frame"])) for segment in author["segments"]
        ]
    assert set(contributor_frames) == {author["id"] for author in authors}
    assert len(contributor_frames[extra_owner["id"]]) == 2
    left, right = (contributor_frames[author["id"]] for author in authors)

    # Each frame in this fixture occupies 100 ms. Set intersections on exported
    # frame numbers give an independent reference for the time-based report.
    def mean_best_match(source, target):
        return sum(max(len(a & b) / len(a | b) for b in target) for a in source) / len(source)

    overlap = (mean_best_match(left, right) + mean_best_match(right, left)) / 2
    covered_a, covered_b = set.union(*left), set.union(*right)
    n = video["frame_count"]
    observed = sum((frame in covered_a) == (frame in covered_b) for frame in range(n)) / n
    expected = (len(covered_a) * len(covered_b) + (n - len(covered_a)) * (n - len(covered_b))) / n**2
    assert overlap == 0.75

    for headers in (reviewer, admin):
        detail = client.get(video_url, headers=headers)
        collection = client.get(collection_url, headers=headers)
        assert detail.status_code == collection.status_code == 200
        group = collection.json()
        assert group["revision"] == "submitted"
        assert group["protocol_group"] == "shared"
        report, = group["videos"]
        assert report["comparisons"] == detail.json()["comparisons"]
        assert report["video_id"] == video_id
        pair, = report["comparisons"]
        assert {pair["annotator_a"], pair["annotator_b"]} == set(contributor_frames)
        assert pair["segment_count_a"] == len(contributor_frames[pair["annotator_a"]])
        assert pair["segment_count_b"] == len(contributor_frames[pair["annotator_b"]])
        assert pair["annotation_round"] == pair["submission_version_a"] == pair["submission_version_b"] == 1
        assert pair["mean_temporal_overlap"] == pytest.approx(overlap, abs=1e-6)
        assert pair["raw_percentage_agreement"] == pytest.approx(observed * 100, abs=1e-6)
        assert pair["cohens_kappa"] == pytest.approx((observed - expected) / (1 - expected), abs=1e-6)
        summary, = group["pair_summaries"]
        assert summary["video_count"] == 1
        assert summary["mean_temporal_overlap"] == pytest.approx(overlap, abs=1e-6)
        assert summary["bootstrap_95_ci"] is None


@pytest.mark.parametrize(("protocol_group", "peer_round"), [("individual", 1), ("shared", 2)])
def test_agreement_excludes_individual_videos_and_cross_round_pairs(workflow, protocol_group, peer_round):
    client, _, users, base, _ = workflow
    video_id, authors = assign_agreement_pair(workflow, protocol_group, peer_round)
    for author in authors:
        assert client.post(f"{base}/annotation-session/submit", headers=author["headers"],
                           json={"expected_version": 0}).status_code == 200
    reviewer = users["reviewer"]["headers"]
    response = client.get(f"/api/exports/agreement/{video_id}", headers=reviewer)
    assert response.status_code == 200
    report = response.json()
    assert report["comparisons"] == []
    collection = client.get("/api/exports/agreement", headers=reviewer)
    assert collection.status_code == 200
    assert collection.json()["pair_summaries"] == []
    if protocol_group == "individual":
        assert report["contributors"] == collection.json()["videos"] == []
    else:
        assert {row["annotation_round"] for row in report["contributors"]} == {1, 2}
        assert [row["video_id"] for row in collection.json()["videos"]] == [video_id]


def download_export(client, headers, export_schema, *, revision=None, **params):
    if revision is not None:
        params["revision"] = revision
    response = client.get("/api/exports/json", headers=headers, params=params)
    assert response.status_code == 200, response.text
    assert "attachment" in response.headers["content-disposition"]
    payload = json.loads(response.content)
    export_schema.validate(payload)

    response = client.get("/api/exports/csv", headers=headers, params=params)
    assert response.status_code == 200, response.text
    return payload, list(csv.DictReader(io.StringIO(response.text)))


def test_current_research_exports_reconcile_with_stored_segments_and_summaries(workflow, export_schema):
    client, admin, users, base, settings = workflow
    video_id = base.rsplit("/", 1)[1]
    author, peer = users["annotator"], users["other"]
    save_work(client, base, author["headers"])
    added = client.post(f"{base}/segments", headers=author["headers"], json={
        "title": "Ending", "start_time": 2.5, "end_time": 2.9,
        "description": "A bow", "audio_description": "Applause",
    })
    assert added.status_code == 201
    assert client.post("/api/assignments", headers=admin, json={
        "video_id": video_id, "annotator_id": peer["id"], "annotation_round": 3,
    }).status_code == 200
    assert client.put(f"{base}/summary", headers=peer["headers"], json={
        "summary": "A summary before any segments",
    }).status_code == 200

    with Database(settings.database_url).connect() as connection:
        stored_segments = connection.execute("""
            SELECT id, author_id, start_frame, end_frame, start_time, end_time, description, audio_description
            FROM segments WHERE video_id = %s ORDER BY start_time
        """, (video_id,)).fetchall()
        stored_summaries = connection.execute("""
            SELECT author_id, summary, version FROM video_summaries WHERE video_id = %s
        """, (video_id,)).fetchall()

    payload, csv_rows = download_export(client, admin, export_schema)
    assert payload["revision"] == "current"
    video, = payload["videos"]
    assert (video["id"], video["source_filename"], video["protocol_group"]) == (video_id, "review.mp4", "individual")
    contributors = {row["annotator_id"]: row for row in video["human_annotations"]}
    assert set(contributors) == {author["id"], peer["id"]}
    for row in stored_summaries:
        contributor = contributors[str(row["author_id"])]
        assert contributor["video_summaries"] == [{"summary": row["summary"], "version": row["version"]}]
        assert contributor["submission_version"] is None
    assert contributors[author["id"]]["annotation_round"] == 1
    assert contributors[peer["id"]]["annotation_round"] == 3
    assert contributors[peer["id"]]["segments"] == []

    segments = contributors[author["id"]]["segments"]
    assert len(segments) == len(csv_rows) == len(stored_segments) == 2
    json_by_id = {segment["id"]: segment for segment in segments}
    csv_by_id = {row["segment_id"]: row for row in csv_rows}
    for stored in stored_segments:
        segment_id = str(stored["id"])
        segment, row = json_by_id[segment_id], csv_by_id[segment_id]
        assert (row["video_id"], row["source_filename"], row["annotator_id"]) == (
            video_id, "review.mp4", str(stored["author_id"]),
        )
        assert (row["protocol_group"], row["annotation_round"], row["submission_version"]) == (
            "individual", "1", "",
        )
        for field in ("start_frame", "end_frame", "start_time", "end_time"):
            assert segment[field] == stored[field]
            assert float(row[field]) == stored[field]
        assert segment["video_description"] == row["video_description"] == stored["description"]
        assert segment["audio_description"] == row["audio_description"] == stored["audio_description"]


def test_reviewer_bulk_exports_follow_submissions_and_hide_private_drafts(workflow, export_schema):
    client, admin, users, base, settings = workflow
    author, reviewer = users["annotator"]["headers"], users["reviewer"]["headers"]
    segment = save_work(client, base, author)
    for fmt in ("json", "csv"):
        path = f"/api/exports/{fmt}"
        assert client.get(path).status_code == 401
        for revision in ("current", "submitted"):
            assert client.get(path, headers=author, params={"revision": revision}).status_code == 403
        assert client.get(path, headers=reviewer, params={"revision": "current"}).status_code == 403

    payload, rows = download_export(client, reviewer, export_schema)
    assert payload["revision"] == "submitted"
    assert payload["videos"][0]["human_annotations"] == []
    assert rows == []
    assert client.post(f"{base}/annotation-session/submit", headers=author,
                       json={"expected_version": 0}).status_code == 200
    review_id = client.get("/api/reviews", headers=reviewer).json()[0]["id"]
    # Older snapshots persisted the summary text without its edit version.
    with Database(settings.database_url).connect() as connection:
        connection.execute("""
            UPDATE annotation_review_events SET snapshot = snapshot - 'summary_version'
            WHERE assignment_id = %s AND version = 1
        """, (review_id,))
    assert client.post(f"/api/reviews/{review_id}/return", headers=reviewer,
                       json={"expected_version": 1, "comment": "Clarify the sound."}).status_code == 200
    edited = client.put(f"{base}/segments/{segment['id']}", headers=author,
                        json={**segment, "audio_description": "Unsubmitted audio description"})
    assert edited.status_code == 200
    assert client.put(f"{base}/summary", headers=author, json={
        "summary": "Unsubmitted summary", "version": 1,
    }).status_code == 200

    for headers in (reviewer, admin):
        payload, rows = download_export(client, headers, export_schema, revision="submitted")
        contributor, = payload["videos"][0]["human_annotations"]
        assert contributor["annotator_id"] == users["annotator"]["id"]
        assert contributor["annotation_round"] == contributor["submission_version"] == 1
        assert contributor["status"] == "returned"
        assert contributor["video_summaries"] == [{"summary": "Whole video", "version": None}]
        submitted_segment, = contributor["segments"]
        row, = rows
        assert (row["annotation_round"], row["submission_version"], row["status"]) == ("1", "1", "returned")
        assert submitted_segment["id"] == row["segment_id"] == segment["id"]
        assert submitted_segment["audio_description"] == row["audio_description"] == "Audible speech"
        assert "Unsubmitted" not in json.dumps([payload, rows])

    payload, rows = download_export(client, admin, export_schema, revision="current")
    contributor, = payload["videos"][0]["human_annotations"]
    assert contributor["video_summaries"] == [{"summary": "Unsubmitted summary", "version": 2}]
    assert rows[0]["audio_description"] == "Unsubmitted audio description"
    assert client.post(f"{base}/annotation-session/resubmit", headers=author,
                       json={"expected_version": 2}).status_code == 200
    payload, rows = download_export(client, reviewer, export_schema)
    contributor, = payload["videos"][0]["human_annotations"]
    assert (contributor["annotation_round"], contributor["submission_version"]) == (1, 3)
    assert contributor["video_summaries"] == [{"summary": "Unsubmitted summary", "version": 2}]
    assert (rows[0]["submission_version"], rows[0]["audio_description"]) == ("3", "Unsubmitted audio description")


def test_bulk_filters_select_matching_videos_contributors_and_automatic_results(workflow, export_schema):
    client, admin, users, shared_base, settings = workflow
    shared, _ = assign_agreement_pair(workflow)
    author, peer = users["annotator"], users["other"]
    reviewer = users["reviewer"]["headers"]
    assert client.post(f"{shared_base}/annotation-session/submit", headers=author["headers"],
                       json={"expected_version": 0}).status_code == 200
    upload = client.post("/api/videos/upload", headers=admin,
                         files={"upload": ("individual.mp4", b"second video", "video/mp4")})
    assert upload.status_code == 201
    individual = upload.json()["id"]
    assert client.post("/api/assignments", headers=admin, json={
        "video_id": individual, "annotator_id": peer["id"],
    }).status_code == 200
    save_work(client, f"/api/videos/{individual}", peer["headers"])

    # Distinct automatic outputs verify that a filter narrows machine data alongside human rows.
    with Database(settings.database_url).connect() as connection:
        for video_id in (shared, individual):
            connection.execute("""
                INSERT INTO processing_jobs (id, video_id, status, model, job_type, result)
                VALUES (%s, %s, 'COMPLETED', 'test-model', 'transcription', %s)
            """, (uuid4(), video_id, Jsonb({"segments": [{"text": video_id}]})))

    cases = [
        ({"video_id": individual}, {(individual, peer["id"])}),
        ({"protocol_group": "shared"}, {(shared, author["id"]), (shared, peer["id"])}),
        ({"annotator_id": author["id"]}, {(shared, author["id"])}),
        ({"status": "in_progress"}, {(shared, peer["id"]), (individual, peer["id"])}),
        ({"video_id": shared, "annotator_id": peer["id"], "protocol_group": "shared",
          "status": "in_progress"}, {(shared, peer["id"])}),
        ({"video_id": individual, "annotator_id": author["id"]}, set()),
    ]
    for filters, expected in cases:
        payload, rows = download_export(client, admin, export_schema, **filters)
        assert {(r["video_id"], r["annotator_id"]) for r in rows} == expected
        assert {(v["id"], a["annotator_id"]) for v in payload["videos"]
                for a in v["human_annotations"]} == expected
        assert {v["id"] for v in payload["videos"]} == {v for v, _ in expected}
        for video in payload["videos"]:
            assert video["automatic_outputs"] == {"segments": [{"text": video["id"]}]}

    options_url = "/api/exports/options"
    admin_options = client.get(options_url, headers=admin)
    reviewer_options = client.get(options_url, headers=reviewer)
    assert admin_options.status_code == reviewer_options.status_code == 200
    assert {row["id"] for row in admin_options.json()["annotators"]} >= {author["id"], peer["id"]}
    assert reviewer_options.json()["annotators"] == [{"id": author["id"], "name": "annotator"}]
    for endpoint in ("options", "json", "csv", "agreement"):
        assert client.get(f"/api/exports/{endpoint}").status_code == 401
        assert client.get(f"/api/exports/{endpoint}", headers=peer["headers"]).status_code == 403
    for filters in ({"annotator_id": peer["id"]}, {"status": "in_progress"}):
        payload, rows = download_export(client, reviewer, export_schema, **filters)
        assert payload["videos"] == rows == []

    # A missing ML artifact on the individual video must not break downloads of the shared video.
    with Database(settings.database_url).connect() as connection:
        connection.execute("""
            INSERT INTO processing_jobs (id, video_id, status, model, job_type, result)
            VALUES (%s, %s, 'FAILED', 'test-model', 'multimodal', %s)
        """, (uuid4(), individual, Jsonb({"processing": {"partial": True}})))
    assert client.get("/api/exports/json", headers=admin, params={"video_id": shared}).status_code == 200
    assert client.get("/api/exports/json", headers=admin, params={"video_id": individual}).status_code == 503


def test_agreement_filters_retain_only_pairs_matching_both_contributors(workflow):
    client, _, users, base, _ = workflow
    video_id, authors = assign_agreement_pair(workflow)
    reviewer = users["reviewer"]["headers"]
    for author in authors:
        assert client.post(f"{base}/annotation-session/submit", headers=author["headers"],
                           json={"expected_version": 0}).status_code == 200
    reviews = client.get("/api/reviews", headers=reviewer).json()
    accepted = next(row for row in reviews if row["author_id"] == authors[0]["id"])
    assert client.post(f"/api/reviews/{accepted['id']}/approve", headers=reviewer,
                       json={"expected_version": 1}).status_code == 200
    url = "/api/exports/agreement"
    shared = client.get(url, headers=reviewer, params={"video_id": video_id, "protocol_group": "shared"})
    assert shared.status_code == 200
    report, = shared.json()["videos"]
    assert len(report["comparisons"]) == len(shared.json()["pair_summaries"]) == 1
    for filters in ({"status": "approved"}, {"annotator_id": authors[0]["id"]}):
        filtered = client.get(url, headers=reviewer, params=filters)
        assert filtered.status_code == 200
        report, = filtered.json()["videos"]
        assert report["comparisons"] == filtered.json()["pair_summaries"] == []
        assert [row["annotator_id"] for row in report["contributors"]] == [authors[0]["id"]]
    for filters in ({"annotator_id": authors[0]["id"], "status": "submitted"}, {"protocol_group": "individual"}):
        excluded = client.get(url, headers=reviewer, params=filters)
        assert excluded.status_code == 200
        assert excluded.json()["videos"] == excluded.json()["pair_summaries"] == []


def test_invalid_research_filters_are_rejected(workflow):
    client, admin, _, _, _ = workflow
    for endpoint in ("json", "csv", "agreement"):
        for name, value in (("video_id", "not-a-uuid"), ("annotator_id", "not-a-uuid"),
                            ("protocol_group", "unassigned"), ("status", "reviewed")):
            response = client.get(f"/api/exports/{endpoint}", headers=admin, params={name: value})
            assert response.status_code == 422, (endpoint, name, response.text)
