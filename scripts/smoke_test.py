"""End-to-end smoke test against a deployed Andaaz Se API Gateway endpoint."""

from __future__ import annotations

import argparse
import json
import mimetypes
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def _request_json(url: str, method: str = "GET", payload: dict | None = None) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {url} failed ({exc.code}): {body}") from exc


def _put_file(url: str, path: Path, content_type: str) -> None:
    req = urllib.request.Request(
        url,
        data=path.read_bytes(),
        headers={"Content-Type": content_type},
        method="PUT",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        if resp.status >= 300:
            raise RuntimeError(f"S3 PUT failed ({resp.status})")


def main() -> None:
    parser = argparse.ArgumentParser(description="Smoke-test deployed Andaaz Se backend.")
    parser.add_argument("--api-url", required=True, help="Deployed ApiUrl output from SAM.")
    parser.add_argument("--audio", required=True, help="Path to local audio file (.mp3/.m4a/.wav).")
    parser.add_argument("--title-hint", default="", help="Optional dish name hint.")
    parser.add_argument("--timeout", type=int, default=300, help="Max wait seconds.")
    args = parser.parse_args()

    api = args.api_url.rstrip("/")
    audio_path = Path(args.audio)
    if not audio_path.exists():
        raise SystemExit(f"Audio file not found: {audio_path}")

    content_type = mimetypes.guess_type(audio_path.name)[0] or "audio/mpeg"
    print(f"1. Checking {api}/health ...")
    print("  ", _request_json(f"{api}/health"))

    print(f"2. Requesting upload URL for {audio_path.name} ({content_type}) ...")
    presign = _request_json(
        f"{api}/upload-url",
        method="POST",
        payload={
            "fileName": audio_path.name,
            "contentType": content_type,
            "fileSize": audio_path.stat().st_size,
        },
    )

    print(f"3. Uploading {audio_path.stat().st_size:,} bytes to S3 ...")
    _put_file(presign["uploadUrl"], audio_path, presign["contentType"])

    print("4. Starting Transcribe job ...")
    started = _request_json(
        f"{api}/process",
        method="POST",
        payload={
            "audioKey": presign["audioKey"],
            "fileName": audio_path.name,
            "titleHint": args.title_hint or None,
        },
    )
    job_id = started["jobId"]
    recipe_id = started["recipeId"]
    print(f"   jobId={job_id} recipeId={recipe_id}")

    deadline = time.time() + args.timeout
    last_status = None
    while time.time() < deadline:
        status = _request_json(f"{api}/status/{job_id}")
        cur = status.get("status")
        if cur != last_status:
            print(f"   status -> {cur} ({status.get('stage', '')})")
            last_status = cur
        if cur == "done":
            break
        if cur == "failed":
            raise SystemExit(f"Job failed: {status.get('error')}")
        time.sleep(4)
    else:
        raise SystemExit("Timed out waiting for recipe processing.")

    print("5. Fetching final recipe ...")
    recipe = _request_json(f"{api}/recipe/{recipe_id}")
    approx = sum(1 for i in recipe.get("ingredients", []) if i.get("approximate"))
    cues = sum(len(s.get("cues", [])) for s in recipe.get("steps", []))
    print(f"\nSUCCESS: {recipe.get('title')}")
    print(f"  Steps: {len(recipe.get('steps', []))} | Ingredients: {len(recipe.get('ingredients', []))} ({approx} approx) | Cues: {cues}")
    print(f"  Audio playback URL returned: {'yes' if recipe.get('audio_url') else 'no'}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
