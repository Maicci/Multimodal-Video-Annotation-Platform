"""Whole-video benchmark behavior at the chat-completions provider boundary."""
import io
import json
from types import SimpleNamespace

import pytest

from app.services import automatic_summary_service as summaries


TRANSCRIPT = [
    {"start_seconds": 0.0, "end_seconds": 1.5, "text": "The student opens the blue folder."},
    {"start_seconds": 2.0, "end_seconds": 3.0, "text": "They read the instructions."},
    {"start_seconds": 3.2, "end_seconds": 5.0, "text": "The group starts the exercise."},
]


def completion(content):
    """Encode the response envelope returned by a chat-completions server."""
    return json.dumps({"choices": [{"message": {"role": "assistant", "content": content}}]}).encode()


class BoundedResponse(io.BytesIO):
    def read(self, size=-1):
        assert 0 < size <= 64 * 1024 + 1, "The provider body must be read with a byte limit"
        return super().read(size)


@pytest.fixture
def provider(monkeypatch):
    monkeypatch.setenv("LLM_SUMMARY_ENDPOINT", "http://127.0.0.1:8009/v1")
    monkeypatch.setenv("LLM_SUMMARY_MODEL", "fixture-model")
    monkeypatch.setenv("LLM_SUMMARY_PROVIDER", "test-provider")
    monkeypatch.delenv("LLM_SUMMARY_API_KEY", raising=False)
    calls = []

    def install(*responses):
        remaining = iter(responses)

        def open_request(request, timeout):
            assert request.full_url == "http://127.0.0.1:8009/v1/chat/completions"
            assert request.get_method() == "POST"
            assert not request.has_header("Authorization")
            body = json.loads(request.data)
            calls.append((body, timeout))
            reply = next(remaining)
            if isinstance(reply, Exception):
                raise reply
            return BoundedResponse(reply)

        monkeypatch.setattr(summaries.urllib.request, "build_opener", lambda *_: SimpleNamespace(open=open_request))
        return calls

    return install


def test_four_methods_keep_provider_selection_grounded_in_source(provider):
    spoken = [TRANSCRIPT[0], {"start_seconds": 1.5, "end_seconds": 1.6, "text": "  "}, *TRANSCRIPT[1:]]
    abstractive_text = "Students read instructions and begin a group exercise."
    calls = provider(completion(abstractive_text), completion("[3, 0]"))
    results = summaries.build_automatic_summaries(spoken, language="en")

    for name in ("traditional", "traditional_abstractive", "llm", "llm_extractive"):
        result = results[name]
        assert result["status"] == "completed", (name, result)
        assert result["summary"] and result["configuration"]
        assert result["provider"] and result["model"]
    assert results["llm"]["summary"] == abstractive_text
    assert results["llm"]["model"] == results["llm_extractive"]["model"] == "fixture-model"
    selected = results["llm_extractive"]
    assert selected["method"] == "extractive"
    assert selected["summary"] == f"{spoken[0]['text']} {spoken[3]['text']}"
    assert selected["source_segments"] == [
        {"index": i, "start_seconds": spoken[i]["start_seconds"], "end_seconds": spoken[i]["end_seconds"]}
        for i in [0, 3]
    ]
    traditional = results["traditional_abstractive"]
    assert traditional["method"] == "abstractive"
    assert traditional["summary"] != results["traditional"]["summary"]
    assert len(calls) == 2
    for body, timeout in calls:
        assert body["model"] == "fixture-model"
        assert timeout > 0
        assert spoken[3]["text"] in json.dumps(body["messages"])


@pytest.mark.parametrize("selection", [
    "A different invented sentence.", '{"indices":[0],"text":"A different sentence."}',
    "[3]", "[-1]", "[1,1]", '["1"]', "[1.5]", "[true]", "[]", "", "[1]",
], ids=["invented", "untrusted-object", "out-of-range", "negative", "duplicate", "string",
        "noninteger", "boolean", "empty-list", "empty-content", "unoffered-blank"])
def test_invalid_extractive_selection_fails_only_that_method(provider, selection):
    transcript = [TRANSCRIPT[0], {"start_seconds": 2, "end_seconds": 3, "text": " "}, TRANSCRIPT[2]]
    provider(completion("A group starts an exercise."), completion(selection))
    bundle = summaries.build_automatic_summaries(transcript, language="en")
    rejected = bundle["llm_extractive"]
    assert rejected["status"] == "failed"
    assert rejected["summary"] is None
    assert rejected["error"]
    assert bundle["traditional"]["status"] == bundle["traditional_abstractive"]["status"] == "completed"
    assert bundle["llm"]["summary"] == "A group starts an exercise."


@pytest.mark.parametrize("transcript", [
    [{"start_seconds": i, "end_seconds": i + .5, "text": "Discuss the project."} for i in range(129)],
    [{"start_seconds": i, "end_seconds": i + .5, "text": "Information. " * 20} for i in range(64)],
], ids=["too-many-segments", "too-many-characters"])
def test_provider_input_limits_keep_the_source_local(provider, transcript):
    calls = provider()
    results = summaries.build_automatic_summaries(transcript, language="en")
    assert calls == []
    for name in ("llm", "llm_extractive"):
        assert results[name]["status"] == "failed"
        assert results[name]["summary"] is None
    assert results["traditional"]["status"] == "completed"


def test_source_selection_over_summary_limit_is_rejected_without_truncating_the_quote(provider):
    transcript = [{"start_seconds": 0, "end_seconds": 1, "text": "information " * 400}]
    provider(completion("The speaker repeats one word."), completion("[0]"))
    bundle = summaries.build_automatic_summaries(transcript, language="en")
    for name in ("traditional", "llm_extractive"):
        assert bundle[name]["status"] == "failed"
        assert bundle[name]["summary"] is None
    assert bundle["traditional_abstractive"]["status"] == bundle["llm"]["status"] == "completed"


@pytest.mark.parametrize("reply", [
    completion("X" * 4001),
    # Padding is legitimate JSON whitespace but puts the transport body above 64 KiB.
    completion("Otherwise valid abstract.") + b" " * (64 * 1024),
    TimeoutError("simulated provider timeout"),
    completion("  "),
    b'{"choices":[]}',
], ids=["output-text-cap", "response-byte-cap", "timeout", "empty-output", "missing-choice"])
def test_abstractive_provider_failure_preserves_other_methods(provider, reply):
    calls = provider(reply, completion("[0]"))
    bundle = summaries.build_automatic_summaries(TRANSCRIPT, language="en")
    assert len(calls) == 2
    assert bundle["llm"]["status"] == "failed"
    assert bundle["llm"]["error"] and bundle["llm"]["summary"] is None
    assert bundle["llm_extractive"]["summary"] == TRANSCRIPT[0]["text"]
    assert bundle["traditional"]["status"] == bundle["traditional_abstractive"]["status"] == "completed"


@pytest.mark.parametrize("language", ["fi", None])
def test_traditional_abstraction_records_unsupported_language(provider, language):
    calls = provider(completion("A group starts an exercise."), completion("[2]"))
    bundle = summaries.build_automatic_summaries(TRANSCRIPT, language=language)
    result = bundle["traditional_abstractive"]
    assert result["status"] == "unsupported"
    assert result["summary"] is None
    assert result.get("reason") or result.get("error")
    assert bundle["llm"]["status"] == bundle["llm_extractive"]["status"] == "completed"
    assert len(calls) == 2


def test_no_speech_skips_all_methods_without_provider_io(provider):
    calls = provider()
    bundle = summaries.build_automatic_summaries([{"text": "   ", "start_seconds": 0, "end_seconds": 1}], language="en")
    for name in ("traditional", "traditional_abstractive", "llm", "llm_extractive"):
        assert bundle[name]["status"] == "skipped"
        assert bundle[name]["summary"] is None
    assert calls == []


def test_extractive_selection_count_is_bounded_even_for_valid_indices(provider):
    transcript = [{"start_seconds": i, "end_seconds": i + .5, "text": f"Speaking passage {i}."} for i in range(6)]
    provider(completion("Six spoken passages."), completion("[0,1,2,3,4,5]"))
    bundle = summaries.build_automatic_summaries(transcript, language="en")
    assert bundle["llm_extractive"]["status"] == "failed"
    assert bundle["llm_extractive"]["summary"] is None
    assert bundle["llm"]["status"] == "completed"


def test_unconfigured_provider_preserves_the_traditional_benchmarks(provider, monkeypatch):
    calls = provider()
    monkeypatch.delenv("LLM_SUMMARY_ENDPOINT")
    bundle = summaries.build_automatic_summaries(TRANSCRIPT, language="en")
    for name in ("llm", "llm_extractive"):
        assert bundle[name]["status"] == "failed"
        assert bundle[name]["summary"] is None
    assert bundle["traditional"]["status"] == bundle["traditional_abstractive"]["status"] == "completed"
    assert calls == []
