"""Reproducible inter-annotator agreement calculations."""

from __future__ import annotations

from collections import Counter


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
