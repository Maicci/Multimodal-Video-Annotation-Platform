"""Summarize temporal agreement across independent videos for each annotator pair."""

from collections import defaultdict
from math import ceil
from random import Random
from statistics import fmean


def summarize_pairs(videos: list[dict]) -> list[dict]:
    scores = defaultdict(list)
    for video in sorted(videos, key=lambda report: str(report["video_id"])):
        for comparison in video["comparisons"]:
            value = comparison["mean_temporal_overlap"]
            if value is not None:
                pair = sorted((comparison["annotator_a"], comparison["annotator_b"]))
                scores[(comparison["annotation_round"], *pair)].append(value)

    summaries = []
    for (study_round, author_a, author_b), values in sorted(scores.items()):
        interval = None
        if len(values) >= 2:
            # Resample videos as units. Segments within one video are dependent.
            rng = Random(42)
            samples = sorted(fmean(rng.choices(values, k=len(values))) for _ in range(1000))
            interval = [round(samples[ceil(p * len(samples)) - 1], 6) for p in (0.025, 0.975)]
        summaries.append({
            "annotation_round": study_round, "annotator_a": author_a, "annotator_b": author_b,
            "video_count": len(values), "mean_temporal_overlap": round(fmean(values), 6),
            "bootstrap_95_ci": interval,
        })
    return summaries
