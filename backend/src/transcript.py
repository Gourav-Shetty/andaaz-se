"""Parse Amazon Transcribe hi-IN JSON and build overlapping timestamped chunks."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


SENTENCE_ENDINGS = {".", "!", "?", "।", "॥"}
NO_SPACE_BEFORE = {".", ",", "!", "?", ";", ":", "।", "॥", ")", "]", "”", "’"}


@dataclass(frozen=True)
class Word:
    text: str
    start_sec: float
    end_sec: float
    confidence: float = 1.0
    punctuation: str = ""

    @property
    def display(self) -> str:
        return f"{self.text}{self.punctuation}"


@dataclass(frozen=True)
class Utterance:
    text: str
    start_sec: float
    end_sec: float
    words: list[Word] = field(default_factory=list)


@dataclass(frozen=True)
class TranscriptChunk:
    index: int
    start_sec: float
    end_sec: float
    utterances: list[Utterance]
    text: str
    rendered_text: str


@dataclass(frozen=True)
class ParsedTranscript:
    full_text: str
    words: list[Word]
    duration_sec: float
    language: str = "hi-IN"


def format_timestamp(seconds: float) -> str:
    """Format seconds as MM:SS.d for LLM grounding."""
    clamped = max(0.0, float(seconds))
    mins = int(clamped // 60)
    secs = clamped - mins * 60
    return f"{mins:02d}:{secs:04.1f}"


def parse_transcribe_json(payload: dict[str, Any]) -> ParsedTranscript:
    """Convert an Amazon Transcribe output JSON object into timed words."""
    results = payload.get("results") or {}
    items = results.get("items") or []
    language = results.get("language_code") or payload.get("languageCode") or "hi-IN"

    words: list[Word] = []
    for item in items:
        item_type = item.get("type")
        alternatives = item.get("alternatives") or []
        content = (alternatives[0].get("content") if alternatives else "") or ""
        if not content:
            continue

        if item_type == "punctuation":
            if words:
                prev = words[-1]
                words[-1] = Word(
                    text=prev.text,
                    start_sec=prev.start_sec,
                    end_sec=prev.end_sec,
                    confidence=prev.confidence,
                    punctuation=prev.punctuation + content,
                )
            continue

        if "start_time" not in item or "end_time" not in item:
            continue

        start_sec = float(item["start_time"])
        end_sec = max(start_sec, float(item["end_time"]))
        confidence = float(alternatives[0].get("confidence") or 1.0)
        words.append(Word(text=content, start_sec=start_sec, end_sec=end_sec, confidence=confidence))

    transcripts = results.get("transcripts") or []
    raw_full = (transcripts[0].get("transcript") if transcripts else "") or ""
    full_text = raw_full.strip() if raw_full.strip() else " ".join(w.display for w in words).strip()
    duration_sec = words[-1].end_sec if words else 0.0

    return ParsedTranscript(
        full_text=full_text,
        words=words,
        duration_sec=duration_sec,
        language=str(language),
    )


def _join_words(words: list[Word]) -> str:
    parts: list[str] = []
    for word in words:
        token = word.display
        if parts and token in NO_SPACE_BEFORE:
            parts[-1] = parts[-1] + token
        else:
            parts.append(token)
    return " ".join(parts).strip()


def group_utterances(
    words: list[Word],
    pause_threshold_sec: float = 1.2,
    max_utterance_sec: float = 14.0,
) -> list[Utterance]:
    """Group timed words into natural utterances using punctuation and pauses."""
    if not words:
        return []

    utterances: list[Utterance] = []
    bucket: list[Word] = []

    for idx, word in enumerate(words):
        if bucket:
            prev = bucket[-1]
            pause = word.start_sec - prev.end_sec
            span = word.end_sec - bucket[0].start_sec
            if pause >= pause_threshold_sec or span >= max_utterance_sec:
                utterances.append(
                    Utterance(
                        text=_join_words(bucket),
                        start_sec=bucket[0].start_sec,
                        end_sec=bucket[-1].end_sec,
                        words=list(bucket),
                    )
                )
                bucket = []

        bucket.append(word)
        ends_sentence = any(ch in SENTENCE_ENDINGS for ch in word.punctuation)
        if ends_sentence and idx < len(words) - 1:
            utterances.append(
                Utterance(
                    text=_join_words(bucket),
                    start_sec=bucket[0].start_sec,
                    end_sec=bucket[-1].end_sec,
                    words=list(bucket),
                )
            )
            bucket = []

    if bucket:
        utterances.append(
            Utterance(
                text=_join_words(bucket),
                start_sec=bucket[0].start_sec,
                end_sec=bucket[-1].end_sec,
                words=list(bucket),
            )
        )

    return utterances


def _render_utterances(utterances: list[Utterance]) -> str:
    return "\n".join(
        f"[{format_timestamp(u.start_sec)} - {format_timestamp(u.end_sec)}] {u.text}"
        for u in utterances
    )


def chunk_transcript(
    parsed: ParsedTranscript,
    chunk_seconds: float = 30.0,
    overlap_seconds: float = 5.0,
) -> list[TranscriptChunk]:
    """Split a parsed transcript into overlapping time windows anchored by utterance timestamps."""
    if chunk_seconds <= 0:
        raise ValueError("chunk_seconds must be positive")
    if overlap_seconds < 0 or overlap_seconds >= chunk_seconds:
        raise ValueError("overlap_seconds must satisfy 0 <= overlap_seconds < chunk_seconds")

    utterances = group_utterances(parsed.words)
    if not utterances:
        if parsed.full_text:
            single = Utterance(text=parsed.full_text, start_sec=0.0, end_sec=parsed.duration_sec)
            return [
                TranscriptChunk(
                    index=0,
                    start_sec=0.0,
                    end_sec=parsed.duration_sec,
                    utterances=[single],
                    text=parsed.full_text,
                    rendered_text=_render_utterances([single]),
                )
            ]
        return []

    chunks: list[TranscriptChunk] = []
    start_idx = 0
    total = len(utterances)

    while start_idx < total:
        window_start = utterances[start_idx].start_sec
        window_limit = window_start + chunk_seconds
        end_idx = start_idx

        while end_idx < total:
            candidate = utterances[end_idx]
            if end_idx == start_idx or candidate.end_sec <= window_limit:
                end_idx += 1
            else:
                break

        selected = utterances[start_idx:end_idx]
        chunk_start = selected[0].start_sec
        chunk_end = selected[-1].end_sec

        chunks.append(
            TranscriptChunk(
                index=len(chunks),
                start_sec=round(chunk_start, 2),
                end_sec=round(chunk_end, 2),
                utterances=selected,
                text=" ".join(u.text for u in selected).strip(),
                rendered_text=_render_utterances(selected),
            )
        )

        if end_idx >= total:
            break

        # Walk back up to overlap_seconds, while guaranteeing strict forward progress.
        overlap_cutoff = chunk_end - overlap_seconds
        next_start = end_idx
        while next_start - 1 > start_idx and utterances[next_start - 1].end_sec > overlap_cutoff:
            next_start -= 1
        start_idx = max(next_start, start_idx + 1)

    return chunks
