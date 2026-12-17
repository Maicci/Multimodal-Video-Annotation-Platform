import json
import struct
import sys
import wave
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from app.services.multimodal_processing import (
    MultimodalProcessingPipeline,
    validate_modality_timeline,
)


def test_pipeline_persists_waveform_and_processing_metadata(tmp_path, monkeypatch):
    source_path = tmp_path / 'sample.mp4'
    source_path.write_bytes(b'video')
    pipeline = MultimodalProcessingPipeline('video-test', source_path)
    monkeypatch.setattr(pipeline, '_probe_media', lambda: {
        'filename': source_path.name,
        'duration_seconds': 0.2,
        'audio': {'codec': 'pcm_s16le', 'sample_rate_hz': 16000},
    })

    def write_audio(destination):
        with wave.open(str(destination), 'wb') as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(16000)
            audio.writeframes(struct.pack('<hhhh', 0, 10000, -10000, 0) * 800)

    monkeypatch.setattr(pipeline, '_extract_audio', write_audio)
    monkeypatch.setattr(pipeline, '_run_pose', lambda _: {'status': 'completed', 'provider': 'MediaPipe', 'frames': []})
    monkeypatch.setattr(pipeline, '_run_opensmile', lambda _: {'status': 'completed'})
    monkeypatch.setattr(pipeline, '_run_whisper', lambda _: {
        'status': 'completed',
        'segments': [{'start_seconds': 0.0, 'end_seconds': 1.0, 'text': 'test'}],
    })
    monkeypatch.setattr(pipeline, '_run_facial_expressions', lambda _: {'status': 'skipped', 'provider': 'MediaPipe Face Landmarker'})

    result = pipeline.run()

    waveform_path = tmp_path / 'artifacts' / 'waveform.json'
    metadata_path = tmp_path / 'artifacts' / 'processing.json'
    waveform_artifact = json.loads(waveform_path.read_text(encoding='utf-8'))
    processing_artifact = json.loads(metadata_path.read_text(encoding='utf-8'))

    assert result['waveform']['sample_count'] == 3200
    assert len(result['waveform']['points']) == 2
    assert result['waveform']['points'][0]['min'] == -10000 / 32768
    assert result['waveform']['artifact'] == 'artifacts/waveform.json'
    assert waveform_artifact == result['waveform']
    assert processing_artifact == result
    assert result['processing']['status'] == 'Completed'
    assert result['processing']['partial'] is True
    assert result['processing']['stage_summary']['pose'] == 'completed'
    assert result['processing']['stage_summary']['facial_expressions'] == 'skipped'
    assert result['transcripts']['segments'][0]['end_seconds'] == 0.2
    assert pipeline.status.status == 'Completed'


def test_pose_gesture_derivation_normalizes_landmark_events():
    pose = {
        'status': 'completed',
        'provider': 'MediaPipe Pose Landmarker',
        'frames': [
            {'timestamp_seconds': 0.0, 'landmarks': [
                {'index': 15, 'y': 0.8, 'visibility': 0.9},
            ]},
            {'timestamp_seconds': 0.5, 'landmarks': [
                {'index': 15, 'y': 0.6, 'visibility': 0.95},
            ]},
        ],
    }

    gestures = MultimodalProcessingPipeline._derive_gestures(pose)

    assert gestures['status'] == 'completed'
    assert gestures['events'][0]['type'] == 'hand_raise'
    assert gestures['events'][0]['timestamp_seconds'] == 0.5


def test_facial_expression_stage_is_explicit_when_model_is_missing(monkeypatch):
    import processing.multimodal_processing as module

    monkeypatch.setattr(module, 'FACIAL_EXPRESSION_MODEL_PATH', module.Path('/missing/face_landmarker.task'))
    result = MultimodalProcessingPipeline._run_facial_expressions(module.Path('video.mp4'))

    assert result['status'] == 'skipped'
    assert result['provider'] == 'MediaPipe Face Landmarker'


def test_modality_timeline_accepts_shared_seconds_timeline():
    result = {
        'pose': {'frames': [{'timestamp_seconds': 1.0}]},
        'facial_expressions': {'frames': [{'timestamp_seconds': 1.5}]},
        'audio_features': {'windows': [{'start_seconds': 0.0, 'end_seconds': 2.0}]},
        'transcripts': {'segments': [{'start_seconds': 0.5, 'end_seconds': 1.5}]},
        'gestures': {'events': [{'timestamp_seconds': 1.25, 'end_seconds': 1.25}]},
    }

    assert validate_modality_timeline(result, 2.0) == []


def test_modality_timeline_rejects_out_of_range_interval():
    result = {
        'pose': {'frames': [{'timestamp_seconds': 3.0}]},
        'facial_expressions': {'frames': []},
        'audio_features': {'windows': []},
        'transcripts': {'segments': [{'start_seconds': 0.0, 'end_seconds': 3.0}]},
        'gestures': {'events': []},
    }

    errors = validate_modality_timeline(result, 2.0)

    assert any('pose timestamp' in error for error in errors)
    assert any('transcripts interval' in error for error in errors)


def test_partial_failure_is_reported_without_discarding_other_outputs(tmp_path, monkeypatch):
    source_path = tmp_path / 'partial.mp4'
    source_path.write_bytes(b'video')
    pipeline = MultimodalProcessingPipeline('partial-test', source_path)
    monkeypatch.setattr(pipeline, '_probe_media', lambda: {
        'filename': source_path.name,
        'duration_seconds': 1.0,
        'audio': {'codec': 'pcm_s16le', 'sample_rate_hz': 16000},
    })

    def write_audio(destination):
        with wave.open(str(destination), 'wb') as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(16000)
            audio.writeframes(struct.pack('<hhhh', 0, 0, 0, 0))

    monkeypatch.setattr(pipeline, '_extract_audio', write_audio)
    monkeypatch.setattr(pipeline, '_run_pose', lambda _: {'status': 'failed', 'provider': 'MediaPipe Pose', 'error': 'model runtime failed', 'frames': []})
    monkeypatch.setattr(pipeline, '_run_facial_expressions', lambda _: {'status': 'completed', 'provider': 'MediaPipe Face', 'frames': []})
    monkeypatch.setattr(pipeline, '_run_opensmile', lambda _: {'status': 'completed', 'provider': 'openSMILE', 'windows': []})
    monkeypatch.setattr(pipeline, '_run_whisper', lambda _: {'status': 'completed', 'provider': 'Whisper', 'segments': []})

    result = pipeline.run()

    assert result['processing']['status'] == 'Failed'
    assert result['processing']['partial'] is True
    assert result['processing']['stage_summary']['pose'] == 'failed'
    assert result['processing']['stage_summary']['facial_expressions'] == 'completed'
    assert result['processing']['errors']


@pytest.fixture
def failed_face_attempt(tmp_path, monkeypatch):
    source = tmp_path / 'retry.mp4'
    source.touch()
    probe = {'filename': source.name, 'duration_seconds': 1.0, 'audio': {'codec': 'pcm_s16le'}}
    monkeypatch.setattr(MultimodalProcessingPipeline, '_probe_media', lambda self: probe)
    monkeypatch.setattr(MultimodalProcessingPipeline, '_tool_version', staticmethod(lambda _: 'test version'))
    first = MultimodalProcessingPipeline('video-test', source, artifact_dir=tmp_path / 'first')
    monkeypatch.setattr(first, '_extract_audio', lambda path: write_acoustic_samples(path, [0, 512, 2048]))
    monkeypatch.setattr(first, '_run_opensmile', lambda _: {'status': 'skipped', 'reason': 'Short audio'})
    monkeypatch.setattr(first, '_run_whisper', lambda _: {
        'status': 'completed', 'segments': [{'start_seconds': 0.1, 'end_seconds': 0.9, 'text': 'Original.'}],
    })
    monkeypatch.setattr(first, '_run_pose', lambda _: {'status': 'completed', 'frames': []})
    monkeypatch.setattr(first, '_run_facial_expressions', lambda _: {
        'status': 'failed', 'provider': 'face', 'error': 'Face model failed.',
    })
    prior = first.run()
    retry = MultimodalProcessingPipeline(first.video_id, source, artifact_dir=tmp_path / 'retry')
    # Fail the test even for calls wrapped by _timed_tool's Exception handler.
    for action in ('_extract_audio', '_generate_waveform', '_run_whisper', '_run_opensmile', '_run_pose', '_derive_gestures'):
        monkeypatch.setattr(retry, action, lambda *args: pytest.fail('A retained stage ran again'))
    return first.artifact_dir, prior, retry


def test_retry_runs_only_failed_face_and_preserves_waveform_bytes(failed_face_attempt, monkeypatch):
    directory, prior, retry = failed_face_attempt
    waveform_bytes = json.dumps(prior['waveform'], indent=2).encode()
    (directory / 'waveform.json').write_bytes(waveform_bytes)
    face = Mock(return_value={'status': 'completed', 'provider': 'face', 'frames': []})
    monkeypatch.setattr(retry, '_run_facial_expressions', face)
    result = retry.run(retry_from=directory)
    face.assert_called_once_with(retry.source_path)
    assert result['processing']['status'] == 'Completed'
    assert result['processing']['errors'] == []
    assert result['processing']['warnings'] == ['processor: Short audio']
    retained = {'pose', 'gestures', 'waveform', 'audio_features', 'transcripts'}
    assert set(result['processing']['reused_stages']) == retained
    for stage in retained:
        assert result[stage] == prior[stage]
    assert (retry.artifact_dir / 'waveform.json').read_bytes() == waveform_bytes
    assert json.loads((directory / 'processing.json').read_text()) == prior


def test_retry_runs_failed_pose_and_skipped_gesture_dependency(failed_face_attempt, monkeypatch):
    directory, prior, retry = failed_face_attempt
    prior['pose'] = {'status': 'failed', 'error': 'Pose failed.'}
    prior['gestures'] = {'status': 'skipped', 'reason': 'Pose landmarks are unavailable', 'duration_seconds': 0.0}
    prior['processing']['stage_summary'].update(pose='failed', gestures='skipped')
    (directory / 'processing.json').write_text(json.dumps(prior))
    pose = Mock(return_value={'status': 'completed', 'frames': []})
    gestures = Mock(return_value={'status': 'completed', 'events': []})
    monkeypatch.setattr(retry, '_run_pose', pose)
    monkeypatch.setattr(retry, '_derive_gestures', gestures)
    monkeypatch.setattr(retry, '_run_facial_expressions', lambda _: prior['facial_expressions'])
    result = retry.run(retry_from=directory)
    pose.assert_called_once_with(retry.source_path)
    gestures.assert_called_once_with(result['pose'])
    assert result['processing']['stage_summary']['gestures'] == 'completed'
    assert result['processing']['status'] == 'Failed'
    assert result['processing']['errors'] == ['face: Face model failed.']


@pytest.mark.parametrize('damage', ['video', 'stage', 'stage_status', 'timestamp', 'missing_waveform', 'wrong_waveform', 'missing_result'])
def test_retry_rejects_mismatched_or_damaged_source(failed_face_attempt, damage):
    directory, prior, retry = failed_face_attempt
    processing_file = directory / 'processing.json'
    if damage == 'video':
        prior['video_id'] = 'another-video'
    elif damage == 'stage':
        del prior['transcripts']['segments']
    elif damage == 'stage_status':
        prior['processing']['stage_summary']['pose'] = 'failed'
    elif damage == 'timestamp':
        prior['transcripts']['segments'][0]['start_seconds'] = 3
    elif damage == 'missing_waveform':
        (directory / 'waveform.json').unlink()
    elif damage == 'wrong_waveform':
        (directory / 'waveform.json').write_text('{}')
    processing_file.write_text(json.dumps(prior))
    if damage == 'missing_result':
        processing_file.unlink()
    with pytest.raises((ValueError, FileNotFoundError)):
        retry.run(retry_from=directory)
    assert not (retry.artifact_dir / 'processing.json').exists()


def test_modality_timeline_accepts_codec_rounding_tolerance():
    result = {
        'pose': {'frames': []},
        'facial_expressions': {'frames': []},
        'audio_features': {'windows': [{'start_seconds': 0.0, 'end_seconds': 19.4986875}]},
        'transcripts': {'segments': []},
        'gestures': {'events': []},
    }

    assert validate_modality_timeline(result, 19.431133) == []


@pytest.fixture
def descriptor_model(monkeypatch):
    """Provide deterministic 10 ms descriptors without installing the ML model in unit CI."""
    def process_signal(signal, rate):
        samples = np.arange(0, len(signal), rate // 100)
        starts = [timedelta(seconds=int(i) / rate) for i in samples]
        return SimpleNamespace(
            columns=['test_amplitude'], to_numpy=lambda: signal[samples, None],
            index=SimpleNamespace(get_level_values=lambda key: starts),
        )

    model = Mock()
    model.process_signal.side_effect = process_signal
    package = SimpleNamespace(
        __version__='test', Smile=Mock(return_value=model),
        FeatureSet=SimpleNamespace(eGeMAPSv02='eGeMAPSv02'),
        FeatureLevel=SimpleNamespace(LowLevelDescriptors='lld'),
    )
    monkeypatch.setitem(sys.modules, 'opensmile', package)
    return model


def write_acoustic_samples(path, samples):
    with wave.open(str(path), 'wb') as audio:
        audio.setparams((1, 2, 16000, 0, 'NONE', ''))
        audio.writeframes(np.asarray(samples, dtype='<i2').tobytes())


def test_nonoverlapping_acoustic_segments_retrieve_distinct_windows_on_vfr_timeline(tmp_path, descriptor_model):
    from backend.app.services.frame_timing import FrameTimeline

    source = tmp_path / 'three-levels.wav'
    write_acoustic_samples(source, np.repeat([1024, 4096, 8192], [16000, 16000, 1600]))
    audio = MultimodalProcessingPipeline._run_opensmile(source)
    # A boundary inside a displayed frame must include that frame in both adjacent windows.
    # Here the final PCM sample straddles the exact video EOF by less than one sample.
    timeline = FrameTimeline(np.array([0, .6, .95, 1.4, 1.92, 2, 2.05]), duration=2.09999)
    result = {'audio_features': audio, 'transcripts': {}, 'timeline_alignment': {}}
    MultimodalProcessingPipeline._align_to_frames(result, timeline)
    windows = audio['windows']
    assert [w['values']['test_amplitude'] for w in windows] == [1/32, 1/8, 1/4]
    assert [(w['start_seconds'], w['end_seconds']) for w in windows] == [(0, 1), (1, 2), (2, timeline.end_time)]
    assert [(w['start_frame'], w['end_frame']) for w in windows] == [(0, 3), (2, 5), (5, 7)]
    first_segment = [w for w in windows if w['start_frame'] < 1 and w['end_frame'] > 0]
    last_segment = [w for w in windows if w['start_frame'] < 7 and w['end_frame'] > 6]
    assert first_segment == [windows[0]]
    assert last_segment == [windows[-1]]
    assert descriptor_model.process_signal.call_count == 1


def test_batched_windows_keep_short_tail_and_ignore_adjacent_context(tmp_path, descriptor_model):
    source = tmp_path / 'batch-boundary.wav'
    write_acoustic_samples(source, np.repeat([1024, 8192], [30 * 16000, 16800]))
    audio = MultimodalProcessingPipeline._run_opensmile(source)
    windows = audio['windows']
    assert len(windows) == 31
    assert windows[-2]['values'] == {'test_amplitude': 1/32}
    assert windows[-1] == {'start_seconds': 30, 'end_seconds': 31.05, 'values': {'test_amplitude': 1/4}}
    # One native extraction for many windows; the second batch does not reread the entire signal.
    assert [len(call.args[0]) for call in descriptor_model.process_signal.call_args_list] == [481600, 18400]


@pytest.mark.parametrize('sample_count', [0, 1, 1599])
def test_acoustic_stream_too_short_is_an_explicit_skip(tmp_path, descriptor_model, sample_count):
    source = tmp_path / 'short.wav'
    write_acoustic_samples(source, np.zeros(sample_count))
    audio = MultimodalProcessingPipeline._run_opensmile(source)
    assert audio['status'] == 'skipped' and '100 ms' in audio['reason']
    assert audio['windows'] == []
    descriptor_model.process_signal.assert_not_called()


def test_nonfinite_acoustic_values_report_failure(tmp_path, descriptor_model):
    source = tmp_path / 'invalid.wav'
    write_acoustic_samples(source, np.zeros(16000))
    descriptor_model.process_signal.side_effect = None
    descriptor_model.process_signal.return_value.to_numpy.return_value = np.array([[np.nan]])
    with pytest.raises(ValueError, match='non-finite'):
        MultimodalProcessingPipeline._run_opensmile(source)
