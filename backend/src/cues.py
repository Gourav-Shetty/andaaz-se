"""Cue moment extraction from Hinglish cooking narration.

A cue moment is a spoken phrase worth seeing: a vague quantity ("thoda sa"),
a sensory/visual cue ("jab chamak aa jaye"), or a cooking action ("daalo").
The browser captures a short burst of video keyframes around each anchor so
Bedrock Vision can decode gestures the microphone cannot capture.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Literal

from .transcript import ParsedTranscript, group_utterances

CueMomentKind = Literal["quantity", "visual", "action"]

QUANTITY_TOKENS = frozenset(
    {
        "thoda",
        "thodi",
        "sa",
        "andaaz",
        "andaz",
        "mutthi",
        "chutki",
        "swad",
        "anusaar",
        "थोड़ा",
        "थोड़ी",
        "सा",
        "अंदाज़",
        "अंदाज",
        "मुट्ठी",
        "चुटकी",
        "स्वाद",
        "अनुसार",
        "स्वादानुसार",
    }
)

VISUAL_TOKENS = frozenset(
    {
        "chamak",
        "garam",
        "sek",
        "pak",
        "sunehra",
        "brown",
        "jab",
        "dekho",
        "kadhai",
        "छमक",
        "चमक",
        "गरम",
        "पक",
        "सुनहरा",
        "जब",
        "देखो",
        "कढ़ाई",
    }
)

ACTION_TOKENS = frozenset(
    {
        "daalo",
        "boil",
        "fry",
        "bhuno",
        "bhoono",
        "tadka",
        "daal",
        "डालो",
        "उबालो",
        "भूनो",
        "तड़का",
    }
)

_KIND_PRIORITY: dict[CueMomentKind, int] = {"quantity": 3, "visual": 2, "action": 1}
_BURST_OFFSETS: tuple[float, ...] = (-1.0, 0.0, 1.5)


@dataclass(frozen=True)
class CueMoment:
    """One spoken moment worth capturing video frames around."""

    phrase: str
    start_sec: float
    end_sec: float
    anchor_sec: float
    kind: CueMomentKind

    def to_dict(self) -> dict[str, Any]:
        return {
            "phrase": self.phrase,
            "startSec": self.start_sec,
            "endSec": self.end_sec,
            "anchorSec": self.anchor_sec,
            "kind": self.kind,
        }


def _normalize(token: str) -> str:
    return token.strip(".,!?;:\"'()[]{}।…-").lower()


def _classify(token: str) -> CueMomentKind | None:
    if token in QUANTITY_TOKENS:
        return "quantity"
    if token in VISUAL_TOKENS:
        return "visual"
    if token in ACTION_TOKENS:
        return "action"
    return None


def extract_cue_moments(parsed: ParsedTranscript, *, max_moments: int = 6) -> list[CueMoment]:
    """Return up to max_moments spoken moments, each anchored at its first cue token."""
    moments: list[CueMoment] = []
    for utterance in group_utterances(parsed.words):
        best_kind: CueMomentKind | None = None
        best_anchor: float | None = None
        for word in utterance.words:
            kind = _classify(_normalize(word.text))
            if kind is None:
                continue
            if best_kind is None or _KIND_PRIORITY[kind] > _KIND_PRIORITY[best_kind]:
                best_kind = kind
                best_anchor = word.start_sec
        if best_kind is None or best_anchor is None:
            continue
        moments.append(
            CueMoment(
                phrase=utterance.text[:80],
                start_sec=round(utterance.start_sec, 2),
                end_sec=round(utterance.end_sec, 2),
                anchor_sec=round(best_anchor, 2),
                kind=best_kind,
            )
        )

    merged: list[CueMoment] = []
    for moment in moments:
        if merged and moment.start_sec <= merged[-1].end_sec:
            prev = merged[-1]
            kind = moment.kind if _KIND_PRIORITY[moment.kind] > _KIND_PRIORITY[prev.kind] else prev.kind
            merged[-1] = replace(
                prev,
                end_sec=max(prev.end_sec, moment.end_sec),
                anchor_sec=min(prev.anchor_sec, moment.anchor_sec),
                kind=kind,
            )
        else:
            merged.append(moment)

    merged.sort(key=lambda m: m.anchor_sec)
    return merged[:max_moments]


def burst_timestamps(
    moment: CueMoment,
    duration_sec: float,
    *,
    offsets: tuple[float, ...] = _BURST_OFFSETS,
) -> list[float]:
    """Timestamps around the anchor, clamped to the clip and deduped in order."""
    upper = max(0.0, float(duration_sec) - 0.1)
    out: list[float] = []
    for offset in offsets:
        t = round(min(max(moment.anchor_sec + offset, 0.0), upper), 2)
        if t not in out:
            out.append(t)
    return out
