"""Single-table DynamoDB repository for Andaaz Se jobs and recipes."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def to_dynamo(value: Any) -> Any:
    """Recursively convert Python floats to Decimal for DynamoDB storage."""
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: to_dynamo(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [to_dynamo(v) for v in value]
    return value


def from_dynamo(value: Any) -> Any:
    """Recursively convert DynamoDB Decimal values back to int or float."""
    if isinstance(value, Decimal):
        if value % 1 == 0:
            return int(value)
        return float(value)
    if isinstance(value, dict):
        return {k: from_dynamo(v) for k, v in value.items()}
    if isinstance(value, list):
        return [from_dynamo(v) for v in value]
    return value


def _is_conditional_check_failed(exc: Exception) -> bool:
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        code = (response.get("Error") or {}).get("Code")
        if code == "ConditionalCheckFailedException":
            return True
    return exc.__class__.__name__ == "ConditionalCheckFailedException"


class RecipeStore:
    """Thin wrapper over a boto3 DynamoDB Table resource."""

    def __init__(self, table: Any) -> None:
        self._table = table

    @staticmethod
    def _job_key(job_id: str) -> dict[str, str]:
        return {"pk": f"JOB#{job_id}", "sk": "META"}

    @staticmethod
    def _recipe_key(recipe_id: str) -> dict[str, str]:
        return {"pk": f"RECIPE#{recipe_id}", "sk": "META"}

    def create_job(
        self,
        *,
        job_id: str,
        recipe_id: str,
        audio_key: str,
        transcribe_job_name: str,
        transcript_key: str,
        file_name: Optional[str] = None,
        title_hint: Optional[str] = None,
        frames: Optional[list[dict[str, Any]]] = None,
    ) -> dict[str, Any]:
        now = _utc_now()
        item: dict[str, Any] = {
            **self._job_key(job_id),
            "item_type": "job",
            "job_id": job_id,
            "recipe_id": recipe_id,
            "audio_key": audio_key,
            "transcribe_job_name": transcribe_job_name,
            "transcript_key": transcript_key,
            "status": "transcribing",
            "worker_started": False,
            "created_at": now,
            "updated_at": now,
        }
        if file_name:
            item["file_name"] = file_name
        if title_hint:
            item["title_hint"] = title_hint
        if frames:
            item["frames"] = frames
        self._table.put_item(Item=to_dynamo(item))
        return from_dynamo(item)

    def get_job(self, job_id: str) -> Optional[dict[str, Any]]:
        resp = self._table.get_item(Key=self._job_key(job_id))
        item = resp.get("Item")
        return from_dynamo(item) if item else None

    def claim_worker_start(
        self,
        job_id: str,
        *,
        transcript_key: Optional[str] = None,
        frames: Optional[list[dict[str, Any]]] = None,
    ) -> bool:
        """Atomically transition a job into 'processing' once so polling never double-invokes the worker."""
        now = _utc_now()
        update_expr = "SET #s = :processing, worker_started = :true, updated_at = :now"
        values: dict[str, Any] = {
            ":processing": "processing",
            ":true": True,
            ":false": False,
            ":now": now,
        }
        if transcript_key:
            update_expr += ", transcript_key = :tk"
            values[":tk"] = transcript_key
        if frames is not None:
            update_expr += ", frames = :frames"
            values[":frames"] = to_dynamo(frames)

        try:
            self._table.update_item(
                Key=self._job_key(job_id),
                UpdateExpression=update_expr,
                ConditionExpression="attribute_exists(pk) AND (attribute_not_exists(worker_started) OR worker_started = :false)",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues=values,
            )
            return True
        except Exception as exc:
            if _is_conditional_check_failed(exc):
                return False
            raise

    def mark_awaiting_frames(self, job_id: str, *, cues: list[dict[str, Any]], enrich_deadline: str) -> None:
        """Record cue moments and the deadline before the browser uploads gesture bursts."""
        self._table.update_item(
            Key=self._job_key(job_id),
            UpdateExpression="SET #s = :awaiting, cues = :cues, enrich_deadline = :deadline, updated_at = :now",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={
                ":awaiting": "awaiting_frames",
                ":cues": to_dynamo(cues),
                ":deadline": enrich_deadline,
                ":now": _utc_now(),
            },
        )

    def mark_job_done(self, job_id: str, *, recipe_id: str, title: str, step_count: int) -> None:
        self._table.update_item(
            Key=self._job_key(job_id),
            UpdateExpression="SET #s = :done, updated_at = :now, recipe_id = :rid, recipe_title = :title, step_count = :sc REMOVE #e",
            ExpressionAttributeNames={"#s": "status", "#e": "error"},
            ExpressionAttributeValues={
                ":done": "done",
                ":now": _utc_now(),
                ":rid": recipe_id,
                ":title": title,
                ":sc": int(step_count),
            },
        )

    def mark_job_failed(self, job_id: str, *, error: str) -> None:
        self._table.update_item(
            Key=self._job_key(job_id),
            UpdateExpression="SET #s = :failed, #e = :err, updated_at = :now",
            ExpressionAttributeNames={"#s": "status", "#e": "error"},
            ExpressionAttributeValues={
                ":failed": "failed",
                ":err": error[:1000],
                ":now": _utc_now(),
            },
        )

    def save_recipe(
        self,
        *,
        recipe_id: str,
        job_id: str,
        audio_key: str,
        recipe: dict[str, Any],
    ) -> dict[str, Any]:
        now = _utc_now()
        item = {
            **self._recipe_key(recipe_id),
            "item_type": "recipe",
            "id": recipe_id,
            "job_id": job_id,
            "audio_key": audio_key,
            "status": "done",
            "title": recipe.get("title", "Home-Style Recipe"),
            "recipe": recipe,
            "created_at": recipe.get("created_at") or now,
            "updated_at": now,
        }
        self._table.put_item(Item=to_dynamo(item))
        return from_dynamo(item)

    def mark_recipe_failed(self, *, recipe_id: str, job_id: str, error: str) -> None:
        now = _utc_now()
        item = {
            **self._recipe_key(recipe_id),
            "item_type": "recipe",
            "id": recipe_id,
            "job_id": job_id,
            "status": "failed",
            "error": error[:1000],
            "created_at": now,
            "updated_at": now,
        }
        self._table.put_item(Item=to_dynamo(item))

    def get_recipe(self, recipe_id: str) -> Optional[dict[str, Any]]:
        resp = self._table.get_item(Key=self._recipe_key(recipe_id))
        item = resp.get("Item")
        return from_dynamo(item) if item else None
