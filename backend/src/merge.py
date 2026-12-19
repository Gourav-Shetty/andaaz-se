"""Deterministic normalization, deduplication, and merging for chunked recipe outputs."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Iterable, Optional

from .schema import ChunkExtraction, Cue, EditorialMerge, FrameRef, Ingredient, PipelineTrace, Recipe, Step

VAGUE_PATTERNS: tuple[str, ...] = (
    r"\bthod[ai]?\s*s[ai]?\b",
    r"\bandaaz\w*\b",
    r"\bandaz\w*\b",
    r"\bswad\s*anusaar\b",
    r"\bswaad\s*anusaar\b",
    r"\bhisab\s*se\b",
    r"\bhisaab\s*se\b",
    r"\bzara\s*s[ai]?\b",
    r"\bmutthi\s*bhar\b",
    r"\bchutki\s*bhar\b",
    r"\bhalka\s*s[ai]?\b",
    r"\bto\s*taste\b",
    r"\bas\s*needed\b",
    r"\bapprox\w*\b",
    r"\bpinch\b",
    r"\bsplash\b",
    r"\bdash\b",
    r"\bhandful\b",
    r"\babout\b",
    r"\blittle\s*bit\b",
    r"\bsome\b",
    r"थोड़ा",
    r"थोड़ी",
    r"थोड़े",
    r"अंदाज़",
    r"अंदाज",
    r"स्वाद",
    r"हिसाब",
    r"चुटकी",
    r"मुट्ठी",
    r"ज़रा",
    r"जरा",
)
_VAGUE_RE = re.compile("|".join(VAGUE_PATTERNS), re.IGNORECASE)

# Small high-precision alias map for common Hindi/English kitchen ingredients
_INGREDIENT_ALIASES: dict[str, str] = {
    "gajar": "carrot",
    "carrots": "carrot",
    "गाजर": "carrot",
    "ghee": "ghee",
    "clarified butter": "ghee",
    "घी": "ghee",
    "doodh": "milk",
    "dudh": "milk",
    "full cream milk": "milk",
    "दूध": "milk",
    "cheeni": "sugar",
    "chini": "sugar",
    "shakkar": "sugar",
    "चीनी": "sugar",
    "शक्कर": "sugar",
    "elaichi": "cardamom",
    "ilayachi": "cardamom",
    "green cardamom": "cardamom",
    "cardamom powder": "cardamom",
    "इलायची": "cardamom",
    "namak": "salt",
    "नमक": "salt",
    "pani": "water",
    "paani": "water",
    "पानी": "water",
    "tel": "oil",
    "तेल": "oil",
    "pyaz": "onion",
    "pyaaz": "onion",
    "प्याज": "onion",
    "प्याज़": "onion",
    "tamatar": "tomato",
    "टमाटर": "tomato",
    "adrak": "ginger",
    "अदरक": "ginger",
    "lahsun": "garlic",
    "lehsun": "garlic",
    "लहसुन": "garlic",
    "haldi": "turmeric",
    "हल्दी": "turmeric",
    "jeera": "cumin",
    "जीरा": "cumin",
    "badam": "almond",
    "almonds": "almond",
    "बादाम": "almond",
    "kaju": "cashew",
    "cashews": "cashew",
    "काजू": "cashew",
    "kishmish": "raisin",
    "raisins": "raisin",
    "किशमिश": "raisin",
    "pista": "pistachio",
    "pistachios": "pistachio",
    "पिस्ता": "pistachio",
    "khoya": "khoya",
    "mawa": "khoya",
    "खोया": "khoya",
    "मावा": "khoya",
    "malai": "cream",
    "मलाई": "cream",
}

_STOP_WORDS = {
    "the",
    "a",
    "an",
    "in",
    "into",
    "to",
    "and",
    "of",
    "for",
    "with",
    "on",
    "until",
    "then",
    "it",
    "is",
    "your",
    "from",
    "or",
    "at",
    "by",
    "that",
    "this",
}


def detect_approximate(
    amount: str,
    original_phrase: Optional[str] = None,
    original_roman: Optional[str] = None,
) -> bool:
    """Return True if the quantity text indicates an approximate / 'andaaz se' measure."""
    combined = f"{amount or ''} {original_phrase or ''} {original_roman or ''}".strip()
    if not combined:
        return True
    return bool(_VAGUE_RE.search(combined))


def _normalize_text(text: str) -> str:
    cleaned = re.sub(r"[^\w\s\u0900-\u097F]", " ", (text or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _content_tokens(text: str) -> set[str]:
    return {tok for tok in _normalize_text(text).split() if tok not in _STOP_WORDS and len(tok) > 1}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    union = a | b
    return len(a & b) / len(union)


def _overlap_ratio(start_a: float, end_a: float, start_b: float, end_b: float) -> float:
    overlap = max(0.0, min(end_a, end_b) - max(start_a, start_b))
    if overlap <= 0:
        return 0.0
    min_len = max(0.5, min(end_a - start_a, end_b - start_b))
    return overlap / min_len


def _ingredient_key(name: str) -> str:
    raw = (name or "").strip().lower()
    # Extract base name before parentheses plus any terms inside parentheses.
    candidates = [re.sub(r"\([^)]*\)", "", raw).strip()]
    candidates.extend(m.strip() for m in re.findall(r"\(([^)]*)\)", raw))
    for part in candidates:
        norm = _normalize_text(part)
        if not norm:
            continue
        if norm in _INGREDIENT_ALIASES:
            return _INGREDIENT_ALIASES[norm]
        singular = norm[:-1] if norm.endswith("s") and len(norm) > 3 else norm
        if singular in _INGREDIENT_ALIASES:
            return _INGREDIENT_ALIASES[singular]
    return _normalize_text(candidates[0] or raw)


def _has_numeric_amount(amount: str) -> bool:
    return bool(re.search(r"\d", amount or ""))


def _clean_redundant_parens(name: str) -> str:
    """Turn 'Paneer (paneer)' into 'Paneer' while preserving real translations like 'Salt (namak)'."""
    def _repl(match: re.Match[str]) -> str:
        inner = match.group(1).strip()
        outer_prefix = name[: match.start()].strip()
        if _normalize_text(inner) and _normalize_text(inner) == _normalize_text(outer_prefix):
            return ""
        return match.group(0)

    return re.sub(r"\s*\(([^)]+)\)", _repl, name).strip()


def consolidate_ingredients(ingredients: Iterable[Ingredient]) -> list[Ingredient]:
    """Deduplicate ingredients across chunks while preserving vague markers and Hindi quotes."""
    grouped: dict[str, Ingredient] = {}
    order: list[str] = []

    for item in ingredients:
        name = _clean_redundant_parens((item.name or "").strip())
        if not name:
            continue
        amount = (item.amount or "as needed").strip()
        is_approx = bool(item.approximate) or detect_approximate(amount, item.original_phrase, item.original_roman)
        normalized = Ingredient(
            name=name,
            amount=amount,
            approximate=is_approx,
            original_phrase=(item.original_phrase or "").strip() or None,
            original_roman=(item.original_roman or "").strip() or None,
            guidance=(item.guidance or "").strip() or None,
        )
        key = _ingredient_key(name)
        if not key:
            continue

        if key not in grouped:
            grouped[key] = normalized
            order.append(key)
            continue

        existing = grouped[key]
        # Prefer the richer display name (e.g. one that includes English + Hindi).
        chosen_name = existing.name
        if ("(" in normalized.name and "(" not in existing.name) or (
            len(normalized.name) > len(existing.name) and "(" in normalized.name
        ):
            chosen_name = normalized.name

        # Prefer a concrete measured quantity over a vague one; keep approx flag when still vague.
        if existing.approximate and not normalized.approximate and _has_numeric_amount(normalized.amount):
            chosen_amount = normalized.amount
            chosen_approx = False
        elif not existing.approximate and _has_numeric_amount(existing.amount):
            chosen_amount = existing.amount
            chosen_approx = False
        else:
            chosen_amount = (
                normalized.amount
                if _has_numeric_amount(normalized.amount) and not _has_numeric_amount(existing.amount)
                else existing.amount
            )
            chosen_approx = existing.approximate or normalized.approximate or detect_approximate(chosen_amount)

        chosen_phrase = existing.original_phrase or normalized.original_phrase
        chosen_roman = existing.original_roman or normalized.original_roman
        chosen_guidance = existing.guidance or normalized.guidance
        if not chosen_guidance and chosen_approx and normalized.guidance:
            chosen_guidance = normalized.guidance

        grouped[key] = Ingredient(
            name=chosen_name,
            amount=chosen_amount,
            approximate=chosen_approx,
            original_phrase=chosen_phrase,
            original_roman=chosen_roman,
            guidance=chosen_guidance,
        )

    return [grouped[k] for k in order]


def _merge_cues(first: list[Cue], second: list[Cue]) -> list[Cue]:
    seen: set[tuple[str, str]] = set()
    merged: list[Cue] = []
    for cue in (*first, *second):
        key = (cue.kind, _normalize_text(cue.english))
        hindi_key = (cue.kind, _normalize_text(cue.original_hindi))
        if key in seen or (cue.original_hindi and hindi_key in seen):
            continue
        seen.add(key)
        if cue.original_hindi:
            seen.add(hindi_key)
        merged.append(cue)
    return merged


def _merge_str_list(first: list[str], second: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in (*first, *second):
        cleaned = (item or "").strip()
        if not cleaned:
            continue
        key = _ingredient_key(cleaned) or _normalize_text(cleaned)
        if key in seen:
            continue
        seen.add(key)
        out.append(cleaned)
    return out


def _steps_are_duplicates(a: Step, b: Step) -> bool:
    time_overlap = _overlap_ratio(a.start_sec, a.end_sec, b.start_sec, b.end_sec)
    title_sim = _jaccard(_content_tokens(a.title), _content_tokens(b.title))
    action_sim = _jaccard(_content_tokens(a.action_english), _content_tokens(b.action_english))
    hindi_sim = _jaccard(_content_tokens(a.original_hindi), _content_tokens(b.original_hindi))

    if time_overlap >= 0.45 and (action_sim >= 0.42 or title_sim >= 0.5 or hindi_sim >= 0.5):
        return True
    if abs(a.start_sec - b.start_sec) <= 2.5 and (title_sim >= 0.4 or action_sim >= 0.4):
        return True
    if abs(a.start_sec - b.start_sec) <= 6.0 and _normalize_text(a.title) == _normalize_text(b.title):
        return True
    return False


def _combine_steps(primary: Step, duplicate: Step) -> Step:
    # Keep the more detailed English instruction while preserving cues/quotes from both.
    richer, other = (
        (duplicate, primary)
        if len(duplicate.action_english) > len(primary.action_english)
        else (primary, duplicate)
    )
    hindi_parts: list[str] = []
    roman_parts: list[str] = []
    for snippet in (primary.original_hindi, duplicate.original_hindi):
        cleaned = (snippet or "").strip()
        if cleaned and _normalize_text(cleaned) not in {_normalize_text(p) for p in hindi_parts}:
            hindi_parts.append(cleaned)
    for snippet in (primary.original_roman, duplicate.original_roman):
        cleaned = (snippet or "").strip()
        if cleaned and _normalize_text(cleaned) not in {_normalize_text(p) for p in roman_parts}:
            roman_parts.append(cleaned)

    return Step(
        order=primary.order,
        title=richer.title or other.title,
        action_english=richer.action_english,
        original_hindi=" / ".join(hindi_parts),
        original_roman=" / ".join(roman_parts) or None,
        start_sec=round(min(primary.start_sec, duplicate.start_sec), 2),
        end_sec=round(max(primary.end_sec, duplicate.end_sec), 2),
        ingredients_used=_merge_str_list(primary.ingredients_used, duplicate.ingredients_used),
        cues=_merge_cues(primary.cues, duplicate.cues),
        heat_or_vessel=richer.heat_or_vessel or other.heat_or_vessel,
        tip=richer.tip or other.tip,
        visual_note=richer.visual_note or other.visual_note,
        frame_key=richer.frame_key or other.frame_key,
        frame_timestamp_sec=(
            richer.frame_timestamp_sec if richer.frame_timestamp_sec is not None else other.frame_timestamp_sec
        ),
    )


def merge_steps(steps: Iterable[Step], duration_sec: float = 0.0) -> list[Step]:
    """Clamp timestamps, sort chronologically, deduplicate overlap steps, and re-number."""
    normalized: list[Step] = []
    max_time = max(0.0, float(duration_sec))

    for step in steps:
        action = (step.action_english or "").strip()
        if not action:
            continue
        start = max(0.0, float(step.start_sec))
        end = max(start, float(step.end_sec))
        if max_time > 0.0:
            start = min(start, max_time)
            end = min(max(start, end), max_time)
        cues = [
            Cue(
                kind=c.kind,
                english=c.english.strip(),
                original_hindi=c.original_hindi.strip(),
                original_roman=(c.original_roman or "").strip() or None,
                timestamp_sec=(
                    round(min(max(0.0, float(c.timestamp_sec)), max_time) if max_time > 0 else max(0.0, float(c.timestamp_sec)), 2)
                    if c.timestamp_sec is not None
                    else round(start, 2)
                ),
            )
            for c in step.cues
            if c.english.strip() and c.original_hindi.strip()
        ]
        normalized.append(
            Step(
                order=1,
                title=(step.title or action[:48]).strip(),
                action_english=action,
                original_hindi=(step.original_hindi or "").strip(),
                original_roman=(step.original_roman or "").strip() or None,
                start_sec=round(start, 2),
                end_sec=round(end, 2),
                ingredients_used=[i.strip() for i in step.ingredients_used if i and i.strip()],
                cues=cues,
                heat_or_vessel=(step.heat_or_vessel or "").strip() or None,
                tip=(step.tip or "").strip() or None,
                visual_note=(step.visual_note or "").strip() or None,
                frame_key=(step.frame_key or "").strip() or None,
                frame_timestamp_sec=(
                    round(float(step.frame_timestamp_sec), 2)
                    if step.frame_timestamp_sec is not None
                    else None
                ),
            )
        )

    normalized.sort(key=lambda s: (s.start_sec, s.end_sec))

    deduped: list[Step] = []
    for candidate in normalized:
        merged_into_existing = False
        for idx in range(len(deduped) - 1, max(-1, len(deduped) - 4), -1):
            if _steps_are_duplicates(deduped[idx], candidate):
                deduped[idx] = _combine_steps(deduped[idx], candidate)
                merged_into_existing = True
                break
        if not merged_into_existing:
            deduped.append(candidate)

    deduped.sort(key=lambda s: (s.start_sec, s.end_sec))
    return [step.model_copy(update={"order": i + 1}) for i, step in enumerate(deduped)]


def attach_nearest_frames(
    steps: list[Step],
    frames: list[FrameRef],
    *,
    pad_sec: float = 5.0,
) -> list[Step]:
    """Attach the closest video keyframe within each step's padded time range."""
    if not frames:
        return steps

    attached: list[Step] = []
    for step in steps:
        if step.frame_key:
            attached.append(step)
            continue
        mid = (step.start_sec + step.end_sec) / 2.0
        candidates = [
            f
            for f in frames
            if (step.start_sec - pad_sec) <= f.timestamp_sec <= (step.end_sec + pad_sec)
        ]
        pool = candidates or frames
        best = min(pool, key=lambda f: abs(f.timestamp_sec - mid))
        # Only attach fallback outside window when close enough (within 10s).
        if not candidates and abs(best.timestamp_sec - mid) > 10.0:
            attached.append(step)
            continue
        attached.append(
            step.model_copy(
                update={
                    "frame_key": best.key,
                    "frame_timestamp_sec": round(best.timestamp_sec, 2),
                }
            )
        )
    return attached


def merge_chunk_extractions(
    recipe_id: str,
    extractions: list[ChunkExtraction],
    *,
    transcript_text: str,
    duration_sec: float,
    language: str = "hi-IN",
    title_hint: Optional[str] = None,
    model_id: Optional[str] = None,
    editorial: Optional[EditorialMerge] = None,
    frames: Optional[list[FrameRef]] = None,
    pipeline_trace: Optional[PipelineTrace] = None,
) -> Recipe:
    """Merge per-chunk extractions into a validated Recipe object."""
    all_ingredients: list[Ingredient] = []
    all_steps: list[Step] = []
    chunk_title: Optional[str] = None

    for ext in extractions:
        if not chunk_title and ext.title_hint and ext.title_hint.strip():
            chunk_title = ext.title_hint.strip()
        all_ingredients.extend(ext.ingredients)
        all_steps.extend(ext.steps)

    frame_list = list(frames or [])
    merged_steps = attach_nearest_frames(merge_steps(all_steps, duration_sec=duration_sec), frame_list)
    merged_ingredients = consolidate_ingredients(all_ingredients)

    title = (
        (editorial.title.strip() if editorial and editorial.title.strip() else "")
        or (title_hint.strip() if title_hint and title_hint.strip() else "")
        or chunk_title
        or "Home-Style Recipe (Andaaz Se)"
    )
    dish_summary = (
        editorial.dish_summary.strip()
        if editorial and editorial.dish_summary.strip()
        else "Converted from spoken Hinglish cooking narration with original sensory cues and timestamps preserved."
    )
    final_ingredients = (
        consolidate_ingredients(editorial.ingredients)
        if editorial and editorial.ingredients
        else merged_ingredients
    )

    preview = transcript_text.strip()
    if len(preview) > 600:
        preview = preview[:597].rstrip() + "..."

    return Recipe(
        id=recipe_id,
        title=title,
        dish_summary=dish_summary,
        estimated_time=(editorial.estimated_time.strip() if editorial and editorial.estimated_time else None),
        servings_note=(editorial.servings_note.strip() if editorial and editorial.servings_note else None),
        ingredients=final_ingredients,
        steps=merged_steps,
        frames=frame_list,
        pipeline_trace=pipeline_trace,
        transcript_preview=preview,
        duration_sec=round(max(0.0, float(duration_sec)), 2),
        language=language,
        model_id=model_id,
        created_at=datetime.now(timezone.utc).isoformat(),
    )
