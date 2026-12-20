# Andaaz Se — Winter Hacks 2026 Submission Draft

> All links are live. Double-check the YouTube link in an incognito/signed-out browser and verify student status on AWS Builder Center before submitting.

---

## Short Writeup (copy-paste ready)

### The Problem
Every winter, family kitchens fill with dishes like *gajar ka halwa* that don't really live in written recipe books. When a parent or grandparent cooks, the real instructions aren't `"2 tbsp"` or `"cook for 11 minutes"` — they're Hinglish cues like *"thoda sa ghee garam karo"*, *"jab gaajar mein halki si chamak aa jaye"*, and *"mutthi bhar cheeni, andaaz se"*. Standard recipe apps flatten all of that into sterile steps, and audio alone can't capture what a hand gesture or spoonful actually looked like at `"thoda sa"`.

### What We Built: **Andaaz Se (`अंदाज़ से`)**
*Andaaz Se* turns a 2–3 minute Hinglish cooking audio or video clip into a followable recipe a first-timer can cook from — while keeping the cook's voice intact:
- **English steps + original Hindi & Romanized Hinglish quotes**, with a `Both | Roman | हिन्दी` toggle so both Hindi readers and non-Devanagari readers can follow effortlessly.
- **Vague-quantity detection (`"Andaaz se"`)** flagging phrases like *thoda sa*, *andaaz se*, *mutthi bhar*, and *chutki bhar* with practical starting estimates for beginners.
- **Sensory cue extraction** categorized as `Visual`, `Aroma`, `Texture`, `Sound`, `Timing`, and `Technique`, each linked to its exact audio timestamp.
- **Video keyframe + gesture alignment**: for video uploads or live browser video recordings, the client samples up to 16 lightweight JPEG keyframes (~1 every 10 s, max 640 px wide) straight into S3. Then, after transcription, it re-seeks the clip around each spoken cue moment and uploads a 3-frame burst per cue, tagged with the phrase, so Bedrock Vision compares the burst against "thoda sa" instead of a blind nearest frame. Each step displays its matched frame thumbnail and a visual note confirming pan gloss, color, or spoonful size.
- **Cook-along UI**: sticky audio player with timestamp jump and active-step tracking, checkable ingredients (`All` / `Andaaz se only` filter), Print/PDF, Markdown copy, shareable `?recipe=<id>` links, and an expandable **AWS Pipeline Trace** card showing real job metadata.

### Where AWS Fits (Full Serverless, `us-east-1`, AWS SAM)
- **Amazon CloudFront + Private Amazon S3 (OAC):** Serves the vanilla HTML/CSS/JS app over HTTPS (required for live browser `MediaRecorder` capture and clipboard copy) while keeping the frontend bucket private.
- **Amazon S3 (private media bucket + 30-day lifecycle):** Stores uploaded audio/video (`uploads/`), sampled JPEG keyframes (`frames/`), and Transcribe JSON outputs (`transcripts/`) via presigned PUT/GET URLs.
- **Amazon API Gateway (HTTP API v2) + AWS Lambda (Python 3.11):** `ApiFunction` handles presigning, starting/polling Transcribe, and serving recipes (`404` until ready). Because API Gateway caps sync responses around 30 s, it atomically claims a DynamoDB lock and asynchronously invokes `WorkerFunction` (`InvocationType='Event'`, `MaximumRetryAttempts: 0`).
- **Amazon Transcribe (`hi-IN`):** Batch transcription with word-level timestamps used to build 30 s overlapping utterance chunks anchored by `[MM:SS.d - MM:SS.d]`.
- **Strands Agents on Amazon Bedrock (`us.amazon.nova-pro-v1:0`, overrideable to Claude):** Multimodal Strands agent extracts structured Pydantic JSON (`ChunkExtraction`) from each chunk + its matching JPEG frames, then runs deterministic overlap deduplication, bilingual ingredient consolidation, nearest-frame pairing, and an optional editorial merge pass.
- **Amazon DynamoDB (single table, PAY_PER_REQUEST):** Stores job state (with conditional single-shot worker locking) and final recipes with `PipelineTrace`.
- **AWS SAM (`template.yaml`):** Infrastructure-as-code wiring all resources, CORS, CloudFront OAC, and scoped IAM roles.

### AI Coding Tools & Third-Party Credits
- **AI coding & media tools used:** Google Antigravity (Gemini) for design review, scaffolding, implementation, unit tests, visual QA, and video asset creation; OpenCode (SubQ Savant 1.4 Free) for live deployment verification, end-to-end browser testing, and submission packaging; ElevenLabs for the demo video voiceover; `invideo` for multitrack demo video editing and export.
- **Third-party clip credit:** @sanjeevkapoorkhazana (YouTube) for the cooking clip behind the Paneer Jalfrezi test recipe, if that clip appears in the demo video.
- **AWS SDKs / Frameworks:** `strands-agents` (Apache-2.0), `boto3` (Apache-2.0), `pydantic` (MIT), AWS SAM.
- **Fonts:** `Fraunces`, `Plus Jakarta Sans`, `Noto Sans Devanagari`, `JetBrains Mono` (Google Fonts, SIL Open Font License).

### Links
- **Public GitHub Repo:** https://github.com/Gourav-Shetty/andaaz-se (commit history strictly within Dec 17–20, 2026)
- **Live HTTPS App (CloudFront):** https://d1kcynb75jf19o.cloudfront.net
- **Demo Video (YouTube, `2:16`):** https://youtu.be/jTboW6tdh9I

---

## `< 3:00` YouTube Demo Video Script (Shot List)

Remember: **No live demo or call — judges only score what the video shows, and AWS must be visible on screen.**

| Time | Visual on Screen | Narration |
| --- | --- | --- |
| **0:00 – 0:20** | Warm opening slide or live app Upload screen (`https://<cloudfront>/`). | "Every winter my family makes gajar ka halwa by feel — *thoda sa ghee*, *jab chamak aa jaye*. Recipe apps flatten that into sterile lines, and audio alone misses what the hand actually did." |
| **0:20 – 0:45** | Upload a real Hinglish cooking video (`.mp4`) OR record live in browser; show the captured JPEG keyframe strip appear right inside the upload card; enter dish hint; click **Turn into a Recipe**. | "With *Andaaz Se*, you drop in or record a Hinglish cooking video. The browser captures lightweight keyframes right away so Bedrock Vision can see the spoon and pan alongside the narration." |
| **0:45 – 1:15** | Briefly show the Processing 4-stage stepper, then flash to the real AWS Console (S3 bucket `uploads/`, `frames/`, `transcripts/` + Transcribe `hi-IN` job or CloudWatch/DynamoDB item). | "Under the hood, CloudFront serves the app over HTTPS, API Gateway + Lambda hand the clip to Amazon Transcribe (`hi-IN`) for word-level timestamps, then trigger an async Lambda running a **Strands Agent on Bedrock Nova Pro** across overlapping chunks plus matching S3 keyframes, saving to DynamoDB." |
| **1:15 – 2:20** | Back on the generated Recipe page: toggle `Both` → `Roman` → `हिन्दी`; filter **Andaaz se only**; click a timestamp (`▶ 0:28`) to jump straight into real audio; enlarge a **Video keyframe** thumbnail showing the spoon/carrots & Bedrock Vision note. | "Now a first-timer gets clear English steps, verbatim Hindi quotes with a Roman toggle, vague amounts flagged with realistic estimates, sensory cues, and the exact video frame next to the spoken moment — tap any timestamp to hear the cook's own voice." |
| **2:20 – 2:45** | Expand **AWS Pipeline Trace** (showing real `transcribeJobName`, chunk count, keyframes inspected, `us.amazon.nova-pro-v1:0`, DynamoDB recipe ID) and show `template.yaml` briefly. | "Every recipe carries its live AWS trace — S3, CloudFront, API Gateway, Lambda, Transcribe, Strands Agents on Bedrock, DynamoDB, all deployed with AWS SAM. Thanks for watching!" |

---

## Pre-Submission Checklist
- [x] All changes committed & pushed to a **public** GitHub repo (commits strictly inside Dec 17–20, 2026 IST).
- [x] AWS stack deployed to `us-east-1` via `.\scripts\deploy.ps1`.
- [x] Real Hinglish video/audio run end-to-end (and optionally pinned via `-FeaturedRecipeId <recipeId>`).
- [x] YouTube demo uploaded (`2:16`, `< 3:00`) — verify it opens in a **signed-out/incognito window**.
- [x] AWS visibly shown in the video (live AWS run timelapse, architecture diagram, verified DynamoDB `pipeline_trace`).
- [ ] Student verification (SheerID) complete on AWS Builder Center with profile photo & bio + joined WeMakeDevs space.
- [x] AI coding tools disclosed in the submission form writeup.
- [ ] Submitted before **Sun Dec 20, 2026, midnight IST**.
