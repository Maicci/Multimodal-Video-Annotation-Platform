"""Traditional benchmark summaries kept separate from human annotations."""

from __future__ import annotations

import json
import os
import urllib.request
from typing import Iterable


def extractive_summary(transcript_segments: Iterable[dict], max_sentences: int = 5) -> dict:
    """Build an extractive summary by selecting the longest transcript segments."""
    segments = [
        segment for segment in transcript_segments
        if str(segment.get("text", "")).strip()
    ]
    selected = sorted(
        segments,
        key=lambda segment: float(segment.get("end_seconds", 0)) - float(segment.get("start_seconds", 0)),
        reverse=True,
    )[:max_sentences]
    selected.sort(key=lambda segment: float(segment.get("start_seconds", 0)))
    summary = " ".join(str(segment["text"]).strip() for segment in selected)
    return {
        "method": "extractive",
        "provider": "longest-transcript-segments",
        "model": "none",
        "configuration": {"max_sentences": max_sentences},
        "summary": summary,
        "source_segment_count": len(segments),
        "selected_segment_count": len(selected),
    }


def build_automatic_summaries(transcript_segments: Iterable[dict]) -> dict:
    """Build extractive and optional abstractive summaries; never return human fields."""
    segments = list(transcript_segments)
    return {
        "type": "whole_video_automatic_summary",
        "traditional": extractive_summary(segments),
        "llm": llm_summary(segments),
    }


def llm_summary_disabled(reason: str = "LLM summarization provider not configured") -> dict:
    """Return an explicit non-result instead of mixing benchmark output into human fields."""
    return {
        "method": "abstractive",
        "provider": os.getenv("LLM_SUMMARY_PROVIDER", "disabled"),
        "model": os.getenv("LLM_SUMMARY_MODEL", "not-configured"),
        "status": "failed",
        "error": reason,
        "summary": None,
    }


def llm_summary(transcript_segments: Iterable[dict], timeout_seconds: float = 30.0) -> dict:
    """Request an abstractive whole-video summary from an OpenAI-compatible endpoint."""
    endpoint = os.getenv("LLM_SUMMARY_ENDPOINT", "").rstrip("/")
    model = os.getenv("LLM_SUMMARY_MODEL", "")
    api_key = os.getenv("LLM_SUMMARY_API_KEY", "")
    if not endpoint or not model:
        return llm_summary_disabled(
            "Set LLM_SUMMARY_ENDPOINT and LLM_SUMMARY_MODEL to enable LLM summarization."
        )

    transcript = "\n".join(
        f"[{float(segment.get('start_seconds', 0)):.1f}-{float(segment.get('end_seconds', 0)):.1f}] "
        f"{str(segment.get('text', '')).strip()}"
        for segment in transcript_segments
        if str(segment.get("text", "")).strip()
    )
    prompt = (
        "Write a concise whole-video abstractive summary from this timestamped transcript. "
        "Do not invent details, and preserve uncertain statements.\n\n" + transcript
    )
    request_body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.2,
    }).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    try:
        request = urllib.request.Request(
            endpoint if endpoint.endswith("/chat/completions") else endpoint + "/chat/completions",
            data=request_body,
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
            payload = json.loads(response.read().decode("utf-8"))
        summary = payload["choices"][0]["message"]["content"].strip()
        return {
            "method": "abstractive",
            "provider": os.getenv("LLM_SUMMARY_PROVIDER", "openai-compatible"),
            "model": model,
            "configuration": {"temperature": 0.2, "timeout_seconds": timeout_seconds},
            "status": "completed",
            "summary": summary,
        }
    except Exception as error:
        return {
            "method": "abstractive",
            "provider": os.getenv("LLM_SUMMARY_PROVIDER", "openai-compatible"),
            "model": model,
            "configuration": {"temperature": 0.2, "timeout_seconds": timeout_seconds},
            "status": "failed",
            "error": f"{type(error).__name__}: {str(error)[:1000]}",
            "summary": None,
        }
