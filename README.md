# Andaaz Se (`अंदाज़ से`)

**Capture the cook, not just the dish.**

Turn a 2–3 minute Hinglish cooking audio or video clip into a followable recipe a first-timer can actually cook from — keeping the sensory cues, `"thoda sa"` / `"andaaz se"` estimates, 3-frame gesture bursts aligned to spoken cues, clickable timestamps, and verbatim Devanagari + Romanized Hinglish phrases intact.

[![Live App](https://img.shields.io/badge/Live%20App-CloudFront%20HTTPS-B24319?style=for-the-badge)](https://d1kcynb75jf19o.cloudfront.net)
[![Built on AWS](https://img.shields.io/badge/AWS-Serverless%20%2B%20Bedrock%20Vision-232F3E?style=for-the-badge&logo=amazonwebservices&logoColor=white)](template.yaml)
[![Strands Agents](https://img.shields.io/badge/Strands%20Agents-1.70.0-234C31?style=for-the-badge)](backend/src/agent.py)
[![Demo Video](https://img.shields.io/badge/Demo%20Video-YouTube%202%3A16-FF0000?style=for-the-badge&logo=youtube&logoColor=white)](https://youtu.be/jTboW6tdh9I)
[![Tests](https://img.shields.io/badge/pytest-41%20passing-234C31?style=for-the-badge)](tests/)

Built for **WeMakeDevs Winter Hacks 2026** (Bharat Builds Tour · AWS Builder Center).

---

## Live Links

| Resource | Link |
| --- | --- |
| **Live Web App (HTTPS)** | **https://d1kcynb75jf19o.cloudfront.net** |
| **Demo Video (YouTube, `2:16`)** | **https://youtu.be/jTboW6tdh9I** |
| **Featured Video Recipe (v2 · 22 frames, 15 gesture burst)** | [Paneer aur Shimla Mirch ki Subzi](https://d1kcynb75jf19o.cloudfront.net/?recipe=0889ab6548164e02) |
| **Audio-Only Recipe (TTS Hinglish sample)** | [Gajar ka Halwa (Dadi’s Andaaz)](https://d1kcynb75jf19o.cloudfront.net/?recipe=716df7b88bb04d90) |
| **API Gateway Health Check** | [`GET /health`](https://dk1a0eliva.execute-api.us-east-1.amazonaws.com/health) |

> **Tip:** Open the featured recipe above to inspect the **3-frame Gesture Burst · Bedrock Vision** filmstrips, toggle **`Both | Roman | हिन्दी`**, filter **`Andaaz se only`**, jump straight to spoken timestamps, and expand **`AWS Pipeline Trace`**.

---

## Why Andaaz Se?

Family cooking does not live in `"2 tbsp"` or `"simmer 11 minutes"`. It lives in Hinglish commentary:
- *“thoda sa ghee garam karo”* — how much is *thoda sa* when you have never cooked it?
- *“jab gajar mein halki si chamak aa jaye”* — what does that gloss actually look like?
- *“mutthi bhar cheeni, andaaz se”* — audio alone misses the spoonful and hand gesture.

Standard recipe apps flatten all of that into sterile steps. **Andaaz Se** keeps the cook's voice, pairs spoken Hindi cues with **video keyframes captured at the exact spoken cue moment**, and translates the intuition into beginner-friendly English steps.

---

## Key Features

- **Cue-Anchored 3-Frame Gesture Bursts (v2):** After Amazon Transcribe finishes, the backend detects spoken cue moments (*“thoda sa”*, *“andaaz se”*, *“jab chamak”*, *“daalo”*, etc.) and returns `awaiting_frames`. The browser re-seeks the in-memory video clip to capture a **3-frame burst (`t−1s`, `cue`, `t+1.5s`)** per cue, uploads them straight to private S3, and calls `POST /enrich`. Bedrock Vision compares the burst frames together instead of guessing from a single blind still, and the recipe UI renders the **3-frame filmstrip** right inside the step card.
- **Bilingual Hinglish Quotes (`Both | Roman | हिन्दी`):** Every ingredient, *Cook's voice* quote, and sensory cue preserves verbatim Devanagari **and** readable Romanized Hinglish, with a persisted toggle for Hindi and non-Devanagari readers alike.
- **Vague-Quantity Flagging (`Andaaz se`):** Automatically detects Hindi, Romanized Hinglish, and English approximate measurements (*thoda sa*, *andaaz se*, *mutthi bhar*, *chutki bhar*, *swad anusaar*, *to taste*, *as needed*) and pairs them with practical first-timer estimates plus an **`Andaaz se only`** ingredient filter.
- **6-Category Sensory Cues:** Tags cues as `Visual`, `Aroma`, `Texture`, `Sound`, `Timing`, and `Technique`, each linked to its exact timestamp.
- **Live Browser Recording + Zero-ffmpeg Uploads:** Record audio or video right in the browser over CloudFront HTTPS (`MediaRecorder`), or drag-and-drop MP3/M4A/WAV/OGG/WebM/FLAC/MP4/MOV (up to 25 MB). Uniform + cue-burst JPEG frames are sampled client-side on `<canvas>` (max 640 px wide) — no `ffmpeg` Lambda layer needed.
- **Silent-Clip Guard:** If Transcribe hears zero words, the worker fails cleanly before invoking Bedrock (zero wasted tokens) and surfaces *"We couldn't hear any speech in this clip."*
- **Resilient Multimodal Bedrock Execution:** Uses `BedrockModel(streaming=False)` (atomic `Converse` to avoid Nova Pro `ConverseStream` ToolUse glitches), with plain non-tool JSON fallback and text-only fallback if needed.
- **Living Editorial UI (Zero Build Step):** Warm kitchen-notebook aesthetic (`Fraunces`, `Plus Jakarta Sans`, `Noto Sans Devanagari`, `JetBrains Mono`) with shared-element sliding pills, word-by-word blur-spring hero entrance, scroll-linked reading hairline, live audio equalizer bars, spring lightbox `<dialog>`, Print/PDF styles, Markdown copy, shareable `?recipe=<id>` deep-links, and full `prefers-reduced-motion` support.
- **Built-In AWS Proof:** Every generated recipe includes a collapsible **`AWS Pipeline Trace`** card displaying the real `transcribeJobName`, region, Bedrock model ID, chunk count, keyframes (including gesture bursts), worker duration, DynamoDB recipe ID, and S3 prefixes.

---

## Architecture (Full Serverless on AWS, `us-east-1`)

```mermaid
flowchart LR
    U["Browser (Vanilla JS + Canvas + MediaRecorder)"]
    CF["CloudFront (HTTPS + OAC)"]
    FE["S3 FrontendBucket (Private)"]
    API["API Gateway (HTTP API v2)"]
    LA["ApiFunction Lambda (256 MB, 25 s)"]
    DB["DynamoDB (Single Table, PAY_PER_REQUEST)"]
    DATA["S3 DataBucket (uploads/, frames/, transcripts/)"]
    TX["Amazon Transcribe (hi-IN, word timestamps)"]
    LW["WorkerFunction Lambda (1024 MB, 300 s, retries=0)"]
    BR["Strands Agents + Bedrock Vision (Nova Pro)"]

    U -->|HTTPS| CF --> FE
    U -->|POST /upload-url, /process, /enrich| API --> LA
    U -.->|Presigned PUT media + JPEGs| DATA
    LA -->|Start/Get job| TX --> DATA
    LA -->|Conditional lock + async invoke| LW
    LA <--> DB
    LW -->|Read transcript + frames| DATA
    LW -->|Converse + JPEG bursts| BR
    LW -->|Save Recipe + PipelineTrace| DB
    U -->|GET /recipe/:id| API
```

### AWS Services Used

| Service | Role |
| --- | --- |
| **Amazon CloudFront + OAC** | Serves the app over HTTPS (required for `MediaRecorder` & clipboard) with `PriceClass_200` and keeps `FrontendBucket` 100% private. |
| **Amazon S3 (Private)** | Separate frontend bucket and encrypted media bucket (`uploads/`, `frames/`, `transcripts/`) with CORS and 30-day lifecycle expiry. |
| **API Gateway (HTTP API v2)** | Routes `GET /health`, `POST /upload-url`, `POST /process`, `GET /status/{job}`, `POST /enrich`, and `GET /recipe/{id}`. |
| **AWS Lambda (Python 3.11)** | `ApiFunction` handles presigning, Transcribe orchestration, and atomic worker claiming; `WorkerFunction` runs async Strands + Bedrock extraction (`MaximumRetryAttempts: 0`) so API Gateway's ~30 s timeout is never hit. |
| **Amazon Transcribe (`hi-IN`)** | Batch speech-to-text with word-level timestamps used for overlapping ~30 s utterance chunks and exact cue-moment anchoring. |
| **Strands Agents on Amazon Bedrock** | Default `us.amazon.nova-pro-v1:0` (overrideable to Claude via SAM parameter). Structured Pydantic extraction over chunks + intact cue-burst JPEG frames, deterministic overlap deduplication, bilingual ingredient consolidation, and editorial polish. |
| **Amazon DynamoDB** | Single-table (`pk`/`sk`), PAY_PER_REQUEST storage for job state, conditional single-shot worker lock, final recipes, and `PipelineTrace`. |
| **AWS SAM (`template.yaml`)** | Full infrastructure-as-code with scoped IAM policies and one-command deployment. |

---

## Verified Live Runs

| Recipe | Input | Transcribe Job | Chunks | Frames | Worker Time | Model |
| --- | --- | --- | --- | --- | --- | --- |
| [Paneer aur Shimla Mirch ki Subzi](https://d1kcynb75jf19o.cloudfront.net/?recipe=0889ab6548164e02) | 70 s Hinglish video (62.4 s speech) | `andaaz-d618231493164628` | 4 | **22 (15 gesture burst)** | 59.2 s | `us.amazon.nova-pro-v1:0` |
| [Gajar ka Halwa (Dadi’s Andaaz)](https://d1kcynb75jf19o.cloudfront.net/?recipe=716df7b88bb04d90) | 84 s TTS Hinglish audio | `andaaz-e2a9710bb40f4ec6` | 4 | 0 | 42 s | `us.amazon.nova-pro-v1:0` |

---

## Repository Structure

```text
andaaz-se/
├── template.yaml                    # AWS SAM template (CloudFront, OAC, S3, API GW, Lambdas, DynamoDB)
├── samconfig.toml.example           # Example us-east-1 SAM deploy config
├── backend/
│   ├── requirements.txt             # strands-agents>=1.20.0, boto3, pydantic
│   └── src/
│       ├── config.py                # Env-driven settings
│       ├── schema.py                # Pydantic v2 models (FrameRef, Cue, Step, PipelineTrace, Recipe)
│       ├── transcript.py            # Transcribe hi-IN parser & overlapping timestamped chunker
│       ├── cues.py                  # Deterministic Hinglish cue moment extraction & burst offsets
│       ├── merge.py                 # Vague-quantity flagging, bilingual consolidation, overlap dedupe
│       ├── agent.py                 # Strands Agents on Bedrock Vision (non-streaming + JSON fallback)
│       ├── store.py                 # Single-table DynamoDB repository + atomic worker lock
│       └── handlers.py              # HTTP API v2 routes (/upload-url, /process, /status, /enrich, /recipe) + worker
├── frontend/
│   ├── index.html                   # Single static page (zero build step)
│   ├── styles.css                   # Base kitchen-notebook design system & print styles
│   ├── v2.css                       # Motion layer (blur-spring hero, sliding pills, burst strip, hairline)
│   ├── app.js                       # Recorder, canvas keyframes/bursts, polling, playback, lightbox, pills
│   ├── sample-recipe.json           # Local offline fallback fixture
│   └── config.example.js            # Template for deploy-generated frontend/config.js
├── scripts/
│   ├── deploy.ps1                   # Builds Linux wheels (uv/Docker), deploys SAM, syncs S3, invalidates CF
│   ├── generate_sample_audio.py     # Hinglish Gajar ka Halwa MP3 via Amazon Polly or edge-tts
│   └── smoke_test.py                # Live E2E smoke test against deployed API
├── tests/                           # 41 pytest unit tests + golden hi-IN transcript fixture
├── docs/superpowers/                # Design specs & implementation plans (v1 + v2)
├── README.md
└── SUBMISSION.md                    # Winter Hacks writeup, disclosures & <3:00 video shot list
```

---

## Local Development & Tests (No AWS Required)

```powershell
# Run the full unit test suite (41 tests)
.\.venv\Scripts\pytest.exe -q

# Syntax-check frontend JavaScript
node --check frontend/app.js

# Preview locally (uses sample-recipe.json when apiBaseUrl is blank)
Copy-Item frontend/config.example.js frontend/config.js
python -m http.server 8080 --directory frontend
```

---

## Deploy Your Own Stack (`us-east-1`)

### Prerequisites
- AWS CLI + AWS SAM CLI configured (`aws configure`, region `us-east-1`).
- Amazon Bedrock access for **Amazon Nova Pro** (`us.amazon.nova-pro-v1:0`) in `us-east-1`.
- **Windows tip:** [scripts/deploy.ps1](scripts/deploy.ps1) automatically uses `uv pip install --python-platform x86_64-unknown-linux-gnu` when Docker isn't running *(avoid plain `pip --platform` on Windows — it evaluates `mcp`'s `pywin32` marker against Windows and silently backtracks `strands-agents` to `1.1.0`)*.

```powershell
# Deploy backend + CloudFront + S3 + DynamoDB
.\scripts\deploy.ps1 -Region us-east-1

# Optional: switch Bedrock model to Claude Sonnet
.\scripts\deploy.ps1 -Region us-east-1 -BedrockModelId us.anthropic.claude-3-5-sonnet-20241022-v2:0

# Optional: pin a real processed recipe as the homepage featured button
.\scripts\deploy.ps1 -Region us-east-1 -FeaturedRecipeId <recipeId>
```

### Generate Sample Audio & Run Smoke Test

```powershell
python scripts/generate_sample_audio.py --provider polly --output samples/gajar_halwa.mp3
python scripts/smoke_test.py --api-url <ApiUrl> --audio samples/gajar_halwa.mp3
```

---

## Teardown

```powershell
aws s3 rm s3://<FrontendBucketName> --recursive
aws s3 rm s3://<DataBucketName> --recursive
aws cloudformation delete-stack --stack-name andaaz-se --region us-east-1
```

Remember to deactivate or delete any temporary IAM access keys after the event.

---

## Credits & Disclosures

- **AI coding tools used:** Google Antigravity (Gemini) for design review, scaffolding, v1/v2.5 implementation, motion polish, tests, and live visual QA; OpenCode (SubQ Savant 1.4 Free) for v2 cue-anchored burst work, live verification, and packaging.
- **Third-party clip credit:** `@sanjeevkapoorkhazana` (YouTube) for the cooking clip used in the Paneer Jalfrezi test recipes.
- **Open-source libraries:** [`strands-agents`](https://github.com/strands-agents/sdk-python) (Apache-2.0), `boto3` (Apache-2.0), `pydantic` (MIT), AWS SAM.
- **Typography:** `Fraunces`, `Plus Jakarta Sans`, `Noto Sans Devanagari`, `JetBrains Mono` (Google Fonts, SIL Open Font License).

See [SUBMISSION.md](SUBMISSION.md) for the hackathon submission writeup and `< 3:00` demo video script.
