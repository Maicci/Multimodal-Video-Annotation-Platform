import json
import struct
import wave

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
    import app.services.multimodal_processing as module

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
def test_modality_timeline_accepts_codec_rounding_tolerance():
    result = {
        'pose': {'frames': []},
        'facial_expressions': {'frames': []},
        'audio_features': {'windows': [{'start_seconds': 0.0, 'end_seconds': 19.4986875}]},
        'transcripts': {'segments': []},
        'gestures': {'events': []},
    }

    assert validate_modality_timeline(result, 19.431133) == []