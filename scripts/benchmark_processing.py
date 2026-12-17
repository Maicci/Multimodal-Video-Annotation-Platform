#!/usr/bin/env python3
"""Measure local processing without retaining media, transcripts or source names."""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import platform
from statistics import mean
import subprocess
import tempfile
import time

from backend.app.services.frame_timing import FrameTimeline
from processing import multimodal_processing
from processing.multimodal_processing import (
    FACIAL_EXPRESSION_MODEL_PATH, POSE_MODEL_PATH, STAGE_RECORDS, MultimodalProcessingPipeline,
)


def file_digest(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open('rb') as model:
        for chunk in iter(lambda: model.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def environment() -> dict:
    packages = {}
    for package in ('mediapipe', 'faster-whisper', 'opensmile', 'numpy', 'av', 'opencv-python'):
        try:
            packages[package] = metadata.version(package)
        except metadata.PackageNotFoundError:
            packages[package] = None
    # Whisper also accepts local paths or private repository names.
    whisper = os.getenv('WHISPER_MODEL', 'tiny.en')
    public_models = {
        'tiny', 'tiny.en', 'base', 'base.en', 'small', 'small.en', 'medium', 'medium.en',
        'large', 'large-v1', 'large-v2', 'large-v3', 'large-v3-turbo', 'turbo',
    }
    return {
        'python': platform.python_version(), 'system': platform.system(),
        'architecture': platform.machine(), 'logical_cpus': os.cpu_count(),
        'packages': packages, 'ffmpeg': MultimodalProcessingPipeline._tool_version('ffmpeg'),
        'pipeline_sha256': file_digest(Path(multimodal_processing.__file__)),
        'pose_sha256': file_digest(POSE_MODEL_PATH),
        'face_sha256': file_digest(FACIAL_EXPRESSION_MODEL_PATH),
        'whisper_model': whisper if whisper in public_models else 'custom',
        'workers': 1,
    }


def benchmark_fixture(fixture: Path) -> dict:
    started = time.perf_counter()
    try:
        # Match the app's displayed-frame clock. Never let the extractor use
        # its default shared artifacts directory beside the input files.
        timeline = FrameTimeline.from_video(fixture)
        with tempfile.TemporaryDirectory(prefix='study-benchmark-') as scratch:
            result = MultimodalProcessingPipeline(
                'benchmark', fixture, artifact_dir=Path(scratch), timeline=timeline,
            ).run()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        # Media tools include filenames, paths and sometimes source text in exceptions.
        return {'status': 'Failed', 'wall_seconds': round(time.perf_counter() - started, 3),
                'failure_type': type(error).__name__, 'stages': {}}

    processing = result['processing']
    return {
        'status': processing['status'],
        'wall_seconds': round(time.perf_counter() - started, 3),
        'duration_seconds': processing['duration_seconds'],
        'partial': processing['partial'],
        'stages': {name: processing['stage_summary'][name] for name in STAGE_RECORDS},
        'tool_durations': processing['tools'],
    }


def stage_results(attempts: list[dict]) -> dict:
    stages = {}
    for name in STAGE_RECORDS:
        counts = Counter(run['stages'].get(name, 'not_run') for run in attempts)
        eligible = counts['completed'] + counts['failed'] + counts['unavailable']
        stages[name] = {
            **{status: counts[status] for status in ('completed', 'failed', 'skipped', 'unavailable', 'not_run')},
            'success_rate': round(counts['completed'] / eligible, 4) if eligible else None,
        }
    return stages


def benchmark(fixtures: list[Path], repeats: int) -> dict:
    records = []
    attempts = []
    for index, fixture in enumerate(fixtures, start=1):
        runs = [benchmark_fixture(fixture) for _ in range(repeats)]
        attempts.extend(runs)
        times = [run['wall_seconds'] for run in runs if run['status'] == 'Completed']
        status = 'Mixed' if 0 < len(times) < repeats else runs[0]['status']
        records.append({
            'fixture': f'clip-{index:03d}', 'status': status, 'repetitions': repeats,
            'successful_repetitions': len(times),
            'wall_seconds_average': round(mean(times), 3) if times else None,
            'wall_seconds_min': min(times, default=None), 'wall_seconds_max': max(times, default=None),
            'runs': runs,
        })

    successful = [run for run in attempts if run['status'] == 'Completed']
    return {
        'report_version': 2, 'environment': environment(),
        'fixture_count': len(records),
        'successful': sum(record['status'] == 'Completed' for record in records),
        'failed': sum(record['status'] == 'Failed' for record in records),
        'mixed': sum(record['status'] == 'Mixed' for record in records),
        'attempts': len(attempts), 'successful_attempts': len(successful),
        'success_rate': round(len(successful) / len(attempts), 4),
        'wall_seconds_average': round(mean(run['wall_seconds'] for run in attempts), 3),
        'peak_rss_mb': MultimodalProcessingPipeline._peak_rss_mb(),
        'stages': stage_results(attempts), 'results': records,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('fixture_directory', type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--repeats', type=int, default=1)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error('--repeats must be positive')
    root = args.fixture_directory.resolve()
    if not root.is_dir():
        parser.error('expected a directory of input clips')
    if args.output and args.output.resolve().is_relative_to(root):
        parser.error('save the report outside the input directory')
    formats = {'.mp4', '.mov', '.mkv', '.webm'}
    fixtures = sorted(path for path in root.iterdir()
                      if not path.is_symlink() and path.is_file() and path.suffix.lower() in formats)
    if not fixtures:
        parser.error('no supported clips found')

    rendered = json.dumps(benchmark(fixtures, args.repeats), indent=2, sort_keys=True, allow_nan=False)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + '\n', encoding='utf-8')
    print(rendered)


if __name__ == '__main__':
    main()
