"""Tests for Amazon Transcribe hi-IN JSON parsing and overlapping chunking."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from src.transcript import chunk_transcript, format_timestamp, group_utterances, parse_transcribe_json

FIXTURE_PATH = ROOT / "tests" / "fixtures" / "gajar_halwa_transcript.json"


def load_fixture() -> dict:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def test_parse_transcribe_json_preserves_devanagari_punctuation_and_timestamps():
    parsed = parse_transcribe_json(load_fixture())
    assert parsed.language == "hi-IN"
    assert parsed.duration_sec > 90.0
    assert len(parsed.words) > 100
    assert parsed.words[0].start_sec == pytest.approx(0.4, abs=0.01)
    assert any("।" in w.punctuation for w in parsed.words)
    assert "गाजर" in parsed.full_text
    assert "medium low flame" in parsed.full_text


def test_group_utterances_splits_on_danda_and_pauses():
    parsed = parse_transcribe_json(load_fixture())
    utterances = group_utterances(parsed.words)
    assert len(utterances) >= 8
    for prev, curr in zip(utterances, utterances[1:]):
        assert curr.start_sec >= prev.start_sec
        assert prev.end_sec >= prev.start_sec


def test_chunk_transcript_creates_overlapping_windows_with_anchors():
    parsed = parse_transcribe_json(load_fixture())
    chunks = chunk_transcript(parsed, chunk_seconds=30.0, overlap_seconds=5.0)
    assert 3 <= len(chunks) <= 6
    assert chunks[0].start_sec == pytest.approx(0.4, abs=0.05)
    assert chunks[-1].end_sec == pytest.approx(parsed.duration_sec, abs=0.05)
    assert "[00:00.4 -" in chunks[0].rendered_text
    # Ensure strict forward progress across chunk boundaries.
    for prev, curr in zip(chunks, chunks[1:]):
        assert curr.start_sec > prev.start_sec
        assert curr.end_sec >= prev.end_sec


def test_chunk_transcript_handles_empty_payload():
    parsed = parse_transcribe_json({"results": {"transcripts": [], "items": []}})
    assert parsed.words == []
    assert parsed.duration_sec == 0.0
    assert chunk_transcript(parsed) == []


def test_chunk_transcript_handles_single_long_utterance_without_infinite_loop():
    payload = {
        "results": {
            "language_code": "hi-IN",
            "transcripts": [{"transcript": "एक बहुत लंबा वाक्य"}],
            "items": [
                {
                    "start_time": str(i * 2.0),
                    "end_time": str(i * 2.0 + 1.5),
                    "alternatives": [{"confidence": "0.95", "content": f"word{i}"}],
                    "type": "pronunciation",
                }
                for i in range(25)
            ],
        }
    }
    parsed = parse_transcribe_json(payload)
    chunks = chunk_transcript(parsed, chunk_seconds=15.0, overlap_seconds=3.0)
    assert len(chunks) >= 2
    assert chunks[-1].end_sec == pytest.approx(49.5)


def test_format_timestamp_handles_minutes_and_negative_clamp():
    assert format_timestamp(-3.0) == "00:00.0"
    assert format_timestamp(75.34) == "01:15.3"


def test_chunk_transcript_rejects_invalid_window_params():
    parsed = parse_transcribe_json(load_fixture())
    with pytest.raises(ValueError):
        chunk_transcript(parsed, chunk_seconds=0)
    with pytest.raises(ValueError):
        chunk_transcript(parsed, chunk_seconds=20, overlap_seconds=20)
