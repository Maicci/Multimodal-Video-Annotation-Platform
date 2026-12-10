"""Reproducible inter-annotator agreement calculations."""

from __future__ import annotations

from collections import Counter
from math import isfinite


def raw_percentage(labels_a: list[str], labels_b: list[str]) -> float:
    """Return exact match proportion for paired categorical observations."""
    if len(labels_a) != len(labels_b):
        raise ValueError("Categorical observations must be paired")
    if not labels_a:
        return 0.0
    matches = sum(left == right for left, right in zip(labels_a, labels_b))
    return matches / len(labels_a)


def cohens_kappa(labels_a: list[str], labels_b: list[str]) -> float:
    """Calculate Cohen's kappa for two annotators."""
    if len(labels_a) != len(labels_b):
        raise ValueError("Categorical observations must be paired")
    if not labels_a:
        return 0.0

    categories = sorted(set(labels_a) | set(labels_b))
    count = len(labels_a)
    observed = sum(labels_a[i] == labels_b[i] for i in range(count)) / count
    a_counts = Counter(labels_a)
    b_counts = Counter(labels_b)
    chance = sum((a_counts[label] / count) * (b_counts[label] / count) for label in categories)
    if chance == 1:
        return 1.0
    return (observed - chance) / (1 - chance)


def temporal_overlap(segment_a: dict, segment_b: dict) -> float:
    """Return intersection-over-union for two timestamp intervals."""
    start = max(float(segment_a["start_time"]), float(segment_b["start_time"]))
    end = min(float(segment_a["end_time"]), float(segment_b["end_time"]))
    intersection = max(0.0, end - start)
    union = max(
        float(segment_a["end_time"]), float(segment_b["end_time"]),
    ) - min(
        float(segment_a["start_time"]), float(segment_b["start_time"]),
    )
    return intersection / union if union > 0 else 0.0


def _mean_temporal_overlap(left: list[dict], right: list[dict]) -> float | None:
    for segment in (*left, *right):
        start, end = segment.get("start_time"), segment.get("end_time")
        if (type(start) not in (int, float) or type(end) not in (int, float)
                or not isfinite(start) or not isfinite(end) or not 0 <= start < end):
            return None
    if not left or not right:
        return 0.0 if left or right else None

    left_best = [0.0] * len(left)
    right_best = [0.0] * len(right)
    for i, first in enumerate(left):
        for j, second in enumerate(right):
            overlap = temporal_overlap(first, second)
            left_best[i] = max(left_best[i], overlap)
            right_best[j] = max(right_best[j], overlap)
    # Give each annotator the same weight even when they chose different numbers of segments.
    return (sum(left_best) / len(left) + sum(right_best) / len(right)) / 2


def _covered_frames(intervals: list[tuple[int, int]]) -> int:
    """Count the union of half-open segments without allocating a row per video frame."""
    covered = 0
    last_end = 0
    for start, end in sorted(intervals):
        covered += max(0, end - max(start, last_end))
        last_end = max(last_end, end)
    return covered


def compare_segments(left: list[dict], right: list[dict], frame_count: int | None) -> dict:
    """Compare timestamp boundaries and independently compare binary coverage of displayed frames."""
    result = {
        "mean_temporal_overlap": _mean_temporal_overlap(left, right),
        "frame_count": frame_count,
        "raw_percentage_agreement": None,
        "cohens_kappa": None,
        "coverage_note": None,
    }
    if type(frame_count) is not int or frame_count <= 0:
        result["frame_count"] = None
        result["coverage_note"] = "Frame coverage requires a positive displayed frame count."
        return result

    left_intervals = [(s.get("start_frame"), s.get("end_frame")) for s in left]
    right_intervals = [(s.get("start_frame"), s.get("end_frame")) for s in right]
    combined = left_intervals + right_intervals
    if any(type(start) is not int or type(end) is not int or not 0 <= start < end <= frame_count
           for start, end in combined):
        result["coverage_note"] = "A segment has missing or invalid displayed frame boundaries."
        return result

    covered_a = _covered_frames(left_intervals)
    covered_b = _covered_frames(right_intervals)
    covered_either = _covered_frames(combined)
    covered_both = covered_a + covered_b - covered_either
    matching = covered_both + (frame_count - covered_either)
    result["raw_percentage_agreement"] = 100 * matching / frame_count

    # Scale both agreement probabilities by N² so the chance=1 comparison is exact.
    chance = covered_a * covered_b + (frame_count - covered_a) * (frame_count - covered_b)
    denominator = frame_count**2 - chance
    if denominator:
        result["cohens_kappa"] = (matching * frame_count - chance) / denominator
    else:
        result["coverage_note"] = "Cohen's kappa is undefined because expected agreement is 100%."
    return result
