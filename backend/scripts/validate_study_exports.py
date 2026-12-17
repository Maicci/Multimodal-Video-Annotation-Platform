"""Reconcile local, submitted research downloads independently of application code."""

import argparse
import csv
import json
import math
import sys
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import datetime
from itertools import combinations
from pathlib import Path
from random import Random
from statistics import fmean

from jsonschema import Draft202012Validator

SCHEMA = Path(__file__).resolve().parents[2] / "shared/schemas/annotation-export.schema.json"
COLUMNS = (
    "video_id source_filename annotator_id annotator_name segment_id segment_title "
    "start_frame end_frame start_time end_time video_description audio_description "
    "protocol_group annotation_round submission_version status"
).split()


class Mismatch(ValueError):
    """Only print diagnostics constructed from trusted labels and row positions."""


def check(condition, message):
    if not condition:
        raise Mismatch(message)


def finite(value):
    number = float(value)
    check(math.isfinite(number), "Nonfinite number in JSON")
    return number


def load(path):
    check(path.is_file() and path.stat().st_size <= 128 * 1024**2, "Missing JSON or over 128 MiB")
    with path.open(encoding="utf-8-sig") as file:
        return json.load(file, parse_float=finite, parse_constant=finite)


def index(records, *keys):
    check(isinstance(records, list), "Expected an array of records")
    result = {tuple(row[k] for k in keys): row for row in records}
    check(len(result) == len(records), "Duplicate record identifier")
    return result


def check_csv(path, expected):
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.reader(file, strict=True)
        check(next(reader, None) == COLUMNS, "Unexpected CSV header")
        for number, row in enumerate(reader, 2):
            check(len(row) == len(COLUMNS), f"Invalid CSV width at record {number}")
            values = expected.pop(row[4], None)
            check(values is not None, f"Extra or duplicate CSV segment at record {number}")
            for key, actual, value in zip(COLUMNS, row, values):
                matches = float(actual) == value if key in ("start_time", "end_time") else actual == str(value)
                check(matches, f"CSV {key} mismatch at record {number}")
    check(not expected, "Missing CSV segment")


def check_review(video, person, reviews):
    key = video["id"], person["annotator_id"]
    review = reviews.pop(key, None)
    check(review and review["author_name"] == person["annotator_name"]
          and review["status"] == person["status"]
          and review["submission_version"] == person["submission_version"], "Review identity or revision mismatch")
    check(person["video_summaries"] == [{"summary": review["summary"], "version": review.get("summary_version")}],
          "Review summary mismatch")
    saved = index(review["segments"], "id")
    for segment in person["segments"]:
        source = saved.pop((segment["id"],), None)
        check(source and (source["video_id"], source["author_id"]) == key, "Review segment ownership mismatch")
        for field, value in segment.items():
            check(value == source["description" if field == "video_description" else field],
                  "Review segment content mismatch")
    check(not saved, "Missing reviewed segment in JSON")


def check_analysis(video, boundaries):
    analysis = (video["automatic_outputs"] or {}).get("multimodal")
    if analysis is None:
        return
    count, duration = video["frame_count"], video["duration_seconds"]
    check(analysis["video_id"] == video["id"] and analysis["timeline_alignment"]["frame_count"] == count
          and abs(analysis["source_metadata"]["duration_seconds"] - duration) <= 1e-6,
          "Analysis source or timeline mismatch")
    for stage, key in (("pose", "frames"), ("facial_expressions", "frames"),
                       ("gestures", "events"), ("waveform", "points")):
        for point in analysis.get(stage, {}).get(key, []):
            i, t = point["frame"], point["timestamp_seconds"]
            check(type(i) is int and 0 <= i < count and 0 <= t < duration, f"Invalid {stage} point")
            if boundaries and stage == "waveform":
                check(i == max(0, bisect_right(boundaries, t) - 1), "Misaligned waveform point")
            elif boundaries:
                check(abs(boundaries[i] - t) <= 1e-6, f"Misaligned {stage} point")
    for stage, key in (("audio_features", "windows"), ("transcripts", "segments")):
        for interval in analysis.get(stage, {}).get(key, []):
            a, b = interval["start_seconds"], interval["end_seconds"]
            i, j = interval["start_frame"], interval["end_frame"]
            check(0 <= a < b <= duration and type(i) is int and type(j) is int and 0 <= i <= j <= count,
                  f"Invalid {stage} interval")
            if boundaries:
                check(i == max(0, bisect_right(boundaries, a) - 1) and j == bisect_left(boundaries, b),
                      f"Misaligned {stage} interval")


def check_video(video, rows, approved_only, timelines, reviews):
    vid, count, duration = video["id"], video["frame_count"], video["duration_seconds"]
    check(type(count) is int and count > 0 and duration and duration > 0, "Invalid video timing")
    boundaries = None
    if timelines:
        timeline = load(timelines / f"{vid}.json")  # UUID validated by the export schema
        boundaries = timeline["boundaries"]
        check(timeline["frame_count"] == count and len(boundaries) == count + 1 and boundaries[0] >= 0
              and abs(timeline["duration"] - duration) <= 1e-6 and abs(boundaries[-1] - duration) <= 1e-6
              and all(a < b for a, b in zip(boundaries, boundaries[1:])), "Invalid displayed timeline")
    check_analysis(video, boundaries)
    times = {count: duration}
    people = index(video["human_annotations"], "annotation_round", "annotator_id")
    for (study_round, author), person in people.items():
        status, version = person["status"], person["submission_version"]
        check(status and version and (not approved_only or status == "approved"), "Wrong status or missing revision")
        check(person["segments"] and person["video_summaries"] and person["video_summaries"][0]["summary"].strip(),
              "Incomplete submitted annotation")
        if reviews is not None:
            check_review(video, person, reviews)
        for s in person["segments"]:
            sid, i, j, a, b = s["id"], s["start_frame"], s["end_frame"], s["start_time"], s["end_time"]
            check(sid not in rows, "Duplicate JSON segment")
            check(s["video_description"].strip() and s["audio_description"].strip(), "Missing description")
            check(type(i) is int and type(j) is int and 0 <= i < j <= count and 0 <= a < b <= duration,
                  "Invalid human segment range")
            for frame, t in ((i, a), (j, b)):
                expected = boundaries[frame] if boundaries else times.setdefault(frame, t)
                check(abs(t - expected) <= 1e-6, "Human frame and timestamp disagree")
            rows[sid] = (vid, video["source_filename"], author, person["annotator_name"], sid, s["title"],
                         i, j, a, b, s["video_description"], s["audio_description"],
                         video["protocol_group"], study_round, version, status)
    ordered = [times[i] for i in sorted(times)]
    check(all(a < b for a, b in zip(ordered, ordered[1:])), "Human timestamps out of frame order")
    return people


def metrics(left, right, count):
    """Average directional best IoUs. Sweep change points to count binary coverage."""
    def best(source, targets):
        a, b = source["start_time"], source["end_time"]
        return max(max(0, min(b, t["end_time"]) - max(a, t["start_time"])) /
                   (max(b, t["end_time"]) - min(a, t["start_time"])) for t in targets)

    overlap = (fmean(best(s, right) for s in left) + fmean(best(s, left) for s in right)) / 2
    changes = defaultdict(lambda: [0, 0])
    for side, segments in enumerate((left, right)):
        for s in segments:
            changes[s["start_frame"]][side] += 1
            changes[s["end_frame"]][side] -= 1
    a = b = both = depth_a = depth_b = previous = 0
    for frame, (da, db) in sorted(changes.items()):
        width = frame - previous
        a += width if depth_a else 0
        b += width if depth_b else 0
        both += width if depth_a and depth_b else 0
        depth_a, depth_b, previous = depth_a + da, depth_b + db, frame
    denominator = count * (a + b) - 2 * a * b
    return {
        "mean_temporal_overlap": overlap,
        "raw_percentage_agreement": 100 * (count - a - b + 2 * both) / count,
        "cohens_kappa": 2 * (count * both - a * b) / denominator if denominator else None,
    }


def check_agreement(video, people, report, scores):
    check(report["protocol_group"] == "shared" and report["source_filename"] == video["source_filename"],
          "Agreement source mismatch")
    contributors = index(report["contributors"], "annotation_round", "annotator_id")
    check(people.keys() == contributors.keys(), "Agreement contributor mismatch")
    for key, person in people.items():
        entry = contributors[key]
        check(entry["segment_count"] == len(person["segments"]) and
              all(entry[k] == person[k] for k in ("annotator_name", "submission_version", "status")),
              "Agreement submission mismatch")
    pairs = index(report["comparisons"], "annotation_round", "annotator_a", "annotator_b")
    for (r, a), (other_round, b) in combinations(sorted(people), 2):
        if r != other_round:
            continue
        key = r, a, b
        pair = pairs.pop(key, None)
        check(pair and pair["frame_count"] == video["frame_count"], "Missing pair or wrong frame count")
        for suffix, author in (("a", a), ("b", b)):
            person = people[r, author]
            check(pair[f"submission_version_{suffix}"] == person["submission_version"]
                  and pair[f"segment_count_{suffix}"] == len(person["segments"]), "Pair revision mismatch")
        computed = metrics(people[r, a]["segments"], people[r, b]["segments"], video["frame_count"])
        for field, value in computed.items():
            actual = pair[field]
            check(actual is None if value is None else
                  type(actual) in (float, int) and abs(actual - value) < 1e-9, f"Agreement {field} mismatch")
        scores[key].append(computed["mean_temporal_overlap"])
    check(not pairs, "Unexpected agreement pair")


def check_summaries(scores, summaries):
    totals = index(summaries, "annotation_round", "annotator_a", "annotator_b")
    check(totals.keys() == scores.keys(), "Agreement pair summary scope mismatch")
    for key, values in scores.items():
        entry, interval = totals[key], None
        if len(values) >= 2:
            rng = Random(42)
            samples = sorted(fmean(rng.choices(values, k=len(values))) for _ in range(1000))
            interval = [round(samples[i], 6) for i in (24, 974)]
        check(entry["video_count"] == len(values) and entry["mean_temporal_overlap"] == round(fmean(values), 6)
              and entry["bootstrap_95_ci"] == interval, "Agreement pair summary mismatch")


def validate(directory, *, approved_only=False, timelines=None, reviews=None, exports_only=False):
    data = load(directory / "annotations.json")
    validator = Draft202012Validator(load(SCHEMA), format_checker=Draft202012Validator.FORMAT_CHECKER)
    check(validator.is_valid(data), "JSON does not match export schema 1.1")
    check(datetime.fromisoformat(data["generated_at"].replace("Z", "+00:00")).tzinfo, "Invalid generation time")
    check(data["revision"] == "submitted", "Use submitted snapshots")
    videos = index(data["videos"], "id")
    snapshots = None
    if reviews:
        snapshots = index([load(p) for p in reviews.glob("*.json")], "video_id", "author_id")
    reports = {}
    if not exports_only:
        agreement = load(directory / "agreement.json")
        check(agreement["revision"] == "submitted" and agreement["protocol_group"] == "shared",
              "Wrong agreement scope")
        reports = index(agreement["videos"], "video_id")
    rows, scores = {}, defaultdict(list)
    for key, video in sorted(videos.items()):
        people = check_video(video, rows, approved_only, timelines, snapshots)
        if not exports_only and video["protocol_group"] == "shared":
            check(key in reports, "Missing shared video in agreement")
            check_agreement(video, people, reports.pop(key), scores)
    check(rows, "No submitted segments to validate")
    check(not snapshots and not reports, "Extra review or agreement records")
    if not exports_only:
        check_summaries(scores, agreement["pair_summaries"])
    segments = len(rows)
    check_csv(directory / "annotations.csv", rows)
    return {"videos": len(videos), "segments": segments, "comparisons": sum(map(len, scores.values())),
            "agreement_checked": not exports_only, "timelines_checked": bool(timelines),
            "reviews_checked": bool(reviews)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="Contains annotations.json, annotations.csv and agreement.json")
    parser.add_argument("--approved-only", action="store_true", help="Reject any other assignment status")
    parser.add_argument("--timelines", type=Path, help="Directory of per-video timeline responses")
    parser.add_argument("--reviews", type=Path, help="Directory of same-scope review detail responses")
    parser.add_argument("--exports-only", action="store_true", help="Skip agreement for archived CSV/JSON-only runs")
    try:
        print(json.dumps(validate(**vars(parser.parse_args()))))
    except Mismatch as error:
        sys.exit(f"Validation failed: {error}")
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError, RecursionError, csv.Error):
        sys.exit("Validation failed: unreadable or malformed study input")


if __name__ == "__main__":
    main()
