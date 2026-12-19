"""Environment-driven configuration for Andaaz Se Lambdas."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    data_bucket: str
    table_name: str
    aws_region: str = "us-east-1"
    bedrock_model_id: str = "us.amazon.nova-pro-v1:0"
    worker_function_name: str = ""
    chunk_seconds: float = 30.0
    overlap_seconds: float = 5.0
    allowed_origin: str = "*"
    max_upload_mb: int = 25
    presign_put_ttl_sec: int = 900
    presign_get_ttl_sec: int = 3600
    transcript_prefix: str = "transcripts"
    audio_prefix: str = "uploads"
    frames_prefix: str = "frames"
    max_frames: int = 16
    enable_editorial_merge: bool = True

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            data_bucket=os.environ.get("DATA_BUCKET", ""),
            table_name=os.environ.get("TABLE_NAME", ""),
            aws_region=os.environ.get("AWS_REGION", os.environ.get("AWS_DEFAULT_REGION", "us-east-1")),
            bedrock_model_id=os.environ.get("BEDROCK_MODEL_ID", "us.amazon.nova-pro-v1:0"),
            worker_function_name=os.environ.get("WORKER_FUNCTION_NAME", ""),
            chunk_seconds=float(os.environ.get("CHUNK_SECONDS", "30")),
            overlap_seconds=float(os.environ.get("OVERLAP_SECONDS", "5")),
            allowed_origin=os.environ.get("ALLOWED_ORIGIN", "*"),
            max_upload_mb=int(os.environ.get("MAX_UPLOAD_MB", "25")),
            presign_put_ttl_sec=int(os.environ.get("PRESIGN_PUT_TTL_SEC", "900")),
            presign_get_ttl_sec=int(os.environ.get("PRESIGN_GET_TTL_SEC", "3600")),
            enable_editorial_merge=os.environ.get("ENABLE_EDITORIAL_MERGE", "true").lower() == "true",
        )
