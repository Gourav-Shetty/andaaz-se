"""AWS Lambda entrypoints for Andaaz Se (HTTP API v2 + async worker)."""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from .config import Settings
from .store import RecipeStore

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

ALLOWED_EXTENSIONS: dict[str, tuple[str, str]] = {
    ".mp3": ("audio/mpeg", "mp3"),
    ".wav": ("audio/wav", "wav"),
    ".m4a": ("audio/mp4", "mp4"),
    ".mp4": ("video/mp4", "mp4"),
    ".mov": ("video/quicktime", "mp4"),
    ".webm": ("audio/webm", "webm"),
    ".ogg": ("audio/ogg", "ogg"),
    ".flac": ("audio/flac", "flac"),
    ".amr": ("audio/amr", "amr"),
}

_SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{6,80}$")

NO_SPEECH_MESSAGE = "We couldn't hear any speech in this clip. Try one where the cook is talking."


class NoSpeechError(Exception):
    """Raised when Transcribe produced no usable words at all."""

# Lazily created AWS clients for Lambda execution reuse
_CLIENTS: dict[str, Any] = {}


def _get_aws_clients(settings: Settings) -> dict[str, Any]:
    if _CLIENTS.get("_region") != settings.aws_region or _CLIENTS.get("_table") != settings.table_name:
        import boto3

        s3 = boto3.client("s3", region_name=settings.aws_region)
        transcribe = boto3.client("transcribe", region_name=settings.aws_region)
        lambda_client = boto3.client("lambda", region_name=settings.aws_region)
        dynamodb = boto3.resource("dynamodb", region_name=settings.aws_region)
        store = RecipeStore(dynamodb.Table(settings.table_name))
        _CLIENTS.clear()
        _CLIENTS.update(
            {
                "_region": settings.aws_region,
                "_table": settings.table_name,
                "s3": s3,
                "transcribe": transcribe,
                "lambda": lambda_client,
                "store": store,
            }
        )
    return _CLIENTS


def _cors_headers(settings: Settings) -> dict[str, str]:
    return {
        "Content-Type": "application/json; charset=utf-8",
        "Access-Control-Allow-Origin": settings.allowed_origin or "*",
        "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type,Accept",
    }


def _response(status_code: int, body: dict[str, Any], settings: Settings) -> dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": _cors_headers(settings),
        "body": json.dumps(body, ensure_ascii=False),
    }


def _parse_json_body(event: dict[str, Any]) -> dict[str, Any]:
    raw = event.get("body")
    if not raw:
        return {}
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode("utf-8")
    if isinstance(raw, dict):
        return raw
    return json.loads(raw)


def _infer_extension(file_name: str, content_type: Optional[str]) -> Optional[str]:
    lower = (file_name or "").strip().lower()
    _, ext = os.path.splitext(lower)
    if ext in ALLOWED_EXTENSIONS:
        return ext
    ct = (content_type or "").split(";")[0].strip().lower()
    for candidate_ext, (candidate_ct, _) in ALLOWED_EXTENSIONS.items():
        if ct == candidate_ct:
            return candidate_ext
    if ct == "audio/x-m4a":
        return ".m4a"
    return None


def _handle_upload_url(event: dict[str, Any], settings: Settings, clients: dict[str, Any]) -> dict[str, Any]:
    try:
        body = _parse_json_body(event)
    except json.JSONDecodeError:
        return _response(400, {"error": "Invalid JSON body."}, settings)

    file_name = str(body.get("fileName") or "recording.m4a").strip()
    content_type = str(body.get("contentType") or "").strip() or None
    file_size = body.get("fileSize")

    max_bytes = settings.max_upload_mb * 1024 * 1024
    if isinstance(file_size, (int, float)) and file_size > max_bytes:
        return _response(
            413,
            {"error": f"File is too large. Please upload audio under {settings.max_upload_mb} MB."},
            settings,
        )

    ext = _infer_extension(file_name, content_type)
    if not ext:
        supported = ", ".join(sorted(ALLOWED_EXTENSIONS.keys()))
        return _response(
            400,
            {"error": f"Unsupported audio format. Supported extensions: {supported}."},
            settings,
        )

    canonical_ct, media_format = ALLOWED_EXTENSIONS[ext]
    upload_ct = content_type if content_type else canonical_ct
    upload_id = uuid.uuid4().hex[:16]
    audio_key = f"{settings.audio_prefix}/{upload_id}{ext}"

    upload_url = clients["s3"].generate_presigned_url(
        "put_object",
        Params={
            "Bucket": settings.data_bucket,
            "Key": audio_key,
            "ContentType": upload_ct,
        },
        ExpiresIn=settings.presign_put_ttl_sec,
    )

    frame_uploads: list[dict[str, Any]] = []
    raw_timestamps = body.get("frameTimestamps")
    if isinstance(raw_timestamps, list):
        valid_ts: list[float] = []
        for ts in raw_timestamps[: settings.max_frames + 24]:
            if isinstance(ts, (int, float)) and ts >= 0:
                valid_ts.append(round(float(ts), 2))
        for idx, ts in enumerate(valid_ts):
            frame_key = f"{settings.frames_prefix}/{upload_id}/frame_{idx:03d}.jpg"
            frame_put_url = clients["s3"].generate_presigned_url(
                "put_object",
                Params={
                    "Bucket": settings.data_bucket,
                    "Key": frame_key,
                    "ContentType": "image/jpeg",
                },
                ExpiresIn=settings.presign_put_ttl_sec,
            )
            frame_uploads.append(
                {
                    "index": idx,
                    "timestampSec": ts,
                    "key": frame_key,
                    "uploadUrl": frame_put_url,
                    "contentType": "image/jpeg",
                }
            )

    return _response(
        200,
        {
            "uploadId": upload_id,
            "audioKey": audio_key,
            "uploadUrl": upload_url,
            "contentType": upload_ct,
            "mediaFormat": media_format,
            "frameUploads": frame_uploads,
            "expiresIn": settings.presign_put_ttl_sec,
        },
        settings,
    )


def _handle_process(event: dict[str, Any], settings: Settings, clients: dict[str, Any]) -> dict[str, Any]:
    try:
        body = _parse_json_body(event)
    except json.JSONDecodeError:
        return _response(400, {"error": "Invalid JSON body."}, settings)

    audio_key = str(body.get("audioKey") or "").strip()
    if not audio_key.startswith(f"{settings.audio_prefix}/") or ".." in audio_key:
        return _response(400, {"error": "Valid audioKey under uploads/ is required."}, settings)

    _, ext = os.path.splitext(audio_key.lower())
    if ext not in ALLOWED_EXTENSIONS:
        return _response(400, {"error": f"Unsupported audio extension: {ext or '(none)'}"}, settings)

    _, media_format = ALLOWED_EXTENSIONS[ext]
    job_id = uuid.uuid4().hex[:16]
    recipe_id = uuid.uuid4().hex[:16]
    transcribe_job_name = f"andaaz-{job_id}"
    transcript_key = f"{settings.transcript_prefix}/{job_id}.json"
    title_hint = str(body.get("titleHint") or "").strip()[:100] or None
    file_name = str(body.get("fileName") or "").strip()[:120] or None

    validated_frames: list[dict[str, Any]] = []
    raw_frames = body.get("frames")
    if isinstance(raw_frames, list):
        for entry in raw_frames[: settings.max_frames]:
            if not isinstance(entry, dict):
                continue
            fkey = str(entry.get("key") or "").strip()
            ts = entry.get("timestampSec")
            if (
                not fkey.startswith(f"{settings.frames_prefix}/")
                or ".." in fkey
                or not fkey.lower().endswith((".jpg", ".jpeg"))
                or not isinstance(ts, (int, float))
                or ts < 0
            ):
                return _response(400, {"error": "Invalid video frame reference."}, settings)
            validated_frames.append({"key": fkey, "timestamp_sec": round(float(ts), 2)})

    media_uri = f"s3://{settings.data_bucket}/{audio_key}"
    clients["transcribe"].start_transcription_job(
        TranscriptionJobName=transcribe_job_name,
        LanguageCode="hi-IN",
        MediaFormat=media_format,
        Media={"MediaFileUri": media_uri},
        OutputBucketName=settings.data_bucket,
        OutputKey=transcript_key,
    )

    clients["store"].create_job(
        job_id=job_id,
        recipe_id=recipe_id,
        audio_key=audio_key,
        transcribe_job_name=transcribe_job_name,
        transcript_key=transcript_key,
        file_name=file_name,
        title_hint=title_hint,
        frames=validated_frames or None,
    )

    return _response(
        202,
        {
            "jobId": job_id,
            "jobName": transcribe_job_name,
            "recipeId": recipe_id,
            "frameCount": len(validated_frames),
            "status": "transcribing",
        },
        settings,
    )


def _handle_enrich(event: dict[str, Any], settings: Settings, clients: dict[str, Any]) -> dict[str, Any]:
    """Accept gesture-burst frames captured at cue moments and start the worker once."""
    try:
        body = _parse_json_body(event)
    except json.JSONDecodeError:
        return _response(400, {"error": "Invalid JSON body."}, settings)

    job_id = str(body.get("jobId") or "").strip()
    if not _SAFE_ID_RE.match(job_id):
        return _response(400, {"error": "Invalid job ID."}, settings)

    raw_frames = body.get("frames")
    if raw_frames is not None and not isinstance(raw_frames, list):
        return _response(400, {"error": "frames must be a list."}, settings)

    validated: list[dict[str, Any]] = []
    for entry in (raw_frames or [])[: settings.max_frames + 24]:
        if not isinstance(entry, dict):
            continue
        fkey = str(entry.get("key") or "").strip()
        ts = entry.get("timestampSec")
        if (
            not fkey.startswith(f"{settings.frames_prefix}/")
            or ".." in fkey
            or not fkey.lower().endswith((".jpg", ".jpeg"))
            or not isinstance(ts, (int, float))
            or ts < 0
        ):
            return _response(400, {"error": "Invalid video frame reference."}, settings)
        frame: dict[str, Any] = {"key": fkey, "timestamp_sec": round(float(ts), 2)}
        cue = str(entry.get("cuePhrase") or "").strip()[:200]
        group = str(entry.get("burstGroup") or "").strip()[:100]
        if cue:
            frame["cue_phrase"] = cue
        if group:
            frame["burst_group"] = group
        validated.append(frame)

    store: RecipeStore = clients["store"]
    job = store.get_job(job_id)
    if not job:
        return _response(404, {"error": "Job not found."}, settings)
    if job.get("worker_started") or job.get("status") in {"processing", "done", "failed"}:
        return _response(200, {"ok": True, "status": job.get("status", "processing")}, settings)
    if job.get("status") != "awaiting_frames":
        # Nothing to enrich yet: the transcript (and its cue moments) must exist first.
        return _response(200, {"ok": True, "status": job.get("status", "transcribing")}, settings)

    existing = list(job.get("frames") or [])
    seen = {f.get("key") for f in existing}
    merged = existing + [f for f in validated if f["key"] not in seen]
    updates = _start_worker(job_id, job, settings, clients, frames=merged)
    return _response(200, {"ok": True, **updates}, settings)


def _start_worker(
    job_id: str,
    job: dict[str, Any],
    settings: Settings,
    clients: dict[str, Any],
    *,
    frames: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Atomically claim the async worker once and invoke it. Returns payload updates."""
    store: RecipeStore = clients["store"]
    transcript_key = job.get("transcript_key") or f"{settings.transcript_prefix}/{job_id}.json"
    claimed = store.claim_worker_start(job_id, transcript_key=transcript_key, frames=frames)
    if not claimed:
        return {"status": job.get("status", "processing")}

    worker_payload = {
        "jobId": job_id,
        "recipeId": job["recipe_id"],
        "audioKey": job["audio_key"],
        "transcriptKey": transcript_key,
        "transcribeJobName": job.get("transcribe_job_name") or "",
        "titleHint": job.get("title_hint"),
        "frames": frames if frames is not None else (job.get("frames") or []),
    }
    try:
        clients["lambda"].invoke(
            FunctionName=settings.worker_function_name,
            InvocationType="Event",
            Payload=json.dumps(worker_payload).encode("utf-8"),
        )
    except Exception as exc:
        err_msg = f"Failed to start recipe worker: {exc}"
        logger.exception(err_msg)
        store.mark_job_failed(job_id, error=err_msg)
        store.mark_recipe_failed(recipe_id=job["recipe_id"], job_id=job_id, error=err_msg)
        return {"status": "failed", "error": err_msg}
    return {"status": "processing", "stage": "Extracting steps and sensory cues with Strands Agent"}


def _cue_moments_for_job(
    clients: dict[str, Any], settings: Settings, transcript_key: str
) -> list[dict[str, Any]]:
    """Parse the finished transcript and return cue moments as JSON dicts (never raises)."""
    from .cues import extract_cue_moments
    from .transcript import parse_transcribe_json

    try:
        obj = clients["s3"].get_object(Bucket=settings.data_bucket, Key=transcript_key)
        payload = json.loads(obj["Body"].read().decode("utf-8"))
        return [moment.to_dict() for moment in extract_cue_moments(parse_transcribe_json(payload))]
    except Exception:
        logger.exception("Could not derive cue moments from %s", transcript_key)
        return []


def _handle_status(job_id: str, settings: Settings, clients: dict[str, Any]) -> dict[str, Any]:
    if not _SAFE_ID_RE.match(job_id):
        return _response(400, {"error": "Invalid job ID."}, settings)

    store: RecipeStore = clients["store"]
    job = store.get_job(job_id)
    if not job:
        return _response(404, {"error": "Job not found."}, settings)

    status = job.get("status", "transcribing")
    base_payload: dict[str, Any] = {
        "jobId": job_id,
        "jobName": job.get("transcribe_job_name"),
        "recipeId": job.get("recipe_id"),
        "status": status,
        "updatedAt": job.get("updated_at"),
    }
    if job.get("recipe_title"):
        base_payload["recipeTitle"] = job["recipe_title"]
    if job.get("step_count") is not None:
        base_payload["stepCount"] = job["step_count"]
    if job.get("error"):
        base_payload["error"] = job["error"]
    if job.get("cues"):
        base_payload["cues"] = job["cues"]

    if status == "awaiting_frames":
        deadline = job.get("enrich_deadline")
        expired = False
        if deadline:
            try:
                expired = datetime.fromisoformat(str(deadline)) <= datetime.now(timezone.utc)
            except ValueError:
                expired = False
        if expired:
            # Opportunistic fallback: a reopened tab proceeds with the stored frames.
            base_payload.update(_start_worker(job_id, job, settings, clients))
        return _response(200, base_payload, settings)

    if status in {"done", "failed", "processing"}:
        return _response(200, base_payload, settings)

    # Job is still in 'transcribing' — poll Amazon Transcribe.
    transcribe_resp = clients["transcribe"].get_transcription_job(
        TranscriptionJobName=job["transcribe_job_name"]
    )
    tx_job = transcribe_resp.get("TranscriptionJob") or {}
    tx_status = tx_job.get("TranscriptionJobStatus", "IN_PROGRESS")

    if tx_status == "FAILED":
        reason = tx_job.get("FailureReason") or "Amazon Transcribe failed to process the audio."
        store.mark_job_failed(job_id, error=reason)
        store.mark_recipe_failed(recipe_id=job["recipe_id"], job_id=job_id, error=reason)
        base_payload["status"] = "failed"
        base_payload["error"] = reason
        return _response(200, base_payload, settings)

    if tx_status == "COMPLETED":
        transcript_key = job.get("transcript_key") or f"{settings.transcript_prefix}/{job_id}.json"
        if job.get("frames"):
            cues = _cue_moments_for_job(clients, settings, transcript_key)
            if cues:
                deadline = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
                store.mark_awaiting_frames(job_id, cues=cues, enrich_deadline=deadline)
                base_payload["status"] = "awaiting_frames"
                base_payload["cues"] = cues
                return _response(200, base_payload, settings)
        base_payload.update(_start_worker(job_id, job, settings, clients))
        return _response(200, base_payload, settings)

    base_payload["status"] = "transcribing"
    base_payload["stage"] = "Transcribing Hinglish audio with Amazon Transcribe"
    return _response(200, base_payload, settings)


def _handle_recipe(recipe_id: str, settings: Settings, clients: dict[str, Any]) -> dict[str, Any]:
    if not _SAFE_ID_RE.match(recipe_id):
        return _response(400, {"error": "Invalid recipe ID."}, settings)

    record = clients["store"].get_recipe(recipe_id)
    if not record or record.get("status") != "done":
        return _response(404, {"error": "Recipe is not ready yet."}, settings)

    recipe_data = dict(record.get("recipe") or {})
    audio_key = record.get("audio_key")
    if audio_key:
        recipe_data["audio_url"] = clients["s3"].generate_presigned_url(
            "get_object",
            Params={"Bucket": settings.data_bucket, "Key": audio_key},
            ExpiresIn=settings.presign_get_ttl_sec,
        )

    frame_url_cache: dict[str, str] = {}

    def _sign_frame(key: str) -> str:
        if key not in frame_url_cache:
            frame_url_cache[key] = clients["s3"].generate_presigned_url(
                "get_object",
                Params={"Bucket": settings.data_bucket, "Key": key},
                ExpiresIn=settings.presign_get_ttl_sec,
            )
        return frame_url_cache[key]

    steps_with_urls = []
    for step in recipe_data.get("steps") or []:
        step_copy = dict(step)
        fkey = step_copy.get("frame_key")
        if fkey and str(fkey).startswith(f"{settings.frames_prefix}/"):
            step_copy["frame_url"] = _sign_frame(str(fkey))
        steps_with_urls.append(step_copy)
    recipe_data["steps"] = steps_with_urls

    frames_with_urls = []
    for frame in recipe_data.get("frames") or []:
        frame_copy = dict(frame)
        fkey = frame_copy.get("key")
        if fkey and str(fkey).startswith(f"{settings.frames_prefix}/"):
            frame_copy["url"] = _sign_frame(str(fkey))
        frames_with_urls.append(frame_copy)
    recipe_data["frames"] = frames_with_urls

    return _response(200, recipe_data, settings)


def route_api_request(
    event: dict[str, Any],
    *,
    settings: Optional[Settings] = None,
    clients: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    cfg = settings or Settings.from_env()
    http_info = (event.get("requestContext") or {}).get("http") or {}
    method = (http_info.get("method") or event.get("httpMethod") or "GET").upper()
    path = (event.get("rawPath") or event.get("path") or "/").rstrip("/") or "/"

    if method == "OPTIONS":
        return _response(200, {"ok": True}, cfg)

    if method == "GET" and path == "/health":
        return _response(
            200,
            {"ok": True, "service": "andaaz-se", "region": cfg.aws_region, "model": cfg.bedrock_model_id},
            cfg,
        )

    active_clients = clients or _get_aws_clients(cfg)

    try:
        if method == "POST" and path == "/upload-url":
            return _handle_upload_url(event, cfg, active_clients)
        if method == "POST" and path == "/process":
            return _handle_process(event, cfg, active_clients)
        if method == "POST" and path == "/enrich":
            return _handle_enrich(event, cfg, active_clients)
        if method == "GET" and path.startswith("/status/"):
            job_id = path.split("/status/", 1)[1].strip("/")
            return _handle_status(job_id, cfg, active_clients)
        if method == "GET" and path.startswith("/recipe/"):
            recipe_id = path.split("/recipe/", 1)[1].strip("/")
            return _handle_recipe(recipe_id, cfg, active_clients)
    except Exception as exc:
        logger.exception("Unhandled API error on %s %s", method, path)
        return _response(500, {"error": f"Server error: {exc}"}, cfg)

    return _response(404, {"error": f"Route not found: {method} {path}"}, cfg)


def api_handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    return route_api_request(event)


def run_worker_job(
    event: dict[str, Any],
    *,
    settings: Optional[Settings] = None,
    clients: Optional[dict[str, Any]] = None,
    chunk_extractor: Any = None,
    editorial_merger: Any = None,
) -> dict[str, Any]:
    """Process a completed Amazon Transcribe JSON (+ optional video keyframes) into a Recipe in DynamoDB."""
    # Lazy imports keep ApiFunction cold starts free of Strands and Pydantic.
    from .agent import process_chunks_to_recipe
    from .schema import FrameRef, PipelineTrace
    from .transcript import chunk_transcript, parse_transcribe_json

    cfg = settings or Settings.from_env()
    active_clients = clients or _get_aws_clients(cfg)
    store: RecipeStore = active_clients["store"]

    job_id = event["jobId"]
    recipe_id = event["recipeId"]
    audio_key = event["audioKey"]
    transcript_key = event["transcriptKey"]
    transcribe_job_name = event.get("transcribeJobName") or f"andaaz-{job_id}"
    title_hint = event.get("titleHint")
    raw_frames = event.get("frames") or []

    frames: list[FrameRef] = []
    for entry in raw_frames[: cfg.max_frames + 24]:
        if isinstance(entry, dict) and entry.get("key") and entry.get("timestamp_sec") is not None:
            frames.append(
                FrameRef(
                    key=str(entry["key"]),
                    timestamp_sec=float(entry["timestamp_sec"]),
                    cue_phrase=entry.get("cue_phrase"),
                    burst_group=entry.get("burst_group"),
                )
            )

    def _load_frame_bytes(frame_ref: FrameRef) -> bytes:
        frame_obj = active_clients["s3"].get_object(Bucket=cfg.data_bucket, Key=frame_ref.key)
        return frame_obj["Body"].read()

    t_start = time.monotonic()
    try:
        logger.info(
            "Worker started for job=%s recipe=%s transcript=%s frames=%d",
            job_id,
            recipe_id,
            transcript_key,
            len(frames),
        )
        obj = active_clients["s3"].get_object(Bucket=cfg.data_bucket, Key=transcript_key)
        raw_bytes = obj["Body"].read()
        payload = json.loads(raw_bytes.decode("utf-8"))

        parsed = parse_transcribe_json(payload)
        if not parsed.words:
            raise NoSpeechError(NO_SPEECH_MESSAGE)
        chunks = chunk_transcript(
            parsed,
            chunk_seconds=cfg.chunk_seconds,
            overlap_seconds=cfg.overlap_seconds,
        )
        recipe = process_chunks_to_recipe(
            recipe_id=recipe_id,
            chunks=chunks,
            transcript_text=parsed.full_text,
            duration_sec=parsed.duration_sec,
            language=parsed.language,
            title_hint=title_hint,
            model_id=cfg.bedrock_model_id,
            region=cfg.aws_region,
            enable_editorial_merge=cfg.enable_editorial_merge,
            frames=frames,
            frame_loader=_load_frame_bytes if frames else None,
            chunk_extractor=chunk_extractor,
            editorial_merger=editorial_merger,
        )
        elapsed_sec = round(max(0.01, time.monotonic() - t_start), 2)
        trace = PipelineTrace(
            job_id=job_id,
            recipe_id=recipe_id,
            transcribe_job_name=transcribe_job_name,
            region=cfg.aws_region,
            model_id=cfg.bedrock_model_id,
            chunk_count=len(chunks),
            frame_count=len(frames),
            processing_sec=elapsed_sec,
            audio_prefix=f"{cfg.audio_prefix}/",
            transcript_prefix=f"{cfg.transcript_prefix}/",
            frames_prefix=f"{cfg.frames_prefix}/",
        )
        recipe_dict = recipe.model_copy(update={"pipeline_trace": trace}).model_dump()
        store.save_recipe(
            recipe_id=recipe_id,
            job_id=job_id,
            audio_key=audio_key,
            recipe=recipe_dict,
        )
        store.mark_job_done(
            job_id,
            recipe_id=recipe_id,
            title=recipe.title,
            step_count=len(recipe.steps),
        )
        logger.info(
            "Worker finished job=%s recipe=%s steps=%d frames=%d elapsed=%.2fs",
            job_id,
            recipe_id,
            len(recipe.steps),
            len(frames),
            elapsed_sec,
        )
        return {
            "ok": True,
            "jobId": job_id,
            "recipeId": recipe_id,
            "stepCount": len(recipe.steps),
            "frameCount": len(frames),
        }
    except NoSpeechError as exc:
        err_msg = str(exc)
        logger.warning("Worker found no speech for job=%s", job_id)
        store.mark_job_failed(job_id, error=err_msg)
        store.mark_recipe_failed(recipe_id=recipe_id, job_id=job_id, error=err_msg)
        return {"ok": False, "jobId": job_id, "recipeId": recipe_id, "error": err_msg}
    except Exception as exc:
        err_msg = f"{type(exc).__name__}: {exc}"
        logger.exception("Worker failed for job=%s", job_id)
        store.mark_job_failed(job_id, error=err_msg)
        store.mark_recipe_failed(recipe_id=recipe_id, job_id=job_id, error=err_msg)
        return {"ok": False, "jobId": job_id, "recipeId": recipe_id, "error": err_msg}


def worker_handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    return run_worker_job(event)
