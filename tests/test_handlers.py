"""End-to-end mocked tests for API Gateway HTTP API handlers and async worker."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from src.config import Settings
from src.handlers import route_api_request, run_worker_job
from src.schema import ChunkExtraction, Cue, Ingredient, Step
from src.store import RecipeStore

from test_store import FakeDynamoTable

FIXTURE_BYTES = (ROOT / "tests" / "fixtures" / "gajar_halwa_transcript.json").read_bytes()


class FakeS3:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.signed_requests: list[tuple[str, dict]] = []

    def generate_presigned_url(self, operation: str, Params: dict, ExpiresIn: int) -> str:
        self.signed_requests.append((operation, Params))
        return f"https://fake-s3.local/{operation}/{Params['Key']}"

    def get_object(self, Bucket: str, Key: str) -> dict:
        return {"Body": io.BytesIO(self.objects[Key])}


class FakeTranscribe:
    def __init__(self) -> None:
        self.started: list[dict] = []
        self.status: str = "IN_PROGRESS"

    def start_transcription_job(self, **kwargs) -> dict:
        self.started.append(kwargs)
        return {"TranscriptionJob": {"TranscriptionJobName": kwargs["TranscriptionJobName"]}}

    def get_transcription_job(self, TranscriptionJobName: str) -> dict:
        return {"TranscriptionJob": {"TranscriptionJobName": TranscriptionJobName, "TranscriptionJobStatus": self.status}}


class FakeLambda:
    def __init__(self) -> None:
        self.invocations: list[dict] = []

    def invoke(self, FunctionName: str, InvocationType: str, Payload: bytes) -> dict:
        self.invocations.append(
            {"FunctionName": FunctionName, "InvocationType": InvocationType, "Payload": json.loads(Payload.decode("utf-8"))}
        )
        return {"StatusCode": 202}


def make_env():
    settings = Settings(
        data_bucket="andaaz-data-test",
        table_name="andaaz-table-test",
        aws_region="us-east-1",
        bedrock_model_id="us.amazon.nova-pro-v1:0",
        worker_function_name="andaaz-se-worker",
        enable_editorial_merge=False,
    )
    s3 = FakeS3()
    transcribe = FakeTranscribe()
    lam = FakeLambda()
    store = RecipeStore(FakeDynamoTable())
    clients = {"s3": s3, "transcribe": transcribe, "lambda": lam, "store": store}
    return settings, clients


def http_event(method: str, path: str, body: dict | None = None) -> dict:
    event = {"rawPath": path, "requestContext": {"http": {"method": method}}}
    if body is not None:
        event["body"] = json.dumps(body)
    return event


def test_full_async_pipeline_from_upload_to_recipe():
    settings, clients = make_env()

    # 1. Health check
    health = route_api_request(http_event("GET", "/health"), settings=settings, clients=clients)
    assert health["statusCode"] == 200

    # 2. Presigned upload URL for .m4a (mapped to mp4 media format for Transcribe)
    up = route_api_request(
        http_event("POST", "/upload-url", {"fileName": "dadi_halwa.m4a", "contentType": "audio/mp4", "fileSize": 1024}),
        settings=settings,
        clients=clients,
    )
    assert up["statusCode"] == 200
    up_body = json.loads(up["body"])
    assert up_body["mediaFormat"] == "mp4"
    audio_key = up_body["audioKey"]
    assert audio_key.startswith("uploads/")

    # 3. Start Transcribe job
    proc = route_api_request(
        http_event("POST", "/process", {"audioKey": audio_key, "titleHint": "Gajar ka Halwa"}),
        settings=settings,
        clients=clients,
    )
    assert proc["statusCode"] == 202
    proc_body = json.loads(proc["body"])
    job_id = proc_body["jobId"]
    recipe_id = proc_body["recipeId"]
    assert clients["transcribe"].started[0]["LanguageCode"] == "hi-IN"
    assert clients["transcribe"].started[0]["MediaFormat"] == "mp4"

    # 4. Recipe is 404 before worker finishes
    early = route_api_request(http_event("GET", f"/recipe/{recipe_id}"), settings=settings, clients=clients)
    assert early["statusCode"] == 404

    # 5. Status while Transcribe is still running
    st1 = route_api_request(http_event("GET", f"/status/{job_id}"), settings=settings, clients=clients)
    assert json.loads(st1["body"])["status"] == "transcribing"
    assert len(clients["lambda"].invocations) == 0

    # 6. Transcribe finishes -> polling triggers worker EXACTLY ONCE even on repeat polls
    clients["transcribe"].status = "COMPLETED"
    clients["s3"].objects[f"transcripts/{job_id}.json"] = FIXTURE_BYTES
    st2 = route_api_request(http_event("GET", f"/status/{job_id}"), settings=settings, clients=clients)
    st3 = route_api_request(http_event("GET", f"/status/{job_id}"), settings=settings, clients=clients)
    assert json.loads(st2["body"])["status"] == "processing"
    assert json.loads(st3["body"])["status"] == "processing"
    assert len(clients["lambda"].invocations) == 1
    assert clients["lambda"].invocations[0]["InvocationType"] == "Event"

    # 7. Run the async worker payload with a stubbed Strands chunk extractor
    worker_payload = clients["lambda"].invocations[0]["Payload"]

    def fake_extractor(chunk, total):
        return ChunkExtraction(
            title_hint="Gajar ka Halwa",
            ingredients=[
                Ingredient(
                    name="Ghee (clarified butter)",
                    amount="thoda sa (~2 tbsp)",
                    approximate=True,
                    original_phrase="थोड़ा सा घी",
                    guidance="Start with 2 tbsp.",
                )
            ],
            steps=[
                Step(
                    order=1,
                    title=f"Step from chunk {chunk.index + 1}",
                    action_english=f"Cook step {chunk.index + 1} slowly.",
                    original_hindi="धीरे धीरे पकने दो",
                    start_sec=chunk.start_sec,
                    end_sec=min(chunk.end_sec, chunk.start_sec + 12.0),
                    cues=[Cue(kind="visual", english="Looks glossy", original_hindi="हल्की सी चमक", timestamp_sec=chunk.start_sec + 4.0)],
                )
            ],
        )

    worker_res = run_worker_job(
        worker_payload,
        settings=settings,
        clients=clients,
        chunk_extractor=fake_extractor,
    )
    assert worker_res["ok"] is True

    # 8. Status is now 'done' and GET /recipe/:id returns recipe + presigned audio_url
    st4 = route_api_request(http_event("GET", f"/status/{job_id}"), settings=settings, clients=clients)
    st4_body = json.loads(st4["body"])
    assert st4_body["status"] == "done"
    assert st4_body["recipeId"] == recipe_id

    rec = route_api_request(http_event("GET", f"/recipe/{recipe_id}"), settings=settings, clients=clients)
    assert rec["statusCode"] == 200
    rec_body = json.loads(rec["body"])
    assert rec_body["title"] == "Gajar ka Halwa"
    assert rec_body["audio_url"].startswith("https://fake-s3.local/get_object/uploads/")
    assert len(rec_body["steps"]) >= 3
    assert rec_body["ingredients"][0]["approximate"] is True


def test_upload_url_rejects_bad_extension_and_oversized_file():
    settings, clients = make_env()
    bad_ext = route_api_request(
        http_event("POST", "/upload-url", {"fileName": "notes.txt", "contentType": "text/plain"}),
        settings=settings,
        clients=clients,
    )
    assert bad_ext["statusCode"] == 400

    too_big = route_api_request(
        http_event("POST", "/upload-url", {"fileName": "huge.mp3", "fileSize": 99 * 1024 * 1024}),
        settings=settings,
        clients=clients,
    )
    assert too_big["statusCode"] == 413


def test_process_rejects_path_traversal_audio_key():
    settings, clients = make_env()
    resp = route_api_request(
        http_event("POST", "/process", {"audioKey": "uploads/../secrets/key.mp3"}),
        settings=settings,
        clients=clients,
    )
    assert resp["statusCode"] == 400


def test_video_keyframes_flow_into_worker_and_recipe_urls():
    settings, clients = make_env()

    up = route_api_request(
        http_event(
            "POST",
            "/upload-url",
            {
                "fileName": "dadi_halwa.mp4",
                "contentType": "video/mp4",
                "fileSize": 4096,
                "frameTimestamps": [2.0, 12.0, 22.0],
            },
        ),
        settings=settings,
        clients=clients,
    )
    assert up["statusCode"] == 200
    up_body = json.loads(up["body"])
    assert len(up_body["frameUploads"]) == 3
    assert up_body["frameUploads"][0]["key"].startswith("frames/")

    frame_refs = [{"timestampSec": f["timestampSec"], "key": f["key"]} for f in up_body["frameUploads"]]
    for f in frame_refs:
        clients["s3"].objects[f["key"]] = b"\xff\xd8\xff\xe0fakejpeg"

    proc = route_api_request(
        http_event("POST", "/process", {"audioKey": up_body["audioKey"], "frames": frame_refs}),
        settings=settings,
        clients=clients,
    )
    assert proc["statusCode"] == 202
    proc_body = json.loads(proc["body"])
    assert proc_body["frameCount"] == 3
    job_id = proc_body["jobId"]
    recipe_id = proc_body["recipeId"]

    clients["transcribe"].status = "COMPLETED"
    clients["s3"].objects[f"transcripts/{job_id}.json"] = FIXTURE_BYTES
    st = route_api_request(http_event("GET", f"/status/{job_id}"), settings=settings, clients=clients)
    assert json.loads(st["body"])["status"] == "awaiting_frames"
    route_api_request(
        http_event(
            "POST",
            "/enrich",
            {"jobId": job_id, "frames": [{"key": "frames/x/frame_100.jpg", "timestampSec": 9.0, "cuePhrase": "thoda sa", "burstGroup": "cue-9.0"}]},
        ),
        settings=settings,
        clients=clients,
    )
    clients["s3"].objects["frames/x/frame_100.jpg"] = b"\xff\xd8\xff\xe0fakejpeg"
    worker_payload = clients["lambda"].invocations[0]["Payload"]
    assert len(worker_payload["frames"]) == 4

    seen_frame_counts = []

    def vision_stub(chunk, total, loaded_frames=None):
        seen_frame_counts.append(len(loaded_frames or []))
        return ChunkExtraction(
            title_hint="Dadi's Gajar Halwa",
            ingredients=[
                Ingredient(
                    name="Ghee",
                    amount="thoda sa",
                    approximate=True,
                    original_phrase="थोड़ा सा घी",
                    original_roman="thoda sa ghee",
                    guidance="Looks like ~1.5 tbsp on the steel spoon in the 0:12 frame.",
                )
            ],
            steps=[
                Step(
                    order=1,
                    title="Warm ghee",
                    action_english="Warm ghee on low flame.",
                    original_hindi="थोड़ा सा घी गरम करो",
                    original_roman="thoda sa ghee garam karo",
                    start_sec=chunk.start_sec,
                    end_sec=chunk.end_sec,
                    visual_note="Steel ladle holds roughly 1.5 tbsp of melted ghee." if loaded_frames else None,
                )
            ],
        )

    res = run_worker_job(worker_payload, settings=settings, clients=clients, chunk_extractor=vision_stub)
    assert res["ok"] is True
    assert res["frameCount"] == 4
    assert any(count > 0 for count in seen_frame_counts)

    rec = route_api_request(http_event("GET", f"/recipe/{recipe_id}"), settings=settings, clients=clients)
    assert rec["statusCode"] == 200
    body = json.loads(rec["body"])
    assert body["pipeline_trace"]["frame_count"] == 4
    assert body["pipeline_trace"]["chunk_count"] >= 3
    assert body["frames"][0]["url"].startswith("https://fake-s3.local/get_object/frames/")
    assert body["steps"][0]["frame_url"].startswith("https://fake-s3.local/get_object/frames/")
    assert body["steps"][0]["original_roman"] == "thoda sa ghee garam karo"


def test_process_rejects_bad_frame_key():
    settings, clients = make_env()
    bad = route_api_request(
        http_event(
            "POST",
            "/process",
            {"audioKey": "uploads/valid.mp4", "frames": [{"timestampSec": 2.0, "key": "uploads/../evil.jpg"}]},
        ),
        settings=settings,
        clients=clients,
    )
    assert bad["statusCode"] == 400


def _start_video_job_with_cues():
    settings, clients = make_env()
    up = route_api_request(
        http_event(
            "POST",
            "/upload-url",
            {"fileName": "clip.mp4", "contentType": "video/mp4", "frameTimestamps": [2.0, 12.0]},
        ),
        settings=settings,
        clients=clients,
    )
    up_body = json.loads(up["body"])
    frame_refs = [{"timestampSec": f["timestampSec"], "key": f["key"]} for f in up_body["frameUploads"]]
    proc = route_api_request(
        http_event("POST", "/process", {"audioKey": up_body["audioKey"], "frames": frame_refs}),
        settings=settings,
        clients=clients,
    )
    proc_body = json.loads(proc["body"])
    job_id = proc_body["jobId"]
    clients["transcribe"].status = "COMPLETED"
    clients["s3"].objects[f"transcripts/{job_id}.json"] = FIXTURE_BYTES
    return settings, clients, job_id


def test_status_awaits_frames_when_cues_exist():
    settings, clients, job_id = _start_video_job_with_cues()
    resp = route_api_request(http_event("GET", f"/status/{job_id}"), settings=settings, clients=clients)
    body = json.loads(resp["body"])
    assert body["status"] == "awaiting_frames"
    assert body["cues"] and body["cues"][0]["anchorSec"] >= 0
    assert clients["lambda"].invocations == []


def test_status_runs_worker_after_enrich_deadline():
    settings, clients, job_id = _start_video_job_with_cues()
    clients["store"].mark_awaiting_frames(
        job_id,
        cues=[{"phrase": "thoda sa", "startSec": 2.0, "endSec": 3.0, "anchorSec": 2.0, "kind": "quantity"}],
        enrich_deadline="2020-01-01T00:00:00+00:00",
    )
    resp = route_api_request(http_event("GET", f"/status/{job_id}"), settings=settings, clients=clients)
    assert json.loads(resp["body"])["status"] == "processing"
    assert len(clients["lambda"].invocations) == 1


def test_enrich_claims_worker_once_and_merges_burst_frames():
    settings, clients, job_id = _start_video_job_with_cues()
    route_api_request(http_event("GET", f"/status/{job_id}"), settings=settings, clients=clients)
    burst = [{"key": "frames/x/frame_100.jpg", "timestampSec": 11.0, "cuePhrase": "thoda sa", "burstGroup": "cue-12.0"}]
    first = route_api_request(
        http_event("POST", "/enrich", {"jobId": job_id, "frames": burst}), settings=settings, clients=clients
    )
    second = route_api_request(
        http_event("POST", "/enrich", {"jobId": job_id, "frames": burst}), settings=settings, clients=clients
    )
    assert json.loads(first["body"])["status"] == "processing"
    assert json.loads(second["body"])["status"] == "processing"
    assert len(clients["lambda"].invocations) == 1
    payload = clients["lambda"].invocations[0]["Payload"]
    assert any(f.get("burst_group") == "cue-12.0" for f in payload["frames"])
    assert len(payload["frames"]) == 3  # 2 uniform + 1 burst


def test_worker_fails_clearly_on_silent_transcript():
    settings, clients = make_env()
    clients["s3"].objects["transcripts/silent.json"] = json.dumps(
        {"results": {"items": [], "transcripts": [{"transcript": ""}]}}
    ).encode("utf-8")
    result = run_worker_job(
        {
            "jobId": "jobSilent",
            "recipeId": "recSilent",
            "audioKey": "uploads/silent.mp3",
            "transcriptKey": "transcripts/silent.json",
        },
        settings=settings,
        clients=clients,
    )
    assert result["ok"] is False
    assert "couldn't hear any speech" in result["error"]
    assert clients["store"].get_recipe("recSilent")["status"] == "failed"


def test_enrich_is_noop_before_awaiting_frames():
    settings, clients = make_env()
    proc = route_api_request(
        http_event("POST", "/process", {"audioKey": "uploads/valid.mp4"}),
        settings=settings,
        clients=clients,
    )
    job_id = json.loads(proc["body"])["jobId"]
    resp = route_api_request(
        http_event("POST", "/enrich", {"jobId": job_id, "frames": []}),
        settings=settings,
        clients=clients,
    )
    assert json.loads(resp["body"])["status"] == "transcribing"
    assert clients["lambda"].invocations == []

