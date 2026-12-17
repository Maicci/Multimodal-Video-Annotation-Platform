"""Independent checks for submitted version 1.1 study downloads."""

import json
from pathlib import Path
import shutil

import pytest

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures/study-exports"


@pytest.fixture
def validator(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(FIXTURE.parents[2]))
    from scripts import validate_study_exports

    shutil.copytree(FIXTURE, tmp_path, dirs_exist_ok=True)
    return validate_study_exports


def test_pilot_selections_against_vfr_map_and_review_details(validator, tmp_path):
    video = validator.load(tmp_path / "annotations.json")["videos"][0]
    timeline = {"frame_count": 120, "duration": 8,
                "boundaries": [i / 10 for i in range(40)] + [4 + i / 20 for i in range(81)]}
    path = tmp_path / f"{video['id']}.json"
    path.write_text(json.dumps(timeline))
    reviews = tmp_path / "reviews"
    reviews.mkdir()
    for i, person in enumerate(video["human_annotations"]):
        segment = person["segments"][0].copy()
        segment.update(video_id=video["id"], author_id=person["annotator_id"],
                       description=segment.pop("video_description"))
        snapshot = {"video_id": video["id"], "author_id": person["annotator_id"],
                    "author_name": person["annotator_name"], "status": person["status"],
                    "submission_version": person["submission_version"], "segments": [segment],
                    "summary": person["video_summaries"][0]["summary"], "summary_version": 1}
        review = reviews / f"{i}.json"
        review.write_text(json.dumps(snapshot))
    assert validator.validate(tmp_path, approved_only=True, timelines=tmp_path, reviews=reviews) == {
        "videos": 1, "segments": 2, "comparisons": 1,
        "agreement_checked": True, "timelines_checked": True, "reviews_checked": True,
    }
    snapshot["summary"] = "Changed since download"
    review.write_text(json.dumps(snapshot))
    with pytest.raises(validator.Mismatch, match="Review summary"):
        validator.validate(tmp_path, reviews=reviews)
    timeline["boundaries"][60] = 5.01
    path.write_text(json.dumps(timeline))
    with pytest.raises(validator.Mismatch, match="Human frame"):
        validator.validate(tmp_path, timelines=tmp_path)
    timeline["boundaries"][60] = 5
    timeline["boundaries"][18] = 1.85
    path.write_text(json.dumps(timeline))
    with pytest.raises(validator.Mismatch, match="Misaligned transcripts"):
        validator.validate(tmp_path, timelines=tmp_path)


@pytest.mark.parametrize("filename, path, value", [
    ("annotations", "export_version", "1.0"),
    ("annotations", "revision", "current"),
    ("annotations", "videos.0.id", "bad-uuid"),
    ("annotations", "videos.0.human_annotations.0.status", "returned"),
    ("annotations", "videos.0.human_annotations.0.segments.0.end_frame", 121),
    ("annotations", "videos.0.human_annotations.0.segments.0.end_time", 8.5),
    ("annotations", "videos.0.automatic_outputs.multimodal.video_id", "unrelated"),
    ("agreement", "videos", []),
    ("agreement", "videos.0.comparisons.0.submission_version_a", 1),
    ("agreement", "videos.0.comparisons.0.raw_percentage_agreement", 41),
    ("agreement", "videos.0.comparisons.0.cohens_kappa", None),
    ("agreement", "pair_summaries.0.mean_temporal_overlap", 0.123),
])
def test_bad_study_downloads(validator, tmp_path, filename, path, value):
    file = tmp_path / f"{filename}.json"
    data = target = validator.load(file)
    *fields, field = path.split(".")
    for key in fields:
        target = target[int(key) if key.isdigit() else key]
    target[field] = value
    file.write_text(json.dumps(data))
    with pytest.raises(validator.Mismatch):
        validator.validate(tmp_path, approved_only=True)


@pytest.mark.parametrize("fault", ["duplicate", "omitted", "owner"])
def test_csv_reconciliation_is_one_to_one_and_private(validator, tmp_path, fault):
    path = tmp_path / "annotations.csv"
    header, first, second = path.read_text().splitlines()
    if fault == "owner":
        first = first.replace("Pilot annotator A", "Private name")
    path.write_text("\n".join([header, first, {"duplicate": first, "omitted": "", "owner": second}[fault]]))
    with pytest.raises(validator.Mismatch, match="CSV") as error:
        validator.validate(tmp_path)
    assert "Private name" not in str(error.value)


def test_overlaps_count_once_and_undefined_kappa_is_null(validator):
    def interval(a, b):
        return dict(start_frame=a, start_time=a, end_frame=b, end_time=b)

    left = [interval(0, 3), interval(2, 4)]
    right = [interval(0, 4)]
    assert validator.metrics(left, right, 4) == {
        "mean_temporal_overlap": 0.6875, "raw_percentage_agreement": 100, "cohens_kappa": None,
    }


def test_individual_scope_has_no_agreement_pairs(validator, tmp_path):
    annotations, csv = tmp_path / "annotations.json", tmp_path / "annotations.csv"
    data = validator.load(annotations)
    data["videos"][0]["protocol_group"] = "individual"
    annotations.write_text(json.dumps(data))
    csv.write_text(csv.read_text().replace(",shared,", ",individual,"))
    with pytest.raises(validator.Mismatch, match="Extra review or agreement"):
        validator.validate(tmp_path)
    (tmp_path / "agreement.json").write_text(json.dumps({
        "revision": "submitted", "protocol_group": "shared", "videos": [], "pair_summaries": [],
    }))
    assert validator.validate(tmp_path)["comparisons"] == 0


def test_multi_video_bootstrap(validator):
    scores = {(2, "a", "b"): [0.25, 0.75]}
    pair = {"annotation_round": 2, "annotator_a": "a", "annotator_b": "b", "video_count": 2,
            "mean_temporal_overlap": 0.5, "bootstrap_95_ci": [0.25, 0.75]}
    validator.check_summaries(scores, [pair])
    with pytest.raises(validator.Mismatch, match="pair summary"):
        validator.check_summaries(scores, [dict(pair, bootstrap_95_ci=None)])
