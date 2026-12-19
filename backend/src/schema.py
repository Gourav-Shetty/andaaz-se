"""Pydantic v2 schemas for structured Hinglish + multimodal recipe extraction."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

CueKind = Literal["visual", "aroma", "texture", "sound", "timing", "technique"]


class FrameRef(BaseModel):
    """Reference to a video keyframe stored in S3."""

    key: str = Field(description="S3 object key under frames/.")
    timestamp_sec: float = Field(ge=0.0, description="Frame timestamp in seconds.")
    cue_phrase: Optional[str] = Field(
        default=None, description="Spoken cue this frame was captured for, if part of a burst."
    )
    burst_group: Optional[str] = Field(
        default=None, description="Burst group id, e.g. 'cue-14.0'; frames of one burst share it."
    )


class PipelineTrace(BaseModel):
    """Execution metadata surfaced in the UI's AWS Pipeline Trace panel."""

    job_id: str
    recipe_id: str
    transcribe_job_name: str = ""
    region: str = "us-east-1"
    model_id: str = ""
    chunk_count: int = 0
    frame_count: int = 0
    processing_sec: float = 0.0
    audio_prefix: str = "uploads/"
    transcript_prefix: str = "transcripts/"
    frames_prefix: str = "frames/"


class Ingredient(BaseModel):
    """A single ingredient extracted from the cook's narration."""

    name: str = Field(description="English ingredient name with common Hindi name in parentheses when helpful.")
    amount: str = Field(
        default="as needed",
        description="Usable quantity string, e.g. '2 tbsp', '500 g', or 'thoda sa (a small splash)'.",
    )
    approximate: bool = Field(
        default=False,
        description="True when the cook used a vague quantity like 'thoda sa', 'andaaz se', or 'to taste'.",
    )
    original_phrase: Optional[str] = Field(
        default=None,
        description="Verbatim Hindi or Hinglish phrase for the ingredient/amount from the transcript.",
    )
    original_roman: Optional[str] = Field(
        default=None,
        description="Natural Romanized Hinglish transliteration of original_phrase (keeping English words as-is).",
    )
    guidance: Optional[str] = Field(
        default=None,
        description="Practical starting estimate for a first-timer when approximate is True (can incorporate video frames).",
    )


class Cue(BaseModel):
    """A sensory, timing, or technique cue spoken by the cook."""

    kind: CueKind = Field(description="Type of cue: visual, aroma, texture, sound, timing, or technique.")
    english: str = Field(description="Clear English description of what to look, smell, listen, or feel for.")
    original_hindi: str = Field(
        description="Exact Hindi or Hinglish cue phrase from the transcript, preserved verbatim."
    )
    original_roman: Optional[str] = Field(
        default=None,
        description="Natural Romanized Hinglish transliteration of original_hindi.",
    )
    timestamp_sec: Optional[float] = Field(
        default=None,
        ge=0.0,
        description="Approximate start time in seconds where this cue is mentioned.",
    )


class Step(BaseModel):
    """One ordered cooking step grounded in audio timestamps and optional video keyframes."""

    order: int = Field(default=1, ge=1, description="1-based step number.")
    title: str = Field(description="Short imperative title for the step (3-7 words).")
    action_english: str = Field(description="Clear English instruction written so a first-timer can follow it.")
    original_hindi: str = Field(
        default="",
        description="Verbatim Hindi or Hinglish phrase(s) from the transcript behind this step.",
    )
    original_roman: Optional[str] = Field(
        default=None,
        description="Natural Romanized Hinglish transliteration of original_hindi.",
    )
    start_sec: float = Field(ge=0.0, description="Step start timestamp in seconds.")
    end_sec: float = Field(ge=0.0, description="Step end timestamp in seconds.")
    ingredients_used: list[str] = Field(
        default_factory=list,
        description="Short list of ingredient names used during this step.",
    )
    cues: list[Cue] = Field(
        default_factory=list,
        description="Sensory, timing, or technique cues spoken in this step.",
    )
    heat_or_vessel: Optional[str] = Field(
        default=None,
        description="Heat level or cookware mentioned, e.g. 'medium-low flame, heavy kadhai'.",
    )
    tip: Optional[str] = Field(
        default=None,
        description="Optional cook's tip, warning, or common mistake to avoid.",
    )
    visual_note: Optional[str] = Field(
        default=None,
        description="What the video keyframe shows at this step (e.g. hand/spoon estimate or pan appearance).",
    )
    frame_key: Optional[str] = Field(
        default=None,
        description="S3 key of the closest matching video keyframe for this step.",
    )
    frame_timestamp_sec: Optional[float] = Field(
        default=None,
        ge=0.0,
        description="Timestamp in seconds of the attached keyframe.",
    )


class ChunkExtraction(BaseModel):
    """Structured extraction produced by the Strands Agent for a single transcript chunk."""

    title_hint: Optional[str] = Field(
        default=None,
        description="Dish name if explicitly mentioned or clearly obvious in this chunk.",
    )
    ingredients: list[Ingredient] = Field(default_factory=list)
    steps: list[Step] = Field(default_factory=list)


class EditorialMerge(BaseModel):
    """Final editorial polish produced by the Strands Agent after deterministic deduplication."""

    title: str = Field(description="Warm, natural dish title, e.g. 'Gajar ka Halwa (Home-Style Andaaz)'.")
    dish_summary: str = Field(description="1-2 concise sentences capturing the cook's approach and style.")
    estimated_time: Optional[str] = Field(default=None, description="Rough total cooking time if inferable.")
    servings_note: Optional[str] = Field(default=None, description="Servings hint if mentioned or inferable.")
    ingredients: list[Ingredient] = Field(
        default_factory=list,
        description="Deduplicated consolidated ingredient list preserving approximate flags, Hindi phrases, and Roman transliterations.",
    )


class Recipe(BaseModel):
    """Complete recipe persisted in DynamoDB and returned by GET /recipe/{id}."""

    id: str
    title: str
    dish_summary: str = ""
    estimated_time: Optional[str] = None
    servings_note: Optional[str] = None
    ingredients: list[Ingredient] = Field(default_factory=list)
    steps: list[Step] = Field(default_factory=list)
    frames: list[FrameRef] = Field(default_factory=list)
    pipeline_trace: Optional[PipelineTrace] = None
    transcript_preview: str = ""
    duration_sec: float = 0.0
    language: str = "hi-IN"
    model_id: Optional[str] = None
    created_at: str
