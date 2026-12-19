# Andaaz Se v2: hard part completion + living UI (design)

Status: draft for approval. Builds on v1 (`2026-12-19-andaaz-se-design.md`), which is already live.

## Intent and the why

The event brief names the hard part: "Lining up what she says with what she does, especially when 'thoda sa' comes with a gesture the microphone can't capture." v1 approximates it, but frames are captured blind (uniform every 10 s, before transcription) and matched by nearest timestamp. v2 closes that gap and gives the product a living, animated feel without abandoning its warm identity.

## Goals

1. Capture keyframes at the exact moments a gesture matters (cue-anchored second pass), so a "thoda sa" at 0:33 gets frames at 0:32/0:33/0:34.5 instead of whatever fell at 0:30 or 0:40.
2. Let the model compare a burst of frames around a phrase and describe motion/amount, not just a single still.
3. Add an animation layer and fix real UI issues while keeping the existing theme (cream ground, rust accent, Fraunces + Plus Jakarta Sans + Noto Devanagari).
4. Show a clear error for clips with no speech instead of an empty "recipe".

## Non-goals

- No React/Vite migration. No Framer Motion or React Bits as libraries (they are React-only); their ideas are reimplemented in vanilla CSS/WAAPI.
- No ffmpeg in Lambda, no server-side frame extraction.
- No per-word semantic frame matching beyond what burst grouping gives.
- No redesign of the visual identity; no new pages.

## Anti-goals

- Breaking the working live app or its deploy script.
- Scroll-jacking, animation on every element, motion that ignores `prefers-reduced-motion`.
- Adding scheduler infra just to reap orphaned jobs.

## Constraints

- Frontend: vanilla HTML/CSS/JS, no build step, `S3 + CloudFront` static hosting.
- Backend: Python 3.11 Lambdas, SAM, API Gateway HTTP API (sync cap ~30 s), async worker, DynamoDB single table.
- Keep all commits within Dec 17-20, 2026 IST. Keep 27 existing tests green.
- Region us-east-1. Bedrock `us.amazon.nova-pro-v1:0`.

## Approaches

**Hard part (considered in conversation):**
1. Cue-anchored second pass (**picked**): transcribe first, return cue moments, browser re-captures a 3-frame burst per moment, then the agent runs.
2. Dense burst + temporal prompt: blind denser sampling; cheaper but still misses gestures between frames.
3. Server-side ffmpeg: exact frames without the browser, but an ffmpeg layer and heavier worker.

**UI (considered):**
- A. Vanilla animation layer + targeted polish (**picked**): zero-build, keeps identity, low risk.
- B. Full React + Framer Motion + React Bits migration: maximum library fidelity, but a rewrite of a working UI and a new build step in deploys.

## Design: workstream 1, cue-anchored second pass

### Cue detection (backend, deterministic)

From parsed utterances, find cue moments: utterances containing vague-quantity tokens (`thoda`, `sa`, `andaaz`, `mutthi`, `chutki`, `swad anusaar`, `as needed`, `to taste`, `थोड़ा`, `अंदाज़`, `मुट्ठी`, `चुटकी`) or sensory/action cue words (`jab`, `dekho`, `chamak`, `garam`, `pak`, `sek`, `boil`, `fry`, `daalo`, `kadhai`, `sunehra`, `brown`). Each moment: `{phrase, start_sec, end_sec, kind: quantity|visual|action}`. Cap at 6 moments, merged when overlapping. Burst anchor `t` is the word timestamp of the first matching token (fallback: utterance midpoint): gestures land on the spoken cue, not the utterance edges.

### API flow

- `POST /process`: as today (upload already happened; starts Transcribe). Job phase `transcribing`.
- `GET /status/{job}`:
  - Transcribe COMPLETED and job has video frames and cue moments: store cues + `enrich_deadline`, return `{status: "awaiting_frames", cues: [...]}`. Do NOT claim/invoke the worker yet.
  - Transcribe COMPLETED and (audio-only, or no cues, or `enrich_deadline` passed): claim and async-invoke the worker exactly as today.
- `POST /enrich {jobId, frames: [{key, timestampSec, cuePhrase}]}`: validates the job is `awaiting_frames`, uploads are presigned via the existing upload-url endpoint, conditionally claims the worker, invokes it with the full frame list (uniform + bursts). Idempotent: a second call after claim is a no-op success.
- `GET /recipe/{id}`: unchanged.
- No speech: `/status` enters `awaiting_frames` only when at least one cue moment exists. When the parsed transcript has zero words, the worker fails the job with a friendly "couldn't hear any speech" error instead of saving an empty recipe; the frontend shows it with a retry action.

### Browser flow (frontend)

After the "Transcribe" stage completes (status returns `awaiting_frames`), the app seeks the still-in-memory File/blob URL to each cue timestamp, captures 3 JPEGs per moment (`t-1`, `t`, `t+1.5`, clamped, deduped, existing canvas code reused), uploads them, posts `/enrich`, and resumes polling. If the video was audio-only, capture fails, or the user is on a slow connection: post `/enrich` with whatever burst frames exist (possibly none) so the pipeline never stalls.

### Agent prompt

- `FrameRef` gains optional `cue_phrase` and `burst_group` metadata.
- Prompt addition: when a burst of frames is tagged to a phrase, compare them and state what changes (oil appears, spoon fills, colour shifts), and use it to ground the vague-quantity `guidance`.
- Chunk selection prioritizes burst frames: every burst whose timestamps fall in the window is kept intact and exempt from the per-chunk cap; uniform frames are still even-sampled up to the cap. Total frames per chunk capped at 10.

### Failure modes

- Tab closed during `awaiting_frames`: acceptable orphan. The deadline check is opportunistic (only when `/status` is polled again), and the frontend persists the active job id in localStorage so a reopened tab resumes polling. If nobody returns, the job idles at zero compute and S3 lifecycle expiry cleans its media. No scheduler infra is added.
- Duplicate `/enrich`: conditional claim makes it idempotent.
- Seek/capture failure on a codec: skip that moment, keep the rest.

### Tests

Cue extraction (tokens, merging, cap), burst timestamp clamping/dedupe, enrich handler (claim once, no-op after), FrameRef round-trip with cue metadata, worker frame grouping, no-speech error path.

## Design: workstream 2, living UI + polish

Vanilla only: CSS transitions/keyframes + WAAPI + IntersectionObserver. Every effect has a `prefers-reduced-motion` rest state (content visible, nothing loops).

Motion inventory (keep theme: cream, rust, serif display):
- Hero entrance: headline blur-in per word, upload card spring-rise. Once on load.
- Processing: stage label scramble/typewriter, shimmering skeleton, progress bar easing.
- Recipe render: staggered step reveal, keyframe thumbnail hover zoom (1.02-1.03), count-up stat chips.
- Micro-interactions: button hover step + press, spotlight/magnetic primary button, copy/share confirm pulse.
- Completion: small confetti burst when all steps are checked done (skippable, reduced-motion aware).
- View transitions: upload → processing → recipe cross-fade/slide via WAAPI.

Polish fixes (from the live review):
- Ingredients panel: remove the nested scrollbar (page-level scroll instead).
- Muted text contrast to 4.5:1; visible `:focus-visible` rings on all interactive elements.
- Tap targets ≥ 44 px; check 320/390 px widths for overflow.
- Silent/no-speech input: API returns a clear error, frontend shows "we couldn't hear any speech in this clip" with retry.
- Recipe title hierarchy: clamp display size, chips wrap cleanly.

## Demo

Re-record the `< 3:00` walkthrough showing: video upload with burst frames appearing at cue moments, the recipe with vision notes, animations, AWS console + Pipeline Trace. Credit @sanjeevkapoorkhazana if the Sanjeev clip is used.

## What's left to the builder

- Exact cue keyword list and burst offsets; max burst frames vs Nova Pro image token budget.
- Whether `/enrich` reuses `/upload-url` or gets its own presigner.
- Concretely which CSS/WAAPI helpers to share across views.
- Animation timing curves and which two moments get the most polish.
- How the frontend keeps the File reference alive across the polling state machine.
