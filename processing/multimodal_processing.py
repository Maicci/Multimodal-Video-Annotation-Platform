from __future__ import annotations

import copy
from bisect import bisect_left
from contextlib import closing
import json
import logging
import math
import os
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import uuid
import wave
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional

if TYPE_CHECKING:
    from backend.app.services.frame_timing import FrameTimeline


BASE_DIR = Path(__file__).resolve().parents[1]
POSE_MODEL_PATH = Path(os.getenv('MEDIAPIPE_POSE_MODEL', BASE_DIR / 'models/pose_landmarker_lite.task'))
FACIAL_EXPRESSION_MODEL_PATH = Path(os.getenv('MEDIAPIPE_FACE_MODEL', BASE_DIR / 'models/face_landmarker.task'))
STAGE_RECORDS = {
    'waveform': 'points', 'pose': 'frames', 'gestures': 'events',
    'facial_expressions': 'frames', 'audio_features': 'windows', 'transcripts': 'segments',
}


@dataclass
class ProcessingStatus:
    video_id: str
    status: str = 'Queued'
    message: str = ''
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec='seconds'))


class MultimodalProcessingPipeline:
    """Run CPU-capable media tools and return timestamp-normalized results."""

    def __init__(self, video_id: str, source_path: str | Path, *,
                 artifact_dir: Path | None = None, timeline: FrameTimeline | None = None,
                 whisper_model: str | None = None):
        self.video_id = video_id
        self.source_path = Path(source_path)
        self.artifact_dir = artifact_dir or self.source_path.parent / 'artifacts'
        self.artifact_prefix = 'artifacts/' if artifact_dir is None else ''
        self.timeline = timeline
        self.whisper_model = whisper_model or os.getenv('WHISPER_MODEL', 'tiny.en')
        self.status = ProcessingStatus(video_id=video_id, status='Queued', message='Pipeline initialized')

    def _retained_stages(self, directory: Path, duration: float) -> dict[str, dict]:
        if directory.resolve() == self.artifact_dir.resolve():
            raise ValueError('Retry output requires its own artifact directory.')
        with (directory / 'processing.json').open(encoding='utf-8') as source:
            previous = json.load(source)
        if not isinstance(previous, dict) or previous.get('video_id') != self.video_id:
            raise ValueError('Retry source does not match this video.')
        processing = previous.get('processing')
        if not isinstance(processing, dict) or not isinstance(processing.get('stage_summary'), dict):
            raise ValueError('Retry source is missing its stage summary.')
        prior_errors = processing.get('errors')
        if not isinstance(prior_errors, list) or not all(isinstance(error, str) for error in prior_errors):
            raise ValueError('Retry source is missing its processing errors.')
        retained = {}
        for name, records_key in STAGE_RECORDS.items():
            stage = previous.get(name)
            if not isinstance(stage, dict):
                raise ValueError(f'Retry source is missing the {name} stage.')
            status = stage.get('status')
            if (status not in ('completed', 'skipped', 'failed', 'unavailable')
                    or status != processing['stage_summary'].get(name)):
                raise ValueError(f'Retry source has an invalid {name} status.')
            if status in ('failed', 'unavailable'):
                continue
            elapsed = stage.get('duration_seconds')
            if type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed < 0:
                raise ValueError(f'Retry source has an invalid {name} duration.')
            if status == 'completed':
                records = stage.get(records_key)
                if not isinstance(records, list) or not all(isinstance(row, dict) for row in records):
                    raise ValueError(f'Retry source is missing the completed {name} records.')
                # Alignment errors can fail the job even when the tool itself succeeded.
                timing_errors = validate_modality_timeline({name: stage}, duration)
                if any(error not in prior_errors for error in timing_errors):
                    raise ValueError(f'Retry source contains inconsistent {name} timestamps.')
                if timing_errors:
                    continue
            retained[name] = stage
        if 'pose' not in retained and retained.get('gestures', {}).get('status') == 'skipped':
            del retained['gestures']
        if len(retained) == len(STAGE_RECORDS):
            raise ValueError('Retry source has no failed stages.')
        waveform = retained.get('waveform')
        if waveform and waveform['status'] == 'completed':
            if waveform.get('artifact') != self.artifact_prefix + 'waveform.json':
                raise ValueError('Retry source is missing the completed waveform reference.')
            # Only open the known artifact filename. Keep the original file bytes.
            with (directory / 'waveform.json').open('rb') as source:
                if json.load(source) != waveform:
                    raise ValueError('Retry waveform does not match its saved result.')
                source.seek(0)
                self.artifact_dir.mkdir(parents=True, exist_ok=True)
                with (self.artifact_dir / 'waveform.json').open('wb') as destination:
                    shutil.copyfileobj(source, destination)
        return retained

    def run(self, *, retry_from: Path | None = None) -> Dict[str, Any]:
        if not self.source_path.is_file():
            raise FileNotFoundError(f'Media file does not exist: {self.source_path}')

        started = time.perf_counter()
        started_at = datetime.now(timezone.utc).isoformat(timespec='seconds')
        self.status.status = 'Running'
        metadata = self._probe_media()
        audio_present = metadata['audio'] is not None
        if self.timeline is not None:
            metadata['duration_seconds'] = self.timeline.end_time
        duration_seconds = float(metadata.get('duration_seconds', 0.0))
        retained = self._retained_stages(retry_from, duration_seconds) if retry_from is not None else {}
        visual_args = (self.source_path,) if self.timeline is None else (self.source_path, self.timeline)
        with tempfile.TemporaryDirectory(prefix='multimodal-') as temp_dir:
            audio_path = Path(temp_dir) / 'audio.wav'
            audio_error = None
            if audio_present and not all(name in retained for name in ('waveform', 'audio_features', 'transcripts')):
                try:
                    self._extract_audio(audio_path)
                except (OSError, subprocess.SubprocessError):
                    audio_error = 'FFmpeg could not decode the audio track within its time limit.'

            def audio_stage(name, provider, action):
                if not audio_present:
                    return {**self._skipped(provider, 'No audio stream'), 'duration_seconds': 0.0}
                if audio_error:
                    return {'provider': provider, 'status': 'failed', 'error': audio_error,
                            'duration_seconds': 0.0}
                return self._timed_tool(name, lambda: action(audio_path))

            waveform = retained.get('waveform') or audio_stage('waveform', 'FFmpeg waveform', self._generate_waveform)
            if 'waveform' not in retained and waveform.get('status') == 'completed':
                waveform['artifact'] = self.artifact_prefix + 'waveform.json'
                self._write_json_artifact(self.artifact_dir / 'waveform.json', waveform)
            pose = retained.get('pose') or self._timed_tool('mediapipe_pose', lambda: self._run_pose(*visual_args))
            gestures = retained.get('gestures') or self._timed_tool(
                'pose_gestures',
                lambda: self._derive_gestures(pose),
            )
            facial_expressions = retained.get('facial_expressions') or self._timed_tool(
                'mediapipe_face',
                lambda: self._run_facial_expressions(*visual_args),
            )
            audio_features = retained.get('audio_features') or audio_stage('opensmile', 'openSMILE', self._run_opensmile)
            transcripts = retained.get('transcripts') or audio_stage('whisper', 'faster-whisper', self._run_whisper)
            if 'transcripts' not in retained and transcripts.get('status') == 'completed' and duration_seconds > 0:
                for segment in transcripts.get('segments', []):
                    start = min(duration_seconds, max(0.0, float(segment.get('start_seconds', 0.0))))
                    end = max(start, min(float(segment.get('end_seconds', start)), duration_seconds))
                    segment['start_seconds'] = start
                    segment['end_seconds'] = end

        outputs = {
            'waveform': waveform, 'pose': pose, 'gestures': gestures, 'facial_expressions': facial_expressions,
            'audio_features': audio_features, 'transcripts': transcripts,
        }
        failures = [
            f"{output.get('provider', 'processor')}: {output.get('error', output.get('status'))}"
            for output in outputs.values()
            if output.get('status') == 'failed'
        ]
        warnings = [
            f"{output.get('provider', 'processor')}: {output.get('error', output.get('reason', output.get('status')))}"
            for output in outputs.values()
            if output.get('status') in ('unavailable', 'skipped')
        ]
        metadata_path = self.artifact_prefix + 'processing.json'
        result = {
            'video_id': self.video_id,
            'source_metadata': metadata,
            **outputs,
            'timeline_alignment': {
                'method': 'actual media timestamps in seconds',
                'time_unit': 'seconds',
            },
            'processing': {
                'status': 'Failed' if failures else 'Completed',
                'started_at': started_at,
                'completed_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                'duration_seconds': round(time.perf_counter() - started, 3),
                'tools': {
                    tool: 0.0 if stage in retained else outputs[stage]['duration_seconds']
                    for stage, tool in (
                        ('waveform', 'waveform'), ('pose', 'mediapipe_pose'), ('gestures', 'pose_gestures'),
                        ('facial_expressions', 'mediapipe_face'), ('audio_features', 'opensmile'), ('transcripts', 'whisper'),
                    )
                },
                'artifacts': {
                    'waveform': waveform.get('artifact'),
                    'metadata': metadata_path,
                },
                'errors': failures,
                'warnings': warnings,
                'partial': bool(failures or warnings),
                'stage_summary': {
                    output_name: output.get('status', 'unknown')
                    for output_name, output in outputs.items()
                },
                'process_peak_rss_mb': self._peak_rss_mb(),
                'environment': {
                    'platform': os.environ.get('PYTHON_PLATFORM') or __import__('platform').platform(),
                    'python': __import__('platform').python_version(),
                    'ffmpeg': self._tool_version('ffmpeg'),
                },
            },
        }
        if retry_from is not None:
            result['processing']['reused_stages'] = list(retained)
        if self.timeline is not None:
            self._align_to_frames(result, self.timeline, retained)
        alignment_errors = validate_modality_timeline(result, float(metadata.get('duration_seconds', 0.0)))
        result['processing']['errors'].extend(alignment_errors)
        if alignment_errors:
            result['processing']['status'] = 'Failed'
            result['processing']['partial'] = True
        self._write_json_artifact(self.artifact_dir / 'processing.json', result)
        self.status.status = result['processing']['status']
        self.status.message = '; '.join(result['processing']['errors']) or 'Processing finished.'
        return result

    @staticmethod
    def _align_to_frames(result: dict, timeline: FrameTimeline, retained: dict | None = None) -> None:
        # Point events identify the displayed frame. Intervals include all
        # displayed frames they overlap, with frame_count as the exclusive EOF.
        for modality, key in (('audio_features', 'windows'), ('transcripts', 'segments')):
            if retained and modality in retained:
                continue
            for interval in result[modality].get(key, []):
                start = interval['start_seconds']
                end = interval['end_seconds']
                if modality == 'audio_features' and end > timeline.end_time:
                    rate = result[modality].get('sample_rate_hz')
                    if rate and end - timeline.end_time <= 1 / rate and start < timeline.end_time:
                        # The last resampled PCM sample may straddle the exact video EOF.
                        end = interval['end_seconds'] = timeline.end_time
                interval['start_frame'] = timeline.time_to_frame(start)
                interval['end_frame'] = (int(bisect_left(timeline.timestamps, end))
                                         if end > start else interval['start_frame'])
        result['timeline_alignment'].update({
            'method': 'stored displayed-frame presentation timestamps',
            'frame_count': timeline.frame_count,
            'interval_end_frame': 'exclusive',
        })

    def _generate_waveform(self, audio_path: Path) -> Dict[str, Any]:
        bucket_frames = 1600
        points = []
        sample_count = 0
        with wave.open(str(audio_path), 'rb') as audio:
            if audio.getnchannels() != 1 or audio.getsampwidth() != 2:
                raise ValueError('Waveform input must be mono 16-bit PCM')
            sample_rate = audio.getframerate()
            while frame_bytes := audio.readframes(bucket_frames):
                samples = [sample[0] for sample in struct.iter_unpack('<h', frame_bytes)]
                points.append({
                    'timestamp_seconds': round(sample_count / sample_rate, 3),
                    'min': min(samples) / 32768.0,
                    'max': max(samples) / 32768.0,
                    'rms': math.sqrt(sum(sample * sample for sample in samples) / len(samples)) / 32768.0,
                })
                if self.timeline is not None:
                    points[-1]['frame'] = self.timeline.time_to_frame(sample_count / sample_rate)
                sample_count += len(samples)

        waveform = {
            'provider': 'FFmpeg waveform',
            'status': 'completed',
            'sample_rate_hz': sample_rate,
            'sample_count': sample_count,
            'bucket_duration_seconds': bucket_frames / sample_rate,
            'points': points,
            'artifact': 'artifacts/waveform.json',
        }
        return waveform

    @staticmethod
    def _write_json_artifact(destination: Path, payload: Dict[str, Any]) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(f'.{destination.name}.{uuid.uuid4().hex}.tmp')
        try:
            with temporary.open('w', encoding='utf-8') as artifact_file:
                json.dump(payload, artifact_file, ensure_ascii=True, allow_nan=False)
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)

    def _probe_media(self) -> Dict[str, Any]:
        command = [
            'ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(self.source_path)
        ]
        completed = subprocess.run(command, capture_output=True, text=True, check=True, timeout=60)
        probe = json.loads(completed.stdout)
        video = next((stream for stream in probe.get('streams', []) if stream.get('codec_type') == 'video'), None)
        audio = next((stream for stream in probe.get('streams', []) if stream.get('codec_type') == 'audio'), None)
        if video is None:
            raise ValueError('Input media has no video stream')
        duration = float(video.get('duration') or probe.get('format', {}).get('duration') or 0.0)
        rate = video.get('avg_frame_rate', '0/1').split('/')
        fps = float(rate[0]) / float(rate[1]) if len(rate) == 2 and float(rate[1]) else 0.0
        return {
            'filename': self.source_path.name,
            'duration_seconds': duration,
            'width': int(video.get('width', 0)),
            'height': int(video.get('height', 0)),
            'frame_rate_fps': fps,
            'video_codec': video.get('codec_name'),
            'audio': {'codec': audio.get('codec_name'), 'sample_rate_hz': int(audio.get('sample_rate', 0))} if audio else None,
        }

    def _extract_audio(self, destination: Path) -> None:
        # The stored frame map uses source PTS. Keep that origin when padding
        # or trimming PCM to sample zero, including files that start after zero.
        source_clock = ['-copyts'] if self.timeline is not None else []
        subprocess.run(
            [
                'ffmpeg', '-nostdin', '-v', 'error', '-y', *source_clock, '-i', str(self.source_path), '-map', '0:a:0',
                '-vn', '-ac', '1', '-af', 'aresample=16000:async=1:first_pts=0', '-ar', '16000',
                *(['-t', str(self.timeline.end_time)] if self.timeline is not None else []),
                '-c:a', 'pcm_s16le', str(destination),
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=float(os.getenv('FFMPEG_AUDIO_TIMEOUT_SECONDS', '120')),
        )

    @staticmethod
    def _timed_tool(name: str, action: Callable[[], Dict[str, Any]]) -> Dict[str, Any]:
        started = time.perf_counter()
        try:
            result = action()
        except Exception as error:
            # Third-party errors sometimes include model-download URLs or local paths.
            logging.getLogger(__name__).warning('%s failed (%s)', name, type(error).__name__)
            hint = {
                'mediapipe_pose': 'Check the pose model and video decoding.',
                'mediapipe_face': 'Check the face model and video decoding.',
                'whisper': 'Check the Whisper model cache, download access and audio track.',
                'opensmile': 'Check the openSMILE installation and audio track.',
                'waveform': 'Check that the audio stream decodes to mono PCM.',
                'pose_gestures': 'Check the pose landmarks used for gesture extraction.',
            }
            result = {'provider': name, 'status': 'failed', 'error': hint[name]}
        result['duration_seconds'] = round(time.perf_counter() - started, 3)
        return result

    @staticmethod
    def _skipped(provider: str, reason: str) -> Dict[str, Any]:
        return {'provider': provider, 'status': 'skipped', 'reason': reason}

    @staticmethod
    def _run_pose(source_path: Path, timeline: FrameTimeline | None = None) -> Dict[str, Any]:
        if not POSE_MODEL_PATH.is_file():
            return {
                'provider': 'MediaPipe Pose Landmarker',
                'status': 'unavailable',
                'error': 'Pose model not found; check MEDIAPIPE_POSE_MODEL.',
                'coordinate_space': 'normalized_image',
                'frames': [],
            }

        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision

        options = vision.PoseLandmarkerOptions(
            base_options=mp_python.BaseOptions(model_asset_path=str(POSE_MODEL_PATH)),
            running_mode=vision.RunningMode.VIDEO,
            num_poses=1,
        )
        frames = []
        with vision.PoseLandmarker.create_from_options(options) as detector, closing(
            sampled_video_frames(source_path, timeline)
        ) as samples:
            for frame_index, timestamp, image in samples:
                result = detector.detect_for_video(image, max(0, round(timestamp * 1000)))
                landmarks = []
                for index, landmark in enumerate(result.pose_landmarks[0] if result.pose_landmarks else []):
                    landmarks.append({
                        'index': index,
                        'x': float(landmark.x),
                        'y': float(landmark.y),
                        'z': float(landmark.z),
                        'visibility': float(landmark.visibility),
                    })
                frames.append({'frame': frame_index, 'timestamp_seconds': timestamp, 'landmarks': landmarks})
        return {
            'provider': 'MediaPipe Pose Landmarker',
            'model': POSE_MODEL_PATH.name,
            'status': 'completed',
            'coordinate_space': 'normalized_image',
            'frames': frames,
        }

    @staticmethod
    def _run_facial_expressions(source_path: Path, timeline: FrameTimeline | None = None) -> Dict[str, Any]:
        if not FACIAL_EXPRESSION_MODEL_PATH.is_file():
            return {
                'provider': 'MediaPipe Face Landmarker',
                'status': 'skipped',
                'reason': 'Face model not found; check MEDIAPIPE_FACE_MODEL.',
                'frames': [],
            }

        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision

        options = vision.FaceLandmarkerOptions(
            base_options=mp_python.BaseOptions(model_asset_path=str(FACIAL_EXPRESSION_MODEL_PATH)),
            running_mode=vision.RunningMode.VIDEO,
            output_face_blendshapes=True,
            num_faces=1,
        )
        frames = []
        with vision.FaceLandmarker.create_from_options(options) as detector, closing(
            sampled_video_frames(source_path, timeline)
        ) as samples:
            for frame_index, timestamp, image in samples:
                result = detector.detect_for_video(image, max(0, round(timestamp * 1000)))
                blendshapes = []
                if result.face_blendshapes:
                    blendshapes = [
                        {'category': category.category_name, 'score': float(category.score)}
                        for category in result.face_blendshapes[0]
                    ]
                frames.append({'frame': frame_index, 'timestamp_seconds': timestamp, 'blendshapes': blendshapes})
        return {
            'provider': 'MediaPipe Face Landmarker',
            'model': FACIAL_EXPRESSION_MODEL_PATH.name,
            'status': 'completed',
            'representation': 'face blendshape scores',
            'frames': frames,
        }

    @staticmethod
    def _derive_gestures(pose: Dict[str, Any]) -> Dict[str, Any]:
        events: List[Dict[str, Any]] = []
        if pose.get('status') != 'completed':
            return {
                'provider': 'pose gesture rules',
                'status': 'skipped',
                'reason': 'Pose landmarks are unavailable',
                'events': [],
            }

        previous: Dict[int, Dict[str, float]] = {}
        for frame in pose.get('frames', []):
            timestamp = float(frame['timestamp_seconds'])
            landmarks = {landmark['index']: landmark for landmark in frame.get('landmarks', [])}
            for index in (11, 12, 13, 14, 15, 16):
                if index not in landmarks:
                    continue
                current = landmarks[index]
                prior = previous.get(index)
                if prior:
                    vertical_delta = float(current['y']) - prior['y']
                    if abs(vertical_delta) >= 0.08:
                        events.append({
                            'timestamp_seconds': timestamp,
                            'end_seconds': timestamp,
                            'type': 'hand_raise' if index in (15, 16) and vertical_delta < 0 else 'hand_lower',
                            **({'frame': frame['frame']} if 'frame' in frame else {}),
                            'landmark_index': index,
                            'confidence': float(current.get('visibility', 0.0)),
                        })
                previous[index] = {'y': float(current['y'])}

        return {
            'provider': 'pose gesture rules',
            'status': 'completed',
            'rule': 'significant vertical wrist/elbow movement',
            'events': events,
        }

    @staticmethod
    def _run_opensmile(audio_path: Path) -> Dict[str, Any]:
        import numpy as np
        import opensmile

        with wave.open(str(audio_path), 'rb') as audio:
            if audio.getnchannels() != 1 or audio.getsampwidth() != 2:
                raise ValueError('Acoustic features require decoded mono 16-bit PCM.')
            rate, total_samples = audio.getframerate(), audio.getnframes()
            minimum = math.ceil(rate / 10)
            batch_windows = 30
            result = {
                'provider': 'openSMILE', 'version': opensmile.__version__, 'status': 'completed',
                'feature_set': 'eGeMAPSv02', 'feature_level': 'low_level_descriptors',
                'aggregation': 'mean', 'window_seconds': 1.0, 'minimum_window_seconds': 0.1,
                'batch_windows': batch_windows, 'sample_rate_hz': rate, 'windows': [],
            }
            if total_samples < minimum:
                result.update(status='skipped', reason='Acoustic features require at least 100 ms of decoded audio.')
                return result

            extractor = opensmile.Smile(feature_set=opensmile.FeatureSet.eGeMAPSv02,
                                        feature_level=opensmile.FeatureLevel.LowLevelDescriptors)
            whole, tail = divmod(total_samples, rate)
            # A sub-100 ms tail belongs to the preceding window; no fabricated samples are added.
            count = whole + int(tail >= minimum)
            for first in range(0, count, batch_windows):
                last = min(first + batch_windows, count)
                batch_end = total_samples if last == count else last * rate
                # Read real context on either side so descriptor frames near batch seams
                # have input on both sides. Only starts inside the requested windows contribute.
                read_start = max(0, first * rate - minimum)
                read_end = min(total_samples, batch_end + minimum)
                audio.setpos(read_start)
                pcm = np.frombuffer(audio.readframes(read_end - read_start), dtype='<i2')
                if len(pcm) != read_end - read_start:
                    raise ValueError('Decoded audio ended before its declared length.')
                features = extractor.process_signal(pcm.astype(np.float32) / 32768, rate)
                values = features.to_numpy()
                if not np.isfinite(values).all():
                    raise ValueError('openSMILE returned non-finite acoustic features.')
                starts = [read_start + round(stamp.total_seconds() * rate)
                          for stamp in features.index.get_level_values('start')]
                for index in range(first, last):
                    start = index * rate
                    end = total_samples if index + 1 == count else (index + 1) * rate
                    rows = values[bisect_left(starts, start):bisect_left(starts, end)]
                    if not len(rows):
                        raise ValueError('openSMILE returned no descriptors in an acoustic window.')
                    means = rows.mean(axis=0, dtype=np.float64)
                    result['windows'].append({
                        'start_seconds': start / rate, 'end_seconds': end / rate,
                        'values': dict(zip(features.columns, means.tolist(), strict=True)),
                    })
            return result

    def _run_whisper(self, audio_path: Path) -> Dict[str, Any]:
        from faster_whisper import WhisperModel

        model_name = self.whisper_model
        model = WhisperModel(model_name, device='cpu', compute_type='int8',
                             download_root=os.getenv('WHISPER_CACHE_DIR'))
        segments, info = model.transcribe(str(audio_path), beam_size=1, vad_filter=True)
        normalized = [
            {'start_seconds': float(segment.start), 'end_seconds': float(segment.end), 'text': segment.text.strip()}
            for segment in segments
        ]
        return {
            'provider': 'faster-whisper',
            'status': 'completed',
            'model': model_name,
            'language': info.language,
            'language_probability': float(info.language_probability),
            'segments': normalized,
        }

    @staticmethod
    def _tool_version(tool: str) -> Optional[str]:
        try:
            completed = subprocess.run([tool, '-version'], capture_output=True, text=True, check=True, timeout=5)
            first_line = completed.stdout.splitlines()[0] if completed.stdout else None
            return first_line[:200] if first_line else None
        except (OSError, subprocess.SubprocessError, IndexError):
            return None

    @staticmethod
    def _peak_rss_mb() -> Optional[float]:
        try:
            with open('/proc/self/status', encoding='utf-8') as status_file:
                for line in status_file:
                    if line.startswith('VmHWM:'):
                        return round(int(line.split()[1]) / 1024, 1)
        except OSError:
            return None
        return None


def sampled_video_frames(source_path: Path, timeline: FrameTimeline | None):
    """Sample decoded frames on their display timestamps, including VFR sources."""
    import cv2
    import mediapipe as mp

    capture = cv2.VideoCapture(str(source_path))
    next_sample = 0.0
    decoded = 0
    try:
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            index = decoded
            decoded += 1
            if timeline is not None:
                timestamp = timeline.frame_to_time(index)
            else:
                timestamp = capture.get(cv2.CAP_PROP_POS_MSEC) / 1000.0
            if timestamp + 0.001 < next_sample:
                continue
            next_sample = timestamp + 0.5
            image = mp.Image(image_format=mp.ImageFormat.SRGB,
                             data=cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            yield index, timestamp, image
        if not decoded or (timeline is not None and decoded != timeline.frame_count):
            raise ValueError('Decoded frame count does not match the video timeline.')
    finally:
        capture.release()


def validate_modality_timeline(result: Dict[str, Any], duration_seconds: float) -> List[str]:
    """Return actionable errors for outputs outside the shared media timeline."""
    errors: List[str] = []
    if duration_seconds < 0:
        return ['duration_seconds must be non-negative']

    pose = result.get('pose', {})
    for frame in pose.get('frames', []) if isinstance(pose, dict) else []:
        timestamp = float(frame.get('timestamp_seconds', -1))
        if timestamp < 0 or timestamp > duration_seconds:
            errors.append(f"pose timestamp outside media: {timestamp}")

    facial = result.get('facial_expressions', {})
    for frame in facial.get('frames', []) if isinstance(facial, dict) else []:
        timestamp = float(frame.get('timestamp_seconds', -1))
        if timestamp < 0 or timestamp > duration_seconds:
            errors.append(f"facial timestamp outside media: {timestamp}")

    for modality_name in ('audio_features', 'transcripts', 'gestures'):
        modality = result.get(modality_name, {})
        if modality_name == 'audio_features':
            intervals = modality.get('windows', []) if isinstance(modality, dict) else []
        elif modality_name == 'transcripts':
            intervals = modality.get('segments', []) if isinstance(modality, dict) else []
        else:
            intervals = modality.get('events', []) if isinstance(modality, dict) else []
        for interval in intervals:
            start = float(interval.get('start_seconds', interval.get('timestamp_seconds', -1)))
            end = float(interval.get('end_seconds', interval.get('timestamp_seconds', -1)))
            tolerance = 0.10
            if start < -tolerance or end < start or end > duration_seconds + tolerance:
                errors.append(f"{modality_name} interval outside media: {start}-{end}")
    return errors


def build_alignment_reference(frame_times: List[float]) -> Dict[str, List[float]]:
    """Return a stable alignment reference based on actual per-frame timestamps."""
    return {'frame_times': list(frame_times)}


class ProcessingJobManager:
    """Single-process, in-memory queue for the prototype API."""

    def __init__(self) -> None:
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='media-job')
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()

    def submit(self, video_id: str, source_path: str | Path) -> Dict[str, Any]:
        job_id = f'job-{uuid.uuid4().hex[:12]}'
        now = datetime.now(timezone.utc).isoformat(timespec='seconds')
        job = {
            'id': job_id,
            'video_id': video_id,
            'status': 'Queued',
            'created_at': now,
            'updated_at': now,
            'result': None,
            'error': None,
        }
        with self._lock:
            self._jobs[job_id] = job
        self._executor.submit(self._run_job, job_id, video_id, Path(source_path))
        return self.get(job_id) or job

    def get(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            job = self._jobs.get(job_id)
            return copy.deepcopy(job) if job else None

    def _run_job(self, job_id: str, video_id: str, source_path: Path) -> None:
        self._update(job_id, status='Running')
        try:
            result = MultimodalProcessingPipeline(video_id, source_path).run()
            failures = result['processing']['errors']
            status = 'Failed' if failures else 'Completed'
            self._update(job_id, status=status, result=result, error='; '.join(failures) or None)
        except Exception as error:
            failure = str(error)
            try:
                MultimodalProcessingPipeline._write_json_artifact(
                    source_path.parent / 'artifacts' / 'processing.json',
                    {
                        'video_id': video_id,
                        'status': 'Failed',
                        'updated_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                        'error': failure,
                    },
                )
            except OSError:
                pass
            self._update(job_id, status='Failed', error=failure)

    def _update(self, job_id: str, **updates: Any) -> None:
        with self._lock:
            job = self._jobs[job_id]
            job.update(updates)
            job['updated_at'] = datetime.now(timezone.utc).isoformat(timespec='seconds')
