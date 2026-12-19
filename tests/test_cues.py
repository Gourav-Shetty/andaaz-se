"""Tests for cue moment extraction and burst timestamp generation."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from src.cues import CueMoment, burst_timestamps, extract_cue_moments
from src.transcript import ParsedTranscript, Word


def _parsed(texts, start=0.0, gap=0.6):
    words, t = [], start
    for text in texts:
        words.append(Word(text=text, start_sec=t, end_sec=t + 0.5, confidence=1.0))
        t += gap
    return ParsedTranscript(full_text=" ".join(texts), words=words, duration_sec=t, language="hi-IN")


def test_quantity_token_makes_a_moment_anchored_at_the_token():
    parsed = _parsed(["ab", "thoda", "sa", "ghee", "daalo"])
    moments = extract_cue_moments(parsed)
    assert len(moments) == 1
    assert moments[0].kind == "quantity"
    assert moments[0].anchor_sec == parsed.words[1].start_sec


def test_adjacent_tokens_merge_into_one_moment():
    parsed = _parsed(["thoda", "sa", "namak"])
    assert len(extract_cue_moments(parsed)) == 1


def test_caps_the_number_of_moments():
    parsed = _parsed(["thoda"] * 10, start=0.0, gap=2.0)  # 2s spacing = separate utterances
    assert len(extract_cue_moments(parsed, max_moments=6)) == 6


def test_no_words_no_moments():
    empty = ParsedTranscript(full_text="", words=[], duration_sec=0.0, language="hi-IN")
    assert extract_cue_moments(empty) == []


def test_burst_timestamps_are_clamped_and_deduped():
    moment = CueMoment(phrase="thoda sa", start_sec=0.0, end_sec=1.0, anchor_sec=0.5, kind="quantity")
    assert burst_timestamps(moment, duration_sec=10.0) == [0.0, 0.5, 2.0]
    late = CueMoment(phrase="x", start_sec=9.0, end_sec=10.0, anchor_sec=9.5, kind="quantity")
    assert burst_timestamps(late, duration_sec=10.0) == [8.5, 9.5, 9.9]
