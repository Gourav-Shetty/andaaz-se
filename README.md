# Andaaz Se (`अंदाज़ से`)

> **Capture the cook, not just the dish.**  
> Turn a 2–3 minute Hinglish cooking audio or video clip into a followable recipe — clear English steps paired with sensory cues, `"thoda sa"` / `"andaaz se"` first-timer estimates, video keyframes aligned to vague gestures, clickable timestamps, and verbatim Devanagari + Romanized Hinglish quotes.

Built for **WeMakeDevs Winter Hacks 2026** (Bharat Builds Tour · AWS Builder Center).

---

## Architecture (Full Serverless on AWS, `us-east-1`)

```text
Browser (vanilla HTML/CSS/JS · live mic/camera recorder · client-side JPEG keyframe capture)
  ├── CloudFront (HTTPS, OAC) ──► Private FrontendBucket (S3)
  ├── POST /upload-url        ──► ApiFunction ──► presigned S3 PUT URLs (media + up to 16 JPEGs)
  ├── PUT audio/video + JPEGs ──► DataBucket (private S3: uploads/, frames/)
  ├── POST /process           ──► ApiFunction ──► Amazon Transcribe (hi-IN, word timestamps)
  ├── GET /status/{job}       ──► ApiFunction ──► checks Transcribe; when video frames exist it
  │                                                returns `awaiting_frames` with cue moments instead
  ├── POST /enrich            ──► ApiFunction ──► merges cue-anchored gesture bursts, atomically claims
  │                                                & async-invokes WorkerFunction (avoids ~30 s API GW timeout)
  ├── WorkerFunction          ──► ~30 s overlapping chunks + matching S3 keyframes
  │                                ──► Strands Agent on Bedrock Vision (Nova Pro default / Claude override)
  │                                ──► deterministic dedupe + nearest-frame pairing + editorial polish
  │                                ──► DynamoDB (Recipe + PipelineTrace)
  └── GET /recipe/{id}        ──► ApiFunction ──► DynamoDB + presigned S3 GET URLs (audio + keyframes)
```

Everything is wired in [template.yaml](template.yaml) with **AWS SAM** — zero Cognito, zero Step Functions, pay-per-request DynamoDB, async worker `MaximumRetryAttempts: 0`, private S3 buckets (CloudFront OAC for frontend, presigned URLs for media/frames), and 30-day S3 lifecycle expiry.

## Key Features
- **Cue-anchored gesture bursts:** after transcription, the browser re-seeks the still-selected clip around each cue moment ("thoda sa", "jab chamak aaye") and uploads a 3-frame burst tagged to that phrase. The agent compares the burst to describe motion and spoon/hand amounts the microphone can't capture, instead of matching whatever frame happened to land nearby.
- **Bilingual Hinglish quotes:** Every ingredient, `Cook's voice` quote, and sensory cue keeps verbatim Devanagari **plus** readable Romanized Hinglish with a `Both | Roman | हिन्दी` toggle.
- **Video keyframe gesture alignment:** Uploading or recording video automatically samples up to 16 lightweight JPEG frames (every ~10 s, max 640 px wide) in the browser — no `ffmpeg` Lambda layer needed. Strands sends matching frames straight into Bedrock Vision to inspect pan color, gloss, oil separation, and `"thoda sa"` spoon/hand gestures.
- **Live browser recording:** Record audio or video directly in the app over CloudFront HTTPS (`MediaRecorder`).
- **AWS Pipeline Trace:** Compact collapsible card on every recipe page showing the real `transcribeJobName`, chunk count, keyframes inspected, Bedrock model ID, worker latency, DynamoDB recipe ID, and S3 prefixes.
- **Featured AWS recipe hook:** Pass `-FeaturedRecipeId <recipeId>` to `deploy.ps1` after processing your best demo clip so visitors can immediately open a real AWS-generated recipe with audio, keyframes, and trace.

## Local Checks (no AWS credentials needed)

```powershell
pytest -v
Copy-Item frontend/config.example.js frontend/config.js
python -m http.server 8080 --directory frontend
```

## Deploy to AWS (`us-east-1`)

```powershell
winget install -e --id Amazon.AWSCLI
winget install -e --id Amazon.SAM-CLI
aws configure
```

Ensure **Amazon Nova Pro** (`us.amazon.nova-pro-v1:0`) is enabled in **Amazon Bedrock → Model access** (`us-east-1`), then:

```powershell
.\scripts\deploy.ps1 -Region us-east-1
```

To switch to Claude Sonnet:

```powershell
.\scripts\deploy.ps1 -Region us-east-1 -BedrockModelId us.anthropic.claude-3-5-sonnet-20241022-v2:0
```

To pin a real processed recipe as the homepage featured example:

```powershell
.\scripts\deploy.ps1 -Region us-east-1 -FeaturedRecipeId <recipeId>
```

### Generate Sample Audio & Smoke Test

```powershell
python scripts/generate_sample_audio.py --provider polly --output samples/gajar_halwa.mp3
python scripts/smoke_test.py --api-url <ApiUrl> --audio samples/gajar_halwa.mp3
```

## Submission Assets
See [SUBMISSION.md](SUBMISSION.md) for the hackathon writeup draft, AI coding tool disclosure, third-party credits/licences, `< 3:00` YouTube video script, and pre-submission checklist.

## Teardown (after judging)
```powershell
aws s3 rm s3://<FrontendBucketName> --recursive
aws s3 rm s3://<DataBucketName> --recursive
aws cloudformation delete-stack --stack-name andaaz-se --region us-east-1
```
Deactivate the temporary IAM access key after the event.
