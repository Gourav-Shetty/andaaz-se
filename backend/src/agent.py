"""Strands Agent on Amazon Bedrock for multimodal Hinglish cooking-narration extraction."""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Callable, Optional, Type, TypeVar

from pydantic import BaseModel

from .merge import consolidate_ingredients, merge_chunk_extractions, merge_steps
from .schema import ChunkExtraction, EditorialMerge, FrameRef, PipelineTrace, Recipe
from .transcript import TranscriptChunk

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

EXTRACT_SYSTEM_PROMPT = """You are Andaaz Se, a culinary transcription editor turning spoken Hinglish (Hindi + English) home-cooking narration (and optional video keyframes) into a structured, followable recipe.

Rules:
1. Write step titles, `action_english`, and cue `english` descriptions in clear, warm, beginner-friendly English.
2. Preserve the cook's EXACT words verbatim in `original_hindi` and `original_phrase` (keep Devanagari as Devanagari and Romanized Hindi as Romanized — never invent Hindi phrases that were not in the chunk).
3. ALWAYS also fill `original_roman` with a natural, readable Romanized Hinglish transliteration of `original_hindi` / `original_phrase` (e.g. "हल्की सी चमक न आ जाए" -> "halki si chamak na aa jaye"), keeping English words in English.
4. Flag vague/approximate measurements (`thoda sa`, `andaaz se`, `swad anusaar`, `mutthi bhar`, `chutki bhar`, `थोड़ा सा`, `अंदाज़ से`, `स्वादानुसार`, `as needed`, `to taste`) with `approximate: true` AND include a practical `guidance` guess for a first-timer (for example: "Start with ~1 tsp; add more if the pan looks dry").
5. Capture sensory cues faithfully — `visual` (color, gloss, oil separating), `aroma` (raw smell fading, roasted fragrance), `texture` (soft, thickened, crumbly), `sound` (spluttering, crackling), `timing`, and `technique`.
6. When video keyframes are attached, you MUST populate `visual_note` on every step with 1 concrete sentence describing what is visible in the matching frame (pan contents, ingredient color/gloss, oil/ghee separation, vessel, or hand/spoon quantity estimate). Use the image to ground vague quantity `guidance` (for example: "Frame shows ~2 tbsp oil shimmering in the kadhai"). Set `frame_key` and `frame_timestamp_sec` to the matching frame when relevant.
7. Never repeat the same word in parentheses on ingredient names (write `Paneer`, not `Paneer (paneer)`; write `Vinegar`, not `Vinegar (vinegar)`). Only add parentheses when translating Hindi <-> English (e.g. `Bell peppers (shimla mirch)`).
8. Anchor every step's `start_sec`, `end_sec`, and cue `timestamp_sec` to the `[MM:SS.d - MM:SS.d]` timestamps provided in the transcript chunk (convert MM:SS.d into seconds as a float).
9. Do NOT invent steps or ingredients not supported by the chunk. If a chunk contains only greeting or chatter, return empty `steps` and `ingredients`.
10. Frames sharing a `burst` were captured around ONE spoken cue. Compare them and say what changes between frames (hand/spoon amount, oil appearing, colour shift) in `visual_note`, and use that comparison to ground the vague-quantity `guidance`.
"""

EDITORIAL_SYSTEM_PROMPT = """You are Andaaz Se's final recipe editor. You receive a dish's already-ordered English steps and consolidated ingredients extracted from Hinglish narration.

Your job:
1. Produce a warm, authentic `title` (keeping the Hindi dish name if clear, e.g. "Gajar ka Halwa (Dadi's Andaaz)").
2. Write a 1-2 sentence `dish_summary` reflecting how this cook makes the dish and what sensory cues matter most.
3. Estimate `estimated_time` and `servings_note` if clearly inferable, otherwise leave them null.
4. Return a cleanly deduplicated `ingredients` list — merge any remaining Hindi/English duplicates (like "गाजर" and "Carrots"), keep `approximate: true` on vague amounts, keep verbatim `original_phrase`, keep `original_roman`, and keep helpful first-timer `guidance`.
"""


def _extract_json_block(text: str) -> str:
    """Pull a JSON object out of raw model text or fenced markdown."""
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL | re.IGNORECASE)
    if fenced:
        return fenced.group(1)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        return text[start : end + 1]
    return text.strip()


def select_chunk_frames(
    chunk: TranscriptChunk,
    frames: list[FrameRef],
    *,
    pad_sec: float = 4.0,
    max_per_chunk: int = 4,
    max_total_frames: int = 10,
) -> list[FrameRef]:
    """Select frames in the chunk window: cue bursts stay intact, uniform frames are sampled."""
    if not frames:
        return []
    matching = [
        f
        for f in frames
        if (chunk.start_sec - pad_sec) <= f.timestamp_sec <= (chunk.end_sec + pad_sec)
    ]
    matching.sort(key=lambda f: f.timestamp_sec)

    bursts = [f for f in matching if f.burst_group]
    if not bursts:
        if len(matching) <= max_per_chunk:
            return matching
        # Evenly sample across the matching window so start/mid/end are represented.
        step = (len(matching) - 1) / float(max_per_chunk - 1)
        return [matching[round(i * step)] for i in range(max_per_chunk)]

    # Bursts are the priority: never dropped to make room for uniform frames.
    kept_bursts = bursts[:max_total_frames]
    budget = max(0, min(max_per_chunk, max_total_frames - len(kept_bursts)))
    uniforms = [f for f in matching if not f.burst_group]
    if len(uniforms) > budget:
        if budget <= 1:
            uniforms = uniforms[:budget]
        else:
            step = (len(uniforms) - 1) / float(budget - 1)
            uniforms = [uniforms[round(i * step)] for i in range(budget)]
    selected = kept_bursts + uniforms
    selected.sort(key=lambda f: f.timestamp_sec)
    return selected


def build_chunk_content_blocks(
    prompt_text: str,
    loaded_frames: list[tuple[FrameRef, bytes]],
) -> list[dict[str, Any]]:
    """Build Strands/Bedrock Converse multimodal content blocks."""
    blocks: list[dict[str, Any]] = [{"text": prompt_text}]
    for frame_ref, img_bytes in loaded_frames:
        if frame_ref.cue_phrase:
            label = (
                f"Video keyframe at {frame_ref.timestamp_sec:.1f}s "
                f"(cue: {frame_ref.cue_phrase!r}, burst: {frame_ref.burst_group}, frame_key={frame_ref.key}):"
            )
        else:
            label = f"Video keyframe at {frame_ref.timestamp_sec:.1f}s (frame_key={frame_ref.key}):"
        blocks.append({"text": label})
        blocks.append(
            {
                "image": {
                    "format": "jpeg",
                    "source": {"bytes": img_bytes},
                }
            }
        )
    return blocks


def _invoke_strands_structured(
    *,
    prompt: str,
    system_prompt: str,
    output_model: Type[T],
    model_id: str,
    region: str,
    max_tokens: int = 2048,
    loaded_frames: Optional[list[tuple[FrameRef, bytes]]] = None,
) -> T:
    """Run a Strands Agent against Bedrock (multimodal when frames exist) and return validated Pydantic output."""
    from strands import Agent
    from strands.models.bedrock import BedrockModel
    from strands.types.exceptions import StructuredOutputException

    model = BedrockModel(
        model_id=model_id,
        region_name=region,
        temperature=0.2,
        max_tokens=max_tokens,
        streaming=False,
    )

    prompt_input: Any = (
        build_chunk_content_blocks(prompt, loaded_frames)
        if loaded_frames
        else prompt
    )

    def _call_json_fallback(inp: Any) -> T:
        """Plain non-tool JSON extraction fallback (avoids Nova ToolUse stream bugs)."""
        fallback_agent = Agent(
            model=model,
            system_prompt=system_prompt,
            callback_handler=None,
        )
        schema_note = (
            f"\n\nReturn ONLY a valid JSON object matching this JSON schema (no markdown commentary):\n"
            f"{json.dumps(output_model.model_json_schema(), ensure_ascii=False)}"
        )
        if isinstance(inp, list):
            fallback_inp: Any = [*inp, {"text": schema_note}]
        else:
            fallback_inp = f"{inp}{schema_note}"
        raw_text = str(fallback_agent(fallback_inp))
        payload = json.loads(_extract_json_block(raw_text))
        return output_model.model_validate(payload)

    def _call_structured(inp: Any) -> T:
        agent = Agent(
            model=model,
            system_prompt=system_prompt,
            callback_handler=None,
        )
        try:
            result = agent(inp, structured_output_model=output_model)
            if result.structured_output is not None:
                return result.structured_output
            raw_text = str(result)
            payload = json.loads(_extract_json_block(raw_text))
            return output_model.model_validate(payload)
        except StructuredOutputException:
            logger.warning(
                "Structured output tool failed for %s; falling back to plain JSON mode",
                output_model.__name__,
            )
            return _call_json_fallback(inp)
        except Exception as exc:
            err_lower = str(exc).lower()
            if "tooluse" in err_lower or "stream" in err_lower or "validationexception" in err_lower:
                logger.warning(
                    "Bedrock tool-use/stream error for %s (%s); falling back to plain JSON mode",
                    output_model.__name__,
                    exc,
                )
                return _call_json_fallback(inp)
            raise

    try:
        return _call_structured(prompt_input)
    except Exception as exc:
        if loaded_frames:
            logger.warning("Multimodal Bedrock call failed (%s); retrying chunk text-only", exc)
            return _call_json_fallback(prompt)
        raise


def build_chunk_prompt(
    chunk: TranscriptChunk,
    total_chunks: int,
    title_hint: Optional[str] = None,
    frames_count: int = 0,
) -> str:
    hint_line = f"User dish hint: {title_hint.strip()}\n" if title_hint and title_hint.strip() else ""
    frame_line = (
        f"Attached keyframes: {frames_count} JPEG image(s) from the cooking video around this window. "
        f"You MUST inspect them and fill `visual_note` on each step describing what the pan/ingredients/gesture actually show.\n"
        if frames_count > 0
        else ""
    )
    return (
        f"{hint_line}"
        f"{frame_line}"
        f"Transcript chunk {chunk.index + 1} of {total_chunks} "
        f"(window {chunk.start_sec:.1f}s to {chunk.end_sec:.1f}s).\n"
        f"Extract all cooking steps, ingredients (flagging vague amounts with both Devanagari and Romanized Hinglish), and sensory cues:\n\n"
        f"{chunk.rendered_text}"
    )


def extract_chunk_with_strands(
    chunk: TranscriptChunk,
    total_chunks: int,
    *,
    model_id: str,
    region: str,
    title_hint: Optional[str] = None,
    loaded_frames: Optional[list[tuple[FrameRef, bytes]]] = None,
) -> ChunkExtraction:
    return _invoke_strands_structured(
        prompt=build_chunk_prompt(
            chunk,
            total_chunks,
            title_hint=title_hint,
            frames_count=len(loaded_frames or []),
        ),
        system_prompt=EXTRACT_SYSTEM_PROMPT,
        output_model=ChunkExtraction,
        model_id=model_id,
        region=region,
        max_tokens=2048,
        loaded_frames=loaded_frames,
    )


def editorial_merge_with_strands(
    *,
    title_hint: Optional[str],
    ingredients_json: str,
    steps_json: str,
    model_id: str,
    region: str,
) -> EditorialMerge:
    hint_line = f"User dish hint: {title_hint.strip()}\n" if title_hint and title_hint.strip() else ""
    prompt = (
        f"{hint_line}"
        f"Consolidated ingredients (may still have Hindi/English duplicates):\n{ingredients_json}\n\n"
        f"Ordered cooking steps:\n{steps_json}\n\n"
        f"Produce the final dish title, summary, optional time/servings, and cleanly deduplicated ingredients (keeping original_phrase, original_roman, and approximate guidance)."
    )
    return _invoke_strands_structured(
        prompt=prompt,
        system_prompt=EDITORIAL_SYSTEM_PROMPT,
        output_model=EditorialMerge,
        model_id=model_id,
        region=region,
        max_tokens=1536,
    )


ChunkExtractor = Callable[..., ChunkExtraction]
EditorialMerger = Callable[[Optional[str], str, str], EditorialMerge]
FrameLoader = Callable[[FrameRef], bytes]


def process_chunks_to_recipe(
    *,
    recipe_id: str,
    chunks: list[TranscriptChunk],
    transcript_text: str,
    duration_sec: float,
    language: str = "hi-IN",
    title_hint: Optional[str] = None,
    model_id: str = "us.amazon.nova-pro-v1:0",
    region: str = "us-east-1",
    enable_editorial_merge: bool = True,
    frames: Optional[list[FrameRef]] = None,
    frame_loader: Optional[FrameLoader] = None,
    pipeline_trace: Optional[PipelineTrace] = None,
    chunk_extractor: Optional[ChunkExtractor] = None,
    editorial_merger: Optional[EditorialMerger] = None,
) -> Recipe:
    """Orchestrate map (per-chunk multimodal Strands extraction) + merge (deterministic + optional polish)."""
    frame_list = list(frames or [])
    if not chunks:
        return merge_chunk_extractions(
            recipe_id=recipe_id,
            extractions=[],
            transcript_text=transcript_text,
            duration_sec=duration_sec,
            language=language,
            title_hint=title_hint,
            model_id=model_id,
            frames=frame_list,
            pipeline_trace=pipeline_trace,
        )

    extractions: list[ChunkExtraction] = []
    total_chunks = len(chunks)
    for chunk in chunks:
        matched_frames = select_chunk_frames(chunk, frame_list)
        loaded_frames: list[tuple[FrameRef, bytes]] = []
        if matched_frames and frame_loader:
            for ref in matched_frames:
                try:
                    loaded_frames.append((ref, frame_loader(ref)))
                except Exception as exc:
                    logger.warning("Could not load keyframe %s from S3: %s", ref.key, exc)

        logger.info(
            "Extracting chunk %d/%d (%.1fs-%.1fs, frames=%d)",
            chunk.index + 1,
            total_chunks,
            chunk.start_sec,
            chunk.end_sec,
            len(loaded_frames),
        )
        if chunk_extractor is not None:
            try:
                ext = chunk_extractor(chunk, total_chunks, loaded_frames=loaded_frames)
            except TypeError:
                ext = chunk_extractor(chunk, total_chunks)
        else:
            ext = extract_chunk_with_strands(
                chunk,
                total_chunks,
                model_id=model_id,
                region=region,
                title_hint=title_hint,
                loaded_frames=loaded_frames,
            )
        extractions.append(ext)

    # Build deterministic baseline first so editorial polish has clean inputs & safe fallback.
    merged_steps = merge_steps([s for ext in extractions for s in ext.steps], duration_sec=duration_sec)
    merged_ingredients = consolidate_ingredients([ing for ext in extractions for ing in ext.ingredients])

    editorial: Optional[EditorialMerge] = None
    if enable_editorial_merge and (merged_steps or merged_ingredients):
        ingredients_json = json.dumps([i.model_dump() for i in merged_ingredients], ensure_ascii=False)
        steps_json = json.dumps(
            [
                {
                    "order": s.order,
                    "title": s.title,
                    "action_english": s.action_english,
                    "original_hindi": s.original_hindi,
                    "original_roman": s.original_roman,
                    "visual_note": s.visual_note,
                }
                for s in merged_steps
            ],
            ensure_ascii=False,
        )
        merger = editorial_merger or (
            lambda hint, ings, stps: editorial_merge_with_strands(
                title_hint=hint,
                ingredients_json=ings,
                steps_json=stps,
                model_id=model_id,
                region=region,
            )
        )
        try:
            editorial = merger(title_hint, ingredients_json, steps_json)
        except Exception as exc:
            logger.warning("Editorial Strands merge failed, keeping deterministic merge: %s", exc)

    return merge_chunk_extractions(
        recipe_id=recipe_id,
        extractions=extractions,
        transcript_text=transcript_text,
        duration_sec=duration_sec,
        language=language,
        title_hint=title_hint,
        model_id=model_id,
        editorial=editorial,
        frames=frame_list,
        pipeline_trace=pipeline_trace,
    )
