import pytest

from app.services.agreement_service import compare_segments


def segment(start, end):
    return {"start_time": start, "end_time": end, "start_frame": start, "end_frame": end}


def test_extra_segment_contributes_zero_and_each_annotator_has_equal_weight():
    left = [segment(0, 2), segment(4, 6)]
    right = [segment(0, 2)]
    result = compare_segments(left, right, 10)

    assert result == compare_segments(right, left, 10)
    assert result["mean_temporal_overlap"] == 0.75
    assert result["raw_percentage_agreement"] == 80
    assert result["cohens_kappa"] == pytest.approx(6 / 11)
    assert result["coverage_note"] is None


def test_overlapping_segments_count_each_frame_once_and_use_exclusive_end():
    left = [segment(1, 4), segment(2, 5), segment(2, 3)]
    right = [segment(0, 2), segment(5, 6)]
    result = compare_segments(left, right, 6)
    # Both cover frame 1. Every other frame is marked by exactly one annotator.
    assert result["raw_percentage_agreement"] == pytest.approx(100 / 6)
    assert result["cohens_kappa"] == pytest.approx(-2 / 3)


def test_uses_timestamps_for_overlap_and_displayed_frames_for_categories():
    left = [dict(segment(0, 1), end_time=0.1, description="A voice")]
    right = [dict(segment(0, 2), end_time=1.0, description="Music")]
    result = compare_segments(left, right, 3)
    assert result["mean_temporal_overlap"] == pytest.approx(0.1)
    assert result["raw_percentage_agreement"] == pytest.approx(200 / 3)


@pytest.mark.parametrize("both, expected_overlap", [([], None), ([segment(0, 10)], 1.0)])
def test_agreement_by_chance_is_explicit(both, expected_overlap):
    result = compare_segments(both, both, 10)
    assert result["mean_temporal_overlap"] == expected_overlap
    assert result["raw_percentage_agreement"] == 100
    assert result["cohens_kappa"] is None
    assert "expected agreement" in result["coverage_note"]


def test_one_empty_side_and_sparse_long_video():
    result = compare_segments([], [segment(0, 1)], 10**12)
    assert result["mean_temporal_overlap"] == 0
    assert result["raw_percentage_agreement"] == 100 * (10**12 - 1) / 10**12
    assert result["cohens_kappa"] == 0


@pytest.mark.parametrize("start, end", [(None, 2), (0, None), (-1, 2), (1, 1), (2, 1),
                                        (0, 11), (True, 2), (0, 1.5)])
def test_missing_or_invalid_frame_boundaries_do_not_guess_from_time(start, end):
    legacy = dict(segment(0, 2), start_frame=start, end_frame=end)
    result = compare_segments([legacy], [segment(0, 2)], 10)
    assert result["mean_temporal_overlap"] == 1
    assert result["raw_percentage_agreement"] is result["cohens_kappa"] is None
    assert result["coverage_note"]


@pytest.mark.parametrize("count", [None, 0, -1, True])
def test_unavailable_frame_count_preserves_time_comparison(count):
    result = compare_segments([segment(0, 1)], [segment(0, 1)], count)
    assert result["mean_temporal_overlap"] == 1
    assert result["raw_percentage_agreement"] is result["cohens_kappa"] is None
    assert result["coverage_note"]


@pytest.mark.parametrize("start, end", [(None, 2), (0, None), (1, 1), (0, float("inf"))])
def test_unavailable_timestamps_preserve_frame_comparison(start, end):
    result = compare_segments([dict(segment(0, 2), start_time=start, end_time=end)],
                              [segment(0, 2)], 10)
    assert result["mean_temporal_overlap"] is None
    assert result["raw_percentage_agreement"] == 100
    assert result["cohens_kappa"] == 1
