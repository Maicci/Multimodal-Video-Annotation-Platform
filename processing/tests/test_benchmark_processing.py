"""Small controlled runs for the study benchmark. No media or external services required."""

import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import benchmark_processing as bench


class BenchmarkTests(unittest.TestCase):
    def test_mixed_repetitions_preserve_failed_attempts_and_stage_denominators(self):
        runs = [
            {'status': 'Failed', 'wall_seconds': 1, 'stages': {}},
            {'status': 'Completed', 'wall_seconds': 3, 'stages': {'transcripts': 'skipped', 'pose': 'completed'}},
            {'status': 'Failed', 'wall_seconds': 5, 'stages': {'transcripts': 'completed', 'pose': 'failed'}},
            {'status': 'Failed', 'wall_seconds': 7, 'stages': {'transcripts': 'skipped', 'pose': 'unavailable'}},
        ]
        with patch.object(bench, 'benchmark_fixture', side_effect=runs), patch.object(bench, 'environment', return_value={}):
            report = bench.benchmark([Path('a.mp4'), Path('b.mov')], repeats=2)
        self.assertEqual((report['mixed'], report['successful'], report['failed']), (1, 0, 1))
        self.assertEqual(report['attempts'], 4)
        self.assertEqual(report['success_rate'], 0.25)
        self.assertEqual(report['wall_seconds_average'], 4)
        self.assertEqual(report['results'][0]['wall_seconds_average'], 3)
        self.assertIsNone(report['results'][1]['wall_seconds_average'])
        self.assertEqual(report['stages']['pose'], {
            'completed': 1, 'failed': 1, 'skipped': 0, 'unavailable': 1, 'not_run': 1, 'success_rate': 0.3333,
        })
        self.assertEqual(report['stages']['transcripts']['skipped'], 2)
        self.assertEqual(report['stages']['transcripts']['success_rate'], 1)
        self.assertIsNone(report['stages']['gestures']['success_rate'])

    def test_cli_keeps_diagnostics_private_and_removes_artifacts(self):
        scratch = []

        def run(pipeline):
            scratch.append(pipeline.artifact_dir)
            (pipeline.artifact_dir / 'processing.json').write_text('private output')
            if len(scratch) == 1:
                raise ValueError(f'private error from {pipeline.source_path}')
            return {
                'transcripts': {'segments': [{'text': 'private speech'}]},
                'processing': {
                    'status': 'Completed', 'stage_summary': dict.fromkeys(bench.STAGE_RECORDS, 'completed'),
                    'duration_seconds': 1.5, 'partial': False, 'tools': {'whisper': 1.2},
                    'warnings': ['private diagnostic'],
                },
            }

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clips = root / 'inputs'
            clips.mkdir()
            source = clips / 'private-person.MOV'
            source.write_bytes(b'original')
            (clips / 'ignored.mp4').symlink_to(source)
            report = root / 'out' / 'metrics.json'
            with (
                patch('sys.argv', ['benchmark', str(clips), '--repeats', '2', '--output', str(report)]),
                patch('sys.stdout', new_callable=io.StringIO) as stdout,
                patch.dict('os.environ', WHISPER_MODEL='/private/model'),
                patch.object(bench.FrameTimeline, 'from_video', return_value=object()),
                patch.object(bench.MultimodalProcessingPipeline, 'run', run),
                patch.object(bench.MultimodalProcessingPipeline, '_tool_version', return_value='ffmpeg version test'),
            ):
                bench.main()
            rendered = report.read_text()
            self.assertEqual(stdout.getvalue(), rendered)
            self.assertNotIn('private', rendered)
            self.assertNotIn(str(root), rendered)
            data = json.loads(rendered)
            self.assertEqual(data['environment']['whisper_model'], 'custom')
            self.assertEqual(data['fixture_count'], 1)
            self.assertEqual(data['results'][0]['runs'][0]['failure_type'], 'ValueError')
            self.assertEqual(data['results'][0]['runs'][1]['tool_durations']['whisper'], 1.2)
            self.assertEqual(source.read_bytes(), b'original')
            self.assertFalse((clips / 'artifacts').exists())
            self.assertEqual(len(set(scratch)), 2)
            self.assertFalse(any(path.exists() for path in scratch))

    def test_cli_rejects_empty_study_nonpositive_repeats_and_output_in_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            for flags, message in (
                ([], 'no supported clips'),
                (['--repeats', '0'], 'must be positive'),
                (['--output', str(Path(directory) / 'metrics.json')], 'outside the input directory'),
            ):
                with (
                    self.subTest(flags=flags), patch('sys.argv', ['benchmark', directory, *flags]),
                    patch('sys.stderr', new_callable=io.StringIO) as stderr, self.assertRaises(SystemExit) as failure,
                ):
                    bench.main()
                self.assertEqual(failure.exception.code, 2)
                self.assertIn(message, stderr.getvalue())
