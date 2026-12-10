"""Build per-video agreement reports from ordered, submitted assignment revisions."""

from itertools import combinations, groupby
from operator import itemgetter

from app.services.agreement_service import compare_segments


def video_agreement_reports(rows: list[dict]) -> list[dict]:
    reports = []
    for video_id, video_rows in groupby(rows, key=itemgetter("video_id")):
        records = list(video_rows)
        video = records[0]
        submissions = [row for row in records if row["annotator_id"] is not None]
        contributors = [{
            "annotator_id": str(row["annotator_id"]),
            "annotator_name": row["annotator_name"],
            "annotation_round": row["annotation_round"],
            "submission_version": row["submission_version"],
            "status": row["status"],
            "segment_count": len(row["segments"]),
        } for row in submissions]

        comparisons = []
        for study_round, members in groupby(submissions, key=itemgetter("annotation_round")):
            for left, right in combinations(members, 2):
                comparisons.append({
                    "annotator_a": str(left["annotator_id"]),
                    "annotator_b": str(right["annotator_id"]),
                    "annotation_round": study_round,
                    "submission_version_a": left["submission_version"],
                    "submission_version_b": right["submission_version"],
                    "segment_count_a": len(left["segments"]),
                    "segment_count_b": len(right["segments"]),
                    **compare_segments(left["segments"], right["segments"], video["frame_count"]),
                })
        reports.append({
            "video_id": str(video_id),
            "source_filename": video["source_filename"],
            "protocol_group": video["protocol_group"],
            "contributors": contributors,
            "comparisons": comparisons,
        })
    return reports
