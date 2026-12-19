"""Tests for burst-aware keyframe selection per transcript chunk."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from src.agent import select_chunk_frames
from src.schema import FrameRef
from src.transcript import TranscriptChunk


def _chunk(start=0.0, end=30.0):
    return TranscriptChunk(index=0, start_sec=start, end_sec=end, utterances=[], text="", rendered_text="")


def test_burst_frames_survive_the_cap_intact():
    frames = [FrameRef(key=f"u/frame_{i:03d}.jpg", timestamp_sec=i * 7.5) for i in range(12)]
    burst = [
        FrameRef(key=f"b/frame_{i}.jpg", timestamp_sec=14.0 + off, cue_phrase="thoda sa", burst_group="cue-14.0")
        for i, off in enumerate((-1.0, 0.0, 1.5))
    ]
    selected = select_chunk_frames(_chunk(), frames + burst)
    assert {f.key for f in burst} <= {f.key for f in selected}
    assert len([f for f in selected if f.burst_group is None]) <= 4
    assert len(selected) <= 10


def test_uniform_sampling_unchanged_without_bursts():
    frames = [FrameRef(key=f"u/{i}.jpg", timestamp_sec=i) for i in range(10)]
    assert len(select_chunk_frames(_chunk(), frames)) == 4
