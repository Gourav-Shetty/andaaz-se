"""Tests for single-table DynamoDB repository using an in-memory table fake."""

from __future__ import annotations

import copy
import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from src.store import RecipeStore, from_dynamo, to_dynamo


class ConditionalCheckFailedException(Exception):
    def __init__(self) -> None:
        super().__init__("ConditionalCheckFailedException")
        self.response = {"Error": {"Code": "ConditionalCheckFailedException"}}


class FakeDynamoTable:
    def __init__(self) -> None:
        self.items: dict[tuple[str, str], dict] = {}

    def put_item(self, Item: dict) -> None:
        self.items[(Item["pk"], Item["sk"])] = copy.deepcopy(Item)

    def get_item(self, Key: dict) -> dict:
        item = self.items.get((Key["pk"], Key["sk"]))
        return {"Item": copy.deepcopy(item)} if item else {}

    def update_item(
        self,
        Key: dict,
        UpdateExpression: str,
        ExpressionAttributeNames: dict,
        ExpressionAttributeValues: dict,
        ConditionExpression: str | None = None,
    ) -> None:
        pk_sk = (Key["pk"], Key["sk"])
        item = self.items.get(pk_sk)
        if ConditionExpression and "worker_started" in ConditionExpression:
            if not item or item.get("worker_started") is True:
                raise ConditionalCheckFailedException()
        if item is None:
            item = {"pk": Key["pk"], "sk": Key["sk"]}
            self.items[pk_sk] = item

        if "REMOVE" in UpdateExpression:
            set_part, remove_part = UpdateExpression.split("REMOVE", 1)
            for token in remove_part.strip().split(","):
                name = ExpressionAttributeNames.get(token.strip(), token.strip())
                item.pop(name, None)
        else:
            set_part = UpdateExpression

        assignments = set_part.replace("SET", "", 1).split(",")
        for assignment in assignments:
            lhs, rhs = [p.strip() for p in assignment.split("=", 1)]
            attr_name = ExpressionAttributeNames.get(lhs, lhs)
            item[attr_name] = copy.deepcopy(ExpressionAttributeValues[rhs])


def test_decimal_conversion_round_trip():
    raw = {"start": 12.5, "order": 1, "flag": True, "nested": [0.25, 3.0], "empty": None}
    encoded = to_dynamo(raw)
    assert isinstance(encoded["start"], Decimal)
    assert "empty" not in encoded
    decoded = from_dynamo(encoded)
    assert decoded["start"] == 12.5
    assert decoded["nested"] == [0.25, 3]
    assert decoded["flag"] is True


def test_claim_worker_start_is_atomic_and_single_shot():
    store = RecipeStore(FakeDynamoTable())
    store.create_job(
        job_id="job123",
        recipe_id="rec123",
        audio_key="uploads/a.m4a",
        transcribe_job_name="andaaz-job123",
        transcript_key="transcripts/job123.json",
    )
    assert store.claim_worker_start("job123") is True
    assert store.claim_worker_start("job123") is False

    job = store.get_job("job123")
    assert job is not None
    assert job["status"] == "processing"
    assert job["worker_started"] is True


def test_save_and_get_recipe_and_mark_done():
    store = RecipeStore(FakeDynamoTable())
    store.create_job(
        job_id="job456",
        recipe_id="rec456",
        audio_key="uploads/halwa.mp3",
        transcribe_job_name="andaaz-job456",
        transcript_key="transcripts/job456.json",
    )
    store.save_recipe(
        recipe_id="rec456",
        job_id="job456",
        audio_key="uploads/halwa.mp3",
        recipe={"id": "rec456", "title": "Gajar Halwa", "duration_sec": 98.4},
    )
    store.mark_job_done("job456", recipe_id="rec456", title="Gajar Halwa", step_count=6)

    rec = store.get_recipe("rec456")
    assert rec is not None
    assert rec["status"] == "done"
    assert rec["recipe"]["duration_sec"] == 98.4

    job = store.get_job("job456")
    assert job is not None
    assert job["status"] == "done"
    assert job["step_count"] == 6


def test_mark_awaiting_frames_sets_status_and_cues():
    store = RecipeStore(FakeDynamoTable())
    store.create_job(
        job_id="jobA",
        recipe_id="recA",
        audio_key="uploads/a.mp3",
        transcribe_job_name="andaaz-jobA",
        transcript_key="transcripts/jobA.json",
    )
    store.mark_awaiting_frames(
        "jobA",
        cues=[{"phrase": "thoda sa", "anchorSec": 12.0, "kind": "quantity"}],
        enrich_deadline="2026-12-19T13:00:00+00:00",
    )
    job = store.get_job("jobA")
    assert job is not None
    assert job["status"] == "awaiting_frames"
    assert job["cues"][0]["phrase"] == "thoda sa"
    assert job["cues"][0]["anchorSec"] == 12.0
    assert job["enrich_deadline"] == "2026-12-19T13:00:00+00:00"


def test_claim_worker_start_can_replace_frames():
    store = RecipeStore(FakeDynamoTable())
    store.create_job(
        job_id="jobB",
        recipe_id="recB",
        audio_key="uploads/b.mp3",
        transcribe_job_name="andaaz-jobB",
        transcript_key="transcripts/jobB.json",
    )
    assert store.claim_worker_start("jobB", frames=[{"key": "frames/x/frame_000.jpg", "timestamp_sec": 3.0}]) is True
    job = store.get_job("jobB")
    assert job is not None
    assert job["frames"][0]["key"] == "frames/x/frame_000.jpg"
    assert store.claim_worker_start("jobB", frames=[]) is False
