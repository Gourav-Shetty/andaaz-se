# Andaaz Se: design

## Intent and the why

Hackathon entry for WeMakeDevs Winter Hacks 2026 (Bharat Builds Tour, with AWS Builder Center). Submission closes Sun Dec 20, 2026, midnight IST.

The idea: a family cook (dadi, mom, anyone) narrates while cooking, in Hinglish. The app turns that running commentary into a recipe a first-timer can actually follow, keeping the cues that matter: how the carrots should look before the milk goes in, what "thoda sa" means when you have to guess. The person following the recipe gets English instructions, with the cook's own Hindi phrases kept next to each cue so nothing of her voice is lost.

Why it matters: recipe apps flatten family cooking into clean steps; the real knowledge is in the improvisation and the senses. Andaaz Se captures the person, not just the dish.

## Goals

- Upload a 2–3 minute audio recording (or video's audio track) of cooking commentary.
- Transcribe with Amazon Transcribe (Hindi, word-level timestamps).
- Run a Strands Agent on Bedrock over timestamped transcript chunks to produce structured steps:
  - action in English
  - original Hindi phrase(s) behind it
  - ingredients with amounts, including vague ones ("thoda sa", "andaaz se") flagged as approximate
  - visual cue phrases ("until it looks glossy", "when the carrots turn golden")
  - start/end timestamps per step
- Merge chunk outputs into one coherent recipe: ordered steps, consolidated ingredient list, cues preserved.
- Show the recipe on a web page: steps with timestamps (so you can jump back to the audio), cues highlighted, ingredients list.
- Store recipes in DynamoDB; audio in S3.
- Deploy on AWS: S3 static frontend, Lambda backend, Transcribe, Bedrock, DynamoDB, wired with a SAM template (SAM is itself an AWS open-source tool).

## Non-goals

- Video frame analysis / gesture understanding (stretch, not in this build).
- Languages beyond Hindi/Hinglish.
- Real-time transcription while cooking.
- User accounts, multi-cooker sharing, mobile app.
- Publishing / social features.

## Anti-goals

- A pretty page that never processes real audio.
- Five half-working features instead of one working pipeline.
- Secrets committed to the repo.
- Over-architected infra (no Cognito, no Step Functions unless the pipeline forces it).

## Constraints

- Deadline: midnight IST, Dec 20. Solo. Student verification: done.
- AWS account has ~$105 in credits; usage must stay cheap (serverless only).
- Region: us-east-1.
- No AWS CLI or credentials on the dev machine yet; user provides an IAM user access key with AdministratorAccess (requested, pending).
- Bedrock model access needs one console click by the user.
- Node 24, Python 3.11, git available on the machine.

## Approaches

- **A. Full serverless on AWS** (S3 static frontend, Lambda, Transcribe, Strands on Bedrock, DynamoDB, SAM). Scores best on "Built on AWS", matches the brief's suggested stack (Transcribe, Strands, S3). More moving parts. **Picked.**
- **B. Single Lambda with a function URL** doing everything plus S3. Fewer parts, still on AWS, but weaker architecture story and the same credential requirement, so no real savings over A.
- **C. Local-first with AWS open-source tools** (Strands + LocalStack). Works with no credentials, but no live link and a weaker "on AWS" story.

A wins because the marginal effort over B is small (SAM template) and judging explicitly scores AWS usage.

## Decisions already made by the human

- Idea: Andaaz Se.
- Approach A (full serverless).
- Audio: TTS-generated Hinglish sample during development, plus a real recording for the final demo.
- Output language: English steps with the original Hindi phrases kept as cues.
- Hard-part depth: transcript-based (timestamps, cue extraction, vague quantities). Frame analysis is out.
- Region: us-east-1.
- Credentials: user creates an IAM user access key with AdministratorAccess; key can be deactivated after the event.
- No time-based cut line: per user instruction, milestones are ordered by risk and dependency, not by hours left.
- Async processing: worker Lambda for the Bedrock mapping/merge stage (my call, from the builder check).

## Architecture

```
Browser (static page on S3)
  |-- POST /upload-url  -> Lambda -> presigned S3 PUT URL
  |-- PUT audio        -> S3 bucket
  |-- POST /process    -> Lambda -> StartTranscriptionJob (hi-IN, word timestamps)
  |                        returns jobName
  |-- GET /status/:job  -> Lambda -> GetTranscriptionJob
  |                        when done: fetch transcript JSON from S3 and
  |                        async-invoke the worker Lambda; returns state
  |-- worker (async)   -> chunks transcript, runs Strands Agent (Bedrock),
  |                        merges, stores recipe in DynamoDB (status: done/failed)
  |-- GET /recipe/:id  -> Lambda -> DynamoDB -> recipe JSON (404 until done)
```

- **Frontend**: one static HTML page (vanilla JS, no build step): upload screen, processing screen with polling, recipe screen.
- **Backend**: Python Lambda(s) behind API Gateway HTTP API, defined in a SAM template.
- **Transcribe**: batch job, hi-IN, JSON output to an S3 output prefix.
- **Agent**: Strands Agents (Python) with a Bedrock model (Claude or Nova, whichever is enabled). Chunks of ~30 s with small overlap; each chunk returns JSON steps; a final merge pass deduplicates ingredients and orders steps.
- **Data**: one DynamoDB table, two item types: job records (job id, status, transcript key) and recipe records (id, title, status, steps, ingredients, createdAt, error). Processing is async because API Gateway caps a synchronous Lambda response at ~30 s, and 2–3 min of audio means 5–7 Bedrock calls plus a merge pass (builder-check question 1, settled as my call: async worker Lambda, self-invoked by the status endpoint).

## Demo

- 2–3 min video: the problem (family recipes lost), a live run with a real Hinglish recording, the resulting recipe page, one line on AWS architecture. The video is what judges see, so it gets made before polish.

## Testing

- Unit tests for transcript chunking, JSON validation, and the merge step, using a golden transcript fixture.
- End-to-end manual run with the TTS sample, then the real recording.

## What's left to the builder

- Exact Bedrock model, prompt design, and chunking parameters.
- UI look and copy.
- Repo layout, SAM template details, Lambda memory/timeouts.
- How the sample Hinglish audio gets generated (Polly or another TTS).
- Whether one Lambda or a few small ones.
