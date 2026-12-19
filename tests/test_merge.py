"""Tests for deterministic chunk merging, overlap deduplication, and vague quantity detection."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from src.agent import build_chunk_content_blocks, process_chunks_to_recipe, select_chunk_frames
from src.merge import (
    attach_nearest_frames,
    consolidate_ingredients,
    detect_approximate,
    merge_chunk_extractions,
    merge_steps,
)
from src.schema import ChunkExtraction, Cue, EditorialMerge, FrameRef, Ingredient, Step
from src.transcript import TranscriptChunk, Utterance


def test_detect_approximate_handles_hindi_hinglish_and_english():
    assert detect_approximate("thoda sa") is True
    assert detect_approximate("2 tbsp", "अंदाज़ से घी") is True
    assert detect_approximate("मुट्ठी भर") is True
    assert detect_approximate("to taste") is True
    assert detect_approximate("500 g", "आधा किलो") is False
    assert detect_approximate("2 tbsp", "दो बड़े चम्मच") is False


def test_consolidate_ingredients_merges_bilingual_duplicates_and_keeps_guidance():
    items = [
        Ingredient(name="Carrots", amount="1 kg", approximate=False, original_phrase="एक किलो गाजर"),
        Ingredient(name="Gajar (red carrots)", amount="as needed", approximate=True, original_phrase="लाल गाजर"),
        Ingredient(name="Ghee", amount="thoda sa", approximate=False, original_phrase="थोड़ा सा घी"),
        Ingredient(
            name="Ghee (clarified butter)",
            amount="2 tbsp",
            approximate=False,
            guidance="Start with 2 tbsp.",
        ),
    ]
    merged = consolidate_ingredients(items)
    assert len(merged) == 2

    carrot = next(i for i in merged if "carrot" in i.name.lower() or "gajar" in i.name.lower())
    assert carrot.amount == "1 kg"
    assert carrot.approximate is False

    ghee = next(i for i in merged if "ghee" in i.name.lower())
    assert ghee.amount == "2 tbsp"
    assert ghee.guidance == "Start with 2 tbsp."
    assert ghee.original_phrase == "थोड़ा सा घी"


def test_merge_steps_deduplicates_chunk_overlap_and_unions_cues():
    s1 = Step(
        order=1,
        title="Sauté grated carrots",
        action_english="Add grated carrots to ghee and stir until glossy.",
        original_hindi="गाजर को तब तक भूनो जब तक चमक आ जाए",
        start_sec=16.8,
        end_sec=35.0,
        ingredients_used=["Carrots"],
        cues=[Cue(kind="visual", english="Carrots look glossy", original_hindi="हल्की चमक आ जाए", timestamp_sec=28.0)],
    )
    # Overlapping duplicate emitted by the next chunk covering ~30-60s
    s2 = Step(
        order=1,
        title="Sauté grated carrots until glossy",
        action_english="Continue sautéing grated carrots in warm ghee until glossy and raw smell fades.",
        original_hindi="कच्ची खुशबू खत्म न हो जाए",
        start_sec=22.0,
        end_sec=38.0,
        ingredients_used=["Carrots", "Ghee"],
        cues=[Cue(kind="aroma", english="Raw smell fades", original_hindi="कच्ची खुशबू खत्म", timestamp_sec=31.0)],
        tip="Keep stirring so it does not stick.",
    )
    s3 = Step(
        order=2,
        title="Simmer in milk",
        action_english="Pour in full cream milk and reduce on low flame.",
        original_hindi="आधा लीटर दूध डालो",
        start_sec=53.0,
        end_sec=72.0,
        ingredients_used=["Milk"],
    )

    merged = merge_steps([s3, s1, s2], duration_sec=70.0)
    assert len(merged) == 2
    assert [s.order for s in merged] == [1, 2]
    assert merged[0].start_sec == 16.8
    assert merged[0].end_sec == 38.0
    assert len(merged[0].cues) == 2
    assert {c.kind for c in merged[0].cues} == {"visual", "aroma"}
    assert merged[0].tip == "Keep stirring so it does not stick."
    assert merged[1].end_sec == 70.0  # Clamped to audio duration.


def test_process_chunks_to_recipe_falls_back_when_editorial_fails():
    chunks = [
        TranscriptChunk(
            index=0,
            start_sec=0.0,
            end_sec=25.0,
            utterances=[Utterance(text="गाजर भूनो", start_sec=0.0, end_sec=25.0)],
            text="गाजर भूनो",
            rendered_text="[00:00.0 - 00:25.0] गाजर भूनो",
        )
    ]

    def fake_extractor(chunk, total):
        return ChunkExtraction(
            title_hint="Dadi ka Gajar Halwa",
            ingredients=[Ingredient(name="Sugar", amount="अंदाज़ से", approximate=False)],
            steps=[
                Step(
                    order=1,
                    title="Roast carrots",
                    action_english="Roast carrots on low flame.",
                    original_hindi="गाजर भूनो",
                    start_sec=0.0,
                    end_sec=20.0,
                )
            ],
        )

    def broken_editor(hint, ings, stps):
        raise RuntimeError("Bedrock throttled")

    recipe = process_chunks_to_recipe(
        recipe_id="rec999",
        chunks=chunks,
        transcript_text="गाजर भूनो",
        duration_sec=25.0,
        chunk_extractor=fake_extractor,
        editorial_merger=broken_editor,
    )
    assert recipe.id == "rec999"
    assert recipe.title == "Dadi ka Gajar Halwa"
    assert len(recipe.steps) == 1
    assert recipe.ingredients[0].approximate is True


def test_merge_chunk_extractions_applies_editorial_polish():
    ext = ChunkExtraction(
        ingredients=[Ingredient(name="Carrots", amount="1 kg")],
        steps=[
            Step(
                order=1,
                title="Roast carrots",
                action_english="Roast carrots.",
                start_sec=0.0,
                end_sec=10.0,
            )
        ],
    )
    editorial = EditorialMerge(
        title="Winter Gajar Halwa",
        dish_summary="Slow-roasted red carrots reduced gently in milk.",
        estimated_time="40 mins",
        servings_note="4 bowls",
        ingredients=[Ingredient(name="Red carrots (gajar)", amount="1 kg", approximate=False)],
    )
    recipe = merge_chunk_extractions(
        "rec1",
        [ext],
        transcript_text="...",
        duration_sec=10.0,
        editorial=editorial,
    )
    assert recipe.title == "Winter Gajar Halwa"
    assert recipe.estimated_time == "40 mins"
    assert recipe.ingredients[0].name == "Red carrots (gajar)"


def test_select_chunk_frames_and_multimodal_content_blocks():
    chunk = TranscriptChunk(
        index=0,
        start_sec=10.0,
        end_sec=40.0,
        utterances=[Utterance(text="घी डालो", start_sec=10.0, end_sec=40.0)],
        text="घी डालो",
        rendered_text="[00:10.0 - 00:40.0] घी डालो",
    )
    frames = [
        FrameRef(key="frames/u1/frame_000.jpg", timestamp_sec=0.0),
        FrameRef(key="frames/u1/frame_001.jpg", timestamp_sec=12.0),
        FrameRef(key="frames/u1/frame_002.jpg", timestamp_sec=22.0),
        FrameRef(key="frames/u1/frame_003.jpg", timestamp_sec=32.0),
        FrameRef(key="frames/u1/frame_004.jpg", timestamp_sec=42.0),
        FrameRef(key="frames/u1/frame_005.jpg", timestamp_sec=65.0),
    ]
    selected = select_chunk_frames(chunk, frames, pad_sec=4.0, max_per_chunk=3)
    assert len(selected) == 3
    assert selected[0].timestamp_sec == 12.0
    assert selected[-1].timestamp_sec == 42.0

    blocks = build_chunk_content_blocks("Prompt text", [(selected[0], b"\xff\xd8\xff")])
    assert blocks[0] == {"text": "Prompt text"}
    assert blocks[2]["image"]["format"] == "jpeg"
    assert blocks[2]["image"]["source"]["bytes"] == b"\xff\xd8\xff"


def test_attach_nearest_frames_and_roman_preservation():
    s1 = Step(
        order=1,
        title="Add ghee",
        action_english="Warm ghee.",
        original_hindi="थोड़ा सा घी",
        original_roman="thoda sa ghee",
        start_sec=8.0,
        end_sec=18.0,
    )
    frames = [
        FrameRef(key="frames/u1/frame_000.jpg", timestamp_sec=2.0),
        FrameRef(key="frames/u1/frame_001.jpg", timestamp_sec=12.0),
        FrameRef(key="frames/u1/frame_002.jpg", timestamp_sec=50.0),
    ]
    attached = attach_nearest_frames([s1], frames)
    assert attached[0].frame_key == "frames/u1/frame_001.jpg"
    assert attached[0].frame_timestamp_sec == 12.0
    assert attached[0].original_roman == "thoda sa ghee"
    assert detect_approximate("2 tbsp", None, "thoda sa") is True


def test_merge_dedupes_zero_duration_boundary_step_and_redundant_parens():
    s_edge = Step(
        order=1,
        title="Add and toss paneer cubes",
        action_english="Add paneer cubes and toss gently.",
        start_sec=36.2,
        end_sec=36.2,
    )
    s_full = Step(
        order=2,
        title="Add paneer and toss",
        action_english="Add paneer pieces and toss gently in the masala.",
        original_hindi="फिर पनीर के पीस डालकर हल्के हाथों से टॉस कीजिए",
        original_roman="phir paneer ke pees dalkar halke hathon se toss kijiye",
        start_sec=36.2,
        end_sec=40.5,
    )
    merged = merge_steps([s_edge, s_full], duration_sec=62.0)
    assert len(merged) == 1
    assert merged[0].end_sec == 40.5

    ings = consolidate_ingredients([Ingredient(name="Paneer (paneer)", amount="as needed")])
    assert ings[0].name == "Paneer"

