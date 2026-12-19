"""Tests for Pydantic recipe schemas and Strands JSON fallback parsing."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from src.agent import _extract_json_block
from src.schema import ChunkExtraction, Cue, Ingredient, Recipe, Step


def test_chunk_extraction_validates_vague_ingredient_and_cue():
    ext = ChunkExtraction(
        title_hint="Gajar ka Halwa",
        ingredients=[
            Ingredient(
                name="Ghee (clarified butter)",
                amount="thoda sa (~2 tbsp)",
                approximate=True,
                original_phrase="थोड़ा सा घी",
                guidance="Start with 2 tbsp in a heavy kadhai.",
            )
        ],
        steps=[
            Step(
                order=1,
                title="Roast grated carrots in ghee",
                action_english="Add the grated carrots to warm ghee and stir steadily.",
                original_hindi="गाजर को तब तक भूनो जब तक उसमें हल्की सी चमक न आ जाए",
                start_sec=16.8,
                end_sec=35.5,
                ingredients_used=["Ghee", "Carrots"],
                cues=[
                    Cue(
                        kind="visual",
                        english="Carrots turn glossy and lose their raw smell.",
                        original_hindi="हल्की सी चमक आ जाए",
                        timestamp_sec=28.0,
                    )
                ],
                heat_or_vessel="medium-low flame, heavy kadhai",
            )
        ],
    )
    dumped = ext.model_dump()
    assert dumped["ingredients"][0]["approximate"] is True
    assert dumped["steps"][0]["cues"][0]["kind"] == "visual"


def test_cue_rejects_unknown_kind():
    with pytest.raises(ValidationError):
        Cue(kind="magic", english="Wait", original_hindi="रुको")  # type: ignore[arg-type]


def test_extract_json_block_handles_fenced_and_prose_wrapped_json():
    fenced = 'Sure! Here is the JSON:\n```json\n{"title_hint": "Halwa", "ingredients": [], "steps": []}\n```'
    assert _extract_json_block(fenced) == '{"title_hint": "Halwa", "ingredients": [], "steps": []}'
    raw = 'Output: {"ok": true} trailing text'
    assert _extract_json_block(raw) == '{"ok": true}'


def test_recipe_round_trip_json():
    recipe = Recipe(
        id="rec12345",
        title="Gajar ka Halwa",
        duration_sec=98.2,
        created_at="2026-12-19T10:00:00+00:00",
    )
    rehydrated = Recipe.model_validate_json(recipe.model_dump_json())
    assert rehydrated.id == "rec12345"
    assert rehydrated.language == "hi-IN"
