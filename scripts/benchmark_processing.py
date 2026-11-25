#!/usr/bin/env python3
"""Run reproducible Member 4 processing benchmarks over a fixture directory."""

from __future__ import annotations

import argparse
import json
import platform
import resource
import time
from pathlib import Path

from app.services.multimodal_processing import MultimodalProcessingPipeline


def benchmark_fixture(fixture: Path) -> dict:
    started = time.perf_counter()
    try:
        result = MultimodalProcessingPipeline(fixture.stem, fixture).run()
        processing = result['processing']
        return {
            'fixture': fixture.name,
            'status': processing['status'],
            'wall_seconds': round(time.perf_counter() - started, 3),
            'duration_seconds': processing['duration_seconds'],
            'peak_rss_mb': round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
            'tool_durations': processing['tools'],
            'errors': processing['errors'],
            'warnings': processing.get('warnings', []),
            'python': platform.python_version(),
            'platform': platform.platform(),
        }
    except Exception as error:
        return {
            'fixture': fixture.name,
            'status': 'Failed',
            'wall_seconds': round(time.perf_counter() - started, 3),
            'duration_seconds': None,
            'peak_rss_mb': round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
            'tool_durations': {},
            'errors': [f"{type(error).__name__}: {str(error)[:1000]}"],
            'warnings': [],
            'python': platform.python_version(),
            'platform': platform.platform(),
        }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('fixture_directory', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()

    fixtures = sorted(path for path in args.fixture_directory.iterdir()
                      if path.is_file() and path.suffix.lower() in {'.mp4', '.mov', '.mkv', '.webm'})
    records = [benchmark_fixture(fixture) for fixture in fixtures]
    report = {
        'fixture_count': len(records),
        'successful': sum(record['status'] == 'Completed' for record in records),
        'failed': sum(record['status'] == 'Failed' for record in records),
        'results': records,
    }
    rendered = json.dumps(report, indent=2, sort_keys=True)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + '\n', encoding='utf-8')
    print(rendered)


if __name__ == '__main__':
    main()
