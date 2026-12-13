from app.services.agreement_summary import summarize_pairs


def test_uncertainty_is_reproducible_across_videos_and_separate_by_round():
    def report(video_id, score, round_number):
        return {"video_id": video_id, "comparisons": [{
            "annotator_a": "a", "annotator_b": "b", "annotation_round": round_number,
            "mean_temporal_overlap": score,
        }]}

    videos = [report("first", 0.25, 1), report("second", 0.75, 1), report("third", 1.0, 2)]
    results = summarize_pairs(videos)
    assert results == summarize_pairs(list(reversed(videos)))
    assert results[0]["mean_temporal_overlap"] == 0.5
    assert results[0]["bootstrap_95_ci"] == [0.25, 0.75]
    assert results[1]["video_count"] == 1
    assert results[1]["bootstrap_95_ci"] is None
