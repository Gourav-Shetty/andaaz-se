(function () {
  "use strict";

  const POLL_INTERVAL_MS = 3500;
  const MAX_UPLOAD_BYTES = 25 * 1024 * 1024;
  const MAX_KEYFRAMES = 16;
  const KEYFRAME_INTERVAL_SEC = 10;
  const KEYFRAME_MAX_WIDTH = 640;
  const RECENT_KEY = "andaaz_recent_recipes_v1";
  const ACTIVE_JOB_KEY = "andaaz_active_job_v1";
  const BURST_OFFSETS = [-1, 0, 1.5];
  const MAX_BURST_FRAMES = 24;
  const CHECKS_PREFIX = "andaaz_checks_v1_";
  const SCRIPT_MODE_KEY = "andaaz_script_mode_v1";

  const CUE_LABELS = {
    visual: "Visual",
    aroma: "Aroma",
    texture: "Texture",
    sound: "Sound",
    timing: "Timing",
    technique: "Technique",
  };

  const cfg = window.ANDAAZ_CONFIG || {};
  const state = {
    apiBaseUrl: (cfg.apiBaseUrl || "").replace(/\/+$/, ""),
    featuredRecipeId: (cfg.featuredRecipeId || "").trim(),
    selectedFile: null,
    capturedFrames: [], // [{ timestampSec, blob, previewUrl }]
    previewObjectUrl: null,
    currentRecipe: null,
    ingredientFilter: "all",
    scriptMode: loadScriptMode(),
    pollTimer: null,
    burstJobId: null,
    elapsedTimer: null,
    startedAtMs: 0,
    activeXhr: null,
    cancelled: false,
    toastTimer: null,
    checks: { ingredients: {}, steps: {} },
    lastAllDone: false,
    burstHeadingShown: false,
    recorder: null,
    recordStream: null,
    recordChunks: [],
    recordTimer: null,
    recordStartMs: 0,
  };

  const $ = (id) => document.getElementById(id);

  const reducedMotionQuery = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  const prefersReducedMotion = () => Boolean(reducedMotionQuery && reducedMotionQuery.matches);

  function scrambleText(node, finalText) {
    if (!node) return;
    if (prefersReducedMotion()) {
      node.textContent = finalText;
      return;
    }
    const glyphs = "अकखगघचछजझटठडढणतथदधनपफबभमयरलवशषसह";
    const total = 12;
    let frame = 0;
    const timer = setInterval(() => {
      frame += 1;
      const revealUpto = Math.floor((finalText.length * frame) / total);
      node.textContent = finalText
        .split("")
        .map((ch, idx) => (idx < revealUpto || ch === " " ? ch : glyphs[(idx + frame) % glyphs.length]))
        .join("");
      if (frame >= total) {
        clearInterval(timer);
        node.textContent = finalText;
      }
    }, 40);
  }

  function animateCount(node, to, ms = 700, template = "%d") {
    if (!node) return;
    const target = Number(to) || 0;
    if (prefersReducedMotion() || target <= 0) {
      node.textContent = template.replace("%d", String(target));
      return;
    }
    const start = performance.now();
    const tick = (now) => {
      const p = Math.min(1, (now - start) / ms);
      const value = Math.round(target * (1 - Math.pow(1 - p, 3)));
      node.textContent = template.replace("%d", String(value));
      if (p < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }

  function revealChildren(container, selector) {
    if (!container) return;
    const items = Array.from(container.querySelectorAll(selector));
    if (!items.length) return;
    if (prefersReducedMotion()) {
      items.forEach((node) => node.classList.add("is-in"));
      return;
    }
    items.forEach((node, i) => {
      node.style.setProperty("--i", String(i));
      node.classList.add("is-reveal");
    });

    const revealVisible = () => {
      const limitY = window.innerHeight + 120;
      items.forEach((node) => {
        if (node.classList.contains("is-in")) return;
        const rect = node.getBoundingClientRect();
        if (rect.top < limitY) node.classList.add("is-in");
      });
    };

    const io = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.add("is-in");
            io.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.01, rootMargin: "160px 0px" }
    );
    items.forEach((node) => io.observe(node));

    requestAnimationFrame(revealVisible);
    // Guarantee skipped cards during fast jump-scrolls never stay invisible.
    window.addEventListener("scroll", revealVisible, { passive: true });
    setTimeout(() => {
      items.forEach((node) => node.classList.add("is-in"));
      window.removeEventListener("scroll", revealVisible);
      io.disconnect();
    }, 950);
  }

  function syncIngredientsSticky() {
    const col = document.querySelector(".ingredients-col");
    const card = document.querySelector(".ingredients-card");
    if (!col || !card) return;
    const isDesktop = window.innerWidth > 860;
    const fitsViewport = card.offsetHeight <= window.innerHeight - 108;
    col.classList.toggle("is-sticky-fit", isDesktop && fitsViewport);
  }

  function updateSlidingPill(group) {
    if (!group) return;
    const pill = group.querySelector(".sliding-pill");
    const active = group.querySelector("button.is-active");
    if (!pill || !active || active.offsetWidth === 0) return;
    pill.style.width = `${active.offsetWidth}px`;
    pill.style.transform = `translateX(${active.offsetLeft}px)`;
    group.classList.add("pill-ready");
  }

  function mountSlidingPills() {
    document.querySelectorAll(".has-sliding-pill").forEach((group) => {
      if (!group.querySelector(".sliding-pill")) {
        const pill = document.createElement("span");
        pill.className = "sliding-pill";
        pill.setAttribute("aria-hidden", "true");
        group.prepend(pill);
      }
      updateSlidingPill(group);
    });
  }

  function updateScrollProgress() {
    const rail = $("recipe-scroll-progress");
    if (!rail || views.recipe.classList.contains("hidden")) return;
    const scrollable = Math.max(1, document.documentElement.scrollHeight - window.innerHeight);
    const pct = Math.min(1, Math.max(0, window.scrollY / scrollable));
    rail.style.setProperty("--scroll-p", pct.toFixed(4));
  }

  function burstConfetti(originEl) {
    if (!originEl || prefersReducedMotion()) return;
    const rect = originEl.getBoundingClientRect();
    const colors = ["#b24319", "#d4891a", "#234c31", "#6d4700", "#e8cfa0"];
    for (let i = 0; i < 30; i += 1) {
      const bit = document.createElement("span");
      bit.className = "confetti-bit";
      bit.style.left = `${rect.left + rect.width / 2}px`;
      bit.style.top = `${rect.top + rect.height / 2}px`;
      bit.style.background = colors[i % colors.length];
      bit.style.setProperty("--sz", `${6 + Math.round(Math.random() * 5)}px`);
      bit.style.setProperty("--dx", `${(Math.random() - 0.5) * 300}px`);
      bit.style.setProperty("--dy", `${-70 - Math.random() * 170}px`);
      bit.style.setProperty("--rot", `${(Math.random() - 0.5) * 620}deg`);
      document.body.appendChild(bit);
      bit.addEventListener("animationend", () => bit.remove(), { once: true });
    }
  }

  const views = {
    upload: $("view-upload"),
    processing: $("view-processing"),
    recipe: $("view-recipe"),
  };

  /* -------------------- Utilities -------------------- */
  function loadScriptMode() {
    try {
      const saved = localStorage.getItem(SCRIPT_MODE_KEY);
      if (saved === "both" || saved === "roman" || saved === "devanagari") return saved;
    } catch {
      // Ignore storage failures.
    }
    return "both";
  }

  function applyScriptMode(mode) {
    state.scriptMode = mode;
    $("view-recipe").dataset.scriptMode = mode;
    document.querySelectorAll(".script-btn").forEach((btn) => {
      const active = btn.dataset.script === mode;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", String(active));
    });
    updateSlidingPill(document.querySelector(".script-toggle"));
    try {
      localStorage.setItem(SCRIPT_MODE_KEY, mode);
    } catch {
      // Ignore storage failures.
    }
  }

  function fmtTime(sec) {
    const clamped = Math.max(0, Math.floor(Number(sec) || 0));
    const m = Math.floor(clamped / 60);
    const s = clamped % 60;
    return `${m}:${String(s).padStart(2, "0")}`;
  }

  function fmtBytes(bytes) {
    if (!bytes) return "";
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function showToast(msg) {
    const toast = $("toast");
    toast.textContent = msg;
    toast.setAttribute("aria-hidden", "false");
    toast.classList.add("is-visible");
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => {
      toast.classList.remove("is-visible");
      toast.setAttribute("aria-hidden", "true");
    }, 2600);
  }

  async function copyTextSafe(text) {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(ta);
    return ok;
  }

  function setView(name) {
    Object.entries(views).forEach(([key, section]) => {
      section.classList.toggle("hidden", key !== name);
    });
    const nextView = views[name];
    if (nextView && typeof nextView.animate === "function" && !prefersReducedMotion()) {
      nextView.animate(
        [
          { opacity: 0, transform: "translateY(10px)" },
          { opacity: 1, transform: "none" },
        ],
        { duration: 320, easing: "ease-out" }
      );
    }
    $("header-new-btn").classList.toggle("hidden", name === "upload");
    $("header-sample-btn").classList.toggle("hidden", name === "recipe");

    const titleMap = {
      upload: "Andaaz Se — Hinglish Cooking Notes to Recipe",
      processing: "Processing… — Andaaz Se",
      recipe: state.currentRecipe ? `${state.currentRecipe.title} — Andaaz Se` : "Recipe — Andaaz Se",
    };
    document.title = titleMap[name] || "Andaaz Se";

    const focusHeading = {
      upload: $("upload-heading"),
      processing: $("processing-heading"),
      recipe: $("recipe-title"),
    }[name];
    if (focusHeading) focusHeading.focus({ preventScroll: true });
    window.scrollTo({ top: 0, behavior: "instant" });
    requestAnimationFrame(() => {
      mountSlidingPills();
      syncIngredientsSticky();
      updateScrollProgress();
    });
  }

  function apiUrl(path) {
    return `${state.apiBaseUrl}${path}`;
  }

  async function apiJson(path, options = {}) {
    const resp = await fetch(apiUrl(path), options);
    let data = {};
    try {
      data = await resp.json();
    } catch {
      data = {};
    }
    if (!resp.ok) {
      throw new Error(data.error || `Request failed (${resp.status}).`);
    }
    return data;
  }

  function loadRecent() {
    try {
      return JSON.parse(localStorage.getItem(RECENT_KEY) || "[]");
    } catch {
      return [];
    }
  }

  function saveRecent(recipe) {
    if (!recipe || !recipe.id || recipe.is_sample) return;
    const list = loadRecent().filter((item) => item.id !== recipe.id);
    list.unshift({ id: recipe.id, title: recipe.title || "Untitled Recipe" });
    localStorage.setItem(RECENT_KEY, JSON.stringify(list.slice(0, 5)));
    renderRecent();
  }

  function clearActiveJob() {
    try {
      localStorage.removeItem(ACTIVE_JOB_KEY);
    } catch {
      // Ignore storage failures.
    }
  }

  function renderRecent() {
    const wrap = $("recent-recipes-wrap");
    const container = $("recent-recipes-list");
    container.innerHTML = "";
    const items = loadRecent();
    if (!items.length || !state.apiBaseUrl) {
      wrap.classList.add("hidden");
      return;
    }
    items.forEach((item) => {
      const btn = el("button", "btn btn-secondary btn-sm", item.title);
      btn.type = "button";
      btn.addEventListener("click", () => openRecipeById(item.id));
      container.appendChild(btn);
    });
    wrap.classList.remove("hidden");
  }

  function loadChecks(recipeId) {
    try {
      return JSON.parse(localStorage.getItem(CHECKS_PREFIX + recipeId) || '{"ingredients":{},"steps":{}}');
    } catch {
      return { ingredients: {}, steps: {} };
    }
  }

  function saveChecks(recipeId) {
    try {
      localStorage.setItem(CHECKS_PREFIX + recipeId, JSON.stringify(state.checks));
    } catch {
      // Storage full or unavailable.
    }
  }

  /* -------------------- Video Keyframe Extraction -------------------- */
  function clearCapturedFrames() {
    state.capturedFrames.forEach((f) => {
      if (f.previewUrl) URL.revokeObjectURL(f.previewUrl);
    });
    state.capturedFrames = [];
    $("captured-frames-strip").innerHTML = "";
    $("captured-frames-wrap").classList.add("hidden");
  }

  function isVideoCandidate(file) {
    if (!file) return false;
    return file.type.startsWith("video/") || /\.(mp4|mov|webm)$/i.test(file.name);
  }

  function probeVideoDuration(file) {
    return new Promise((resolve) => {
      const url = URL.createObjectURL(file);
      const video = document.createElement("video");
      video.muted = true;
      video.playsInline = true;
      video.preload = "metadata";
      video.src = url;
      const cleanup = () => {
        video.removeAttribute("src");
        video.load();
        URL.revokeObjectURL(url);
      };
      video.addEventListener(
        "error",
        () => {
          cleanup();
          resolve(0);
        },
        { once: true }
      );
      video.addEventListener(
        "loadedmetadata",
        () => {
          const duration = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : 0;
          cleanup();
          resolve(duration);
        },
        { once: true }
      );
    });
  }

  function captureFramesAtTimestamps(file, timestamps) {
    return new Promise((resolve) => {
      const url = URL.createObjectURL(file);
      const video = document.createElement("video");
      video.muted = true;
      video.playsInline = true;
      video.preload = "auto";
      video.src = url;

      const cleanup = () => {
        video.removeAttribute("src");
        video.load();
        URL.revokeObjectURL(url);
      };

      video.addEventListener(
        "error",
        () => {
          cleanup();
          resolve([]);
        },
        { once: true }
      );

      video.addEventListener(
        "loadedmetadata",
        async () => {
          if (!video.videoWidth || !video.videoHeight || !Number.isFinite(video.duration) || video.duration <= 0) {
            cleanup();
            resolve([]);
            return;
          }

          const duration = video.duration;
          const scale = Math.min(1, KEYFRAME_MAX_WIDTH / video.videoWidth);
          const canvas = document.createElement("canvas");
          canvas.width = Math.max(1, Math.round(video.videoWidth * scale));
          canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
          const ctx = canvas.getContext("2d");

          const frames = [];
          for (const ts of timestamps) {
            const ok = await new Promise((seekResolve) => {
              const onSeek = () => {
                video.removeEventListener("seeked", onSeek);
                seekResolve(true);
              };
              const timer = setTimeout(() => {
                video.removeEventListener("seeked", onSeek);
                seekResolve(false);
              }, 3000);
              video.addEventListener(
                "seeked",
                () => {
                  clearTimeout(timer);
                  onSeek();
                },
                { once: true }
              );
              video.currentTime = Math.min(ts, Math.max(0, duration - 0.2));
            });
            if (!ok) continue;
            ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
            const blob = await new Promise((r) => canvas.toBlob(r, "image/jpeg", 0.78));
            if (blob) frames.push({ timestampSec: ts, blob });
          }

          cleanup();
          resolve(frames);
        },
        { once: true }
      );
    });
  }

  async function extractVideoKeyframes(file) {
    const duration = await probeVideoDuration(file);
    if (!duration) return [];
    const step = Math.max(KEYFRAME_INTERVAL_SEC, duration / MAX_KEYFRAMES);
    const timestamps = [];
    for (let t = Math.min(2, duration * 0.1); t < duration - 0.5 && timestamps.length < MAX_KEYFRAMES; t += step) {
      timestamps.push(Number(t.toFixed(1)));
    }
    if (!timestamps.length) timestamps.push(Number((duration / 2).toFixed(1)));
    const captured = await captureFramesAtTimestamps(file, timestamps);
    return captured.map((f) => ({ ...f, previewUrl: URL.createObjectURL(f.blob) }));
  }

  function renderCapturedFramesStrip() {
    const wrap = $("captured-frames-wrap");
    const strip = $("captured-frames-strip");
    const label = $("captured-frames-label");
    strip.innerHTML = "";
    if (!state.capturedFrames.length) {
      wrap.classList.add("hidden");
      return;
    }
    label.textContent = `${state.capturedFrames.length} keyframe${state.capturedFrames.length === 1 ? "" : "s"} captured for Bedrock Vision gesture & cue analysis`;
    state.capturedFrames.forEach((f) => {
      const box = el("div", "frame-mini");
      const img = document.createElement("img");
      img.src = f.previewUrl;
      img.alt = `Video keyframe at ${fmtTime(f.timestampSec)}`;
      box.appendChild(img);
      box.appendChild(el("span", "mono", fmtTime(f.timestampSec)));
      strip.appendChild(box);
    });
    wrap.classList.remove("hidden");
  }

  /* -------------------- Upload / Record Tabs -------------------- */
  function stopLiveRecording(discard = false) {
    clearInterval(state.recordTimer);
    state.recordTimer = null;
    if (state.recorder && state.recorder.state !== "inactive") {
      if (discard) state.recorder.ondataavailable = null;
      state.recorder.stop();
    }
    if (state.recordStream) {
      state.recordStream.getTracks().forEach((t) => t.stop());
      state.recordStream = null;
    }
    $("live-record-video").srcObject = null;
    $("live-record-video").classList.add("hidden");
    $("record-active").classList.add("hidden");
    $("record-idle").classList.remove("hidden");
  }

  function switchInputMode(mode) {
    const isUpload = mode === "upload";
    $("panel-upload").classList.toggle("hidden", !isUpload);
    $("panel-record").classList.toggle("hidden", isUpload);
    $("tab-upload").classList.toggle("is-active", isUpload);
    $("tab-upload").setAttribute("aria-selected", String(isUpload));
    $("tab-record").classList.toggle("is-active", !isUpload);
    $("tab-record").setAttribute("aria-selected", String(!isUpload));
    updateSlidingPill(document.querySelector(".mode-tabs"));
    if (isUpload) stopLiveRecording(true);
  }

  function pickRecorderMime(withVideo) {
    const candidates = withVideo
      ? ["video/webm;codecs=vp8,opus", "video/webm", "video/mp4"]
      : ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg"];
    if (typeof MediaRecorder === "undefined") return "";
    return candidates.find((m) => MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(m)) || "";
  }

  async function startLiveRecording(withVideo) {
    showUploadError("");
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      showUploadError("Live recording requires HTTPS (or localhost) and a browser with camera/mic access.");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true, video: withVideo });
      state.recordStream = stream;
      state.recordChunks = [];

      const mime = pickRecorderMime(withVideo);
      const recorder = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
      state.recorder = recorder;

      if (withVideo) {
        const liveVid = $("live-record-video");
        liveVid.srcObject = stream;
        liveVid.classList.remove("hidden");
      }

      recorder.ondataavailable = (evt) => {
        if (evt.data && evt.data.size > 0) state.recordChunks.push(evt.data);
      };

      recorder.onstop = () => {
        if (!state.recordChunks.length) return;
        const type = recorder.mimeType || (withVideo ? "video/webm" : "audio/webm");
        const ext = type.includes("mp4") ? ".mp4" : type.includes("ogg") ? ".ogg" : ".webm";
        const blob = new Blob(state.recordChunks, { type });
        const file = new File([blob], `live-recording-${Date.now()}${ext}`, { type });
        switchInputMode("upload");
        setSelectedFile(file);
        showToast("Recording ready — review below and tap Turn into a Recipe");
      };

      recorder.start(1000);
      state.recordStartMs = Date.now();
      $("rec-timer").textContent = "0:00";
      $("rec-status-text").textContent = withVideo ? "Recording video…" : "Recording audio…";
      $("record-idle").classList.add("hidden");
      $("record-active").classList.remove("hidden");

      state.recordTimer = setInterval(() => {
        $("rec-timer").textContent = fmtTime((Date.now() - state.recordStartMs) / 1000);
      }, 500);
    } catch (err) {
      showUploadError(`Could not access ${withVideo ? "camera/microphone" : "microphone"}: ${err.message || err}`);
    }
  }

  /* -------------------- Upload View -------------------- */
  function showUploadError(msg) {
    const node = $("upload-error");
    if (!msg) {
      node.textContent = "";
      node.classList.add("hidden");
      return;
    }
    node.textContent = msg;
    node.classList.remove("hidden");
  }

  function validateAudioFile(file) {
    if (!file) return "Choose or record an audio/video clip first.";
    if (file.size > MAX_UPLOAD_BYTES) {
      return "That file is larger than 25 MB. Trim or compress it before uploading.";
    }
    const allowed = /\.(mp3|m4a|wav|mp4|mov|webm|ogg|flac|amr)$/i;
    const okMime = file.type.startsWith("audio/") || file.type.startsWith("video/");
    if (!allowed.test(file.name) && !okMime) {
      return "Please upload MP3, M4A, WAV, OGG, WebM, FLAC, MP4, or MOV.";
    }
    return null;
  }

  async function setSelectedFile(file) {
    showUploadError("");
    clearCapturedFrames();
    if (state.previewObjectUrl) {
      URL.revokeObjectURL(state.previewObjectUrl);
      state.previewObjectUrl = null;
    }
    state.selectedFile = file || null;
    const empty = $("dropzone-empty");
    const selected = $("dropzone-selected");
    const previewAudio = $("upload-preview-audio");
    const previewVideo = $("upload-preview-video");

    previewAudio.classList.add("hidden");
    previewVideo.classList.add("hidden");
    previewAudio.removeAttribute("src");
    previewVideo.removeAttribute("src");

    if (!file) {
      empty.classList.remove("hidden");
      selected.classList.add("hidden");
      return;
    }

    const err = validateAudioFile(file);
    if (err) {
      state.selectedFile = null;
      showUploadError(err);
      return;
    }

    $("selected-file-name").textContent = file.name;
    $("selected-file-meta").textContent = `${fmtBytes(file.size)} · ${file.type || "media"}`;
    state.previewObjectUrl = URL.createObjectURL(file);

    const videoMode = isVideoCandidate(file);
    if (videoMode) {
      previewVideo.src = state.previewObjectUrl;
      previewVideo.classList.remove("hidden");
    } else {
      previewAudio.src = state.previewObjectUrl;
      previewAudio.classList.remove("hidden");
    }

    empty.classList.add("hidden");
    selected.classList.remove("hidden");

    if (videoMode) {
      $("captured-frames-label").textContent = "Sampling keyframes for gesture & cue analysis…";
      $("captured-frames-wrap").classList.remove("hidden");
      const frames = await extractVideoKeyframes(file);
      if (state.selectedFile !== file) {
        frames.forEach((f) => URL.revokeObjectURL(f.previewUrl));
        return;
      }
      state.capturedFrames = frames;
      if (frames.length) {
        renderCapturedFramesStrip();
      } else {
        previewVideo.classList.add("hidden");
        previewAudio.src = state.previewObjectUrl;
        previewAudio.classList.remove("hidden");
        $("captured-frames-wrap").classList.add("hidden");
      }
    }
  }

  /* -------------------- Processing Flow -------------------- */
  function stopTimers() {
    clearTimeout(state.pollTimer);
    clearInterval(state.elapsedTimer);
    state.pollTimer = null;
    state.elapsedTimer = null;
    if (state.activeXhr) {
      state.activeXhr.abort();
      state.activeXhr = null;
    }
  }

  function setStage(activeStage, status = "active") {
    const order = ["upload", "transcribe", "agent", "save"];
    const activeIdx = order.indexOf(activeStage);
    document.querySelectorAll("#processing-stepper .step-row").forEach((row) => {
      const rowIdx = order.indexOf(row.dataset.stage);
      row.classList.remove("is-active", "is-done", "is-error");
      if (status === "done") {
        row.classList.add("is-done");
      } else if (rowIdx < activeIdx) {
        row.classList.add("is-done");
      } else if (rowIdx === activeIdx) {
        row.classList.add(status === "error" ? "is-error" : "is-active");
      }
    });
  }

  function showProcessingError(stage, message) {
    stopTimers();
    setStage(stage, "error");
    $("processing-error-msg").textContent = message;
    $("processing-error-box").classList.remove("hidden");
    $("processing-heading").textContent = "Something interrupted the recipe";
  }

  function uploadFileWithProgress(url, file, contentType) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      state.activeXhr = xhr;
      xhr.open("PUT", url, true);
      xhr.setRequestHeader("Content-Type", contentType);

      const wrap = $("upload-progress-wrap");
      const bar = $("upload-progress-bar");
      const fill = $("upload-progress-fill");
      const pctNode = $("upload-progress-pct");
      wrap.classList.remove("hidden");

      xhr.upload.addEventListener("progress", (evt) => {
        if (!evt.lengthComputable) return;
        const pct = Math.min(100, Math.round((evt.loaded / evt.total) * 100));
        fill.style.width = `${pct}%`;
        bar.setAttribute("aria-valuenow", String(pct));
        pctNode.textContent = `${pct}%`;
      });

      xhr.addEventListener("load", () => {
        state.activeXhr = null;
        if (xhr.status >= 200 && xhr.status < 300) {
          wrap.classList.add("hidden");
          resolve();
        } else {
          reject(new Error(`S3 upload failed (${xhr.status}). Check bucket CORS and presigned URL.`));
        }
      });

      xhr.addEventListener("error", () => {
        state.activeXhr = null;
        reject(new Error("Network error while uploading media to S3."));
      });

      xhr.addEventListener("abort", () => {
        state.activeXhr = null;
        reject(new Error("Upload cancelled."));
      });

      xhr.send(file);
    });
  }

  async function uploadFrameBlob(putUrl, blob) {
    const resp = await fetch(putUrl, {
      method: "PUT",
      headers: { "Content-Type": "image/jpeg" },
      body: blob,
    });
    if (!resp.ok) {
      throw new Error(`Keyframe upload failed (${resp.status}).`);
    }
  }

  async function enrichWithBurstFrames(jobId, cues) {
    const frames = [];
    const file = state.selectedFile;
    const cueList = Array.isArray(cues) ? cues : [];
    if (file && isVideoCandidate(file) && cueList.length) {
      const targets = new Map(); // timestampSec -> { phrase, burstGroup }
      cueList.forEach((cue) => {
        const anchor = Number(cue.anchorSec);
        if (!Number.isFinite(anchor)) return;
        BURST_OFFSETS.forEach((offset) => {
          const ts = Math.max(0, Number((anchor + offset).toFixed(2)));
          if (!targets.has(ts)) {
            targets.set(ts, { phrase: cue.phrase || "", burstGroup: `cue-${anchor}` });
          }
        });
      });
      const timestamps = Array.from(targets.keys()).slice(0, MAX_BURST_FRAMES);
      try {
        const captured = await captureFramesAtTimestamps(file, timestamps);
        if (captured.length) {
          const presign = await apiJson("/upload-url", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              fileName: file.name,
              contentType: file.type || undefined,
              frameTimestamps: captured.map((c) => c.timestampSec),
            }),
          });
          const uploads = presign.frameUploads || [];
          await Promise.all(
            uploads.map((fu, idx) =>
              captured[idx] ? uploadFrameBlob(fu.uploadUrl, captured[idx].blob) : Promise.resolve()
            )
          );
          uploads.forEach((fu, idx) => {
            const info = captured[idx] ? targets.get(captured[idx].timestampSec) : null;
            if (!fu || !info) return;
            frames.push({
              key: fu.key,
              timestampSec: fu.timestampSec,
              cuePhrase: info.phrase || null,
              burstGroup: info.burstGroup,
            });
          });
        }
      } catch {
        // Best effort: a failed burst never stalls the job.
      }
    }
    await apiJson("/enrich", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ jobId, frames }),
    });
  }

  async function startProcessing(file, titleHint) {
    if (!state.apiBaseUrl) {
      showUploadError("Live API URL is not configured yet. Click “Preview a sample recipe” or run scripts/deploy.ps1.");
      return;
    }

    state.cancelled = false;
    state.burstJobId = null;
    state.burstHeadingShown = false;
    stopTimers();
    $("processing-error-box").classList.add("hidden");
    scrambleText($("processing-heading"), "Writing down the recipe…");
    $("processing-file-name").textContent = file.name;
    $("stage-upload-desc").textContent = state.capturedFrames.length
      ? `Uploading media + ${state.capturedFrames.length} keyframes directly to S3.`
      : "Direct presigned PUT to your private S3 bucket.";
    $("elapsed-time").textContent = "0:00";
    $("upload-progress-fill").style.width = "0%";
    $("upload-progress-pct").textContent = "0%";
    setStage("upload", "active");
    setView("processing");

    state.startedAtMs = Date.now();
    state.elapsedTimer = setInterval(() => {
      $("elapsed-time").textContent = fmtTime((Date.now() - state.startedAtMs) / 1000);
    }, 1000);

    try {
      const frameTimestamps = state.capturedFrames.map((f) => f.timestampSec);
      const presign = await apiJson("/upload-url", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          fileName: file.name,
          contentType: file.type || undefined,
          fileSize: file.size,
          frameTimestamps: frameTimestamps.length ? frameTimestamps : undefined,
        }),
      });
      if (state.cancelled) return;

      await uploadFileWithProgress(presign.uploadUrl, file, presign.contentType);
      if (state.cancelled) return;

      const uploadedFrames = [];
      const frameUploads = presign.frameUploads || [];
      if (frameUploads.length && frameUploads.length === state.capturedFrames.length) {
        await Promise.all(
          frameUploads.map((fu, idx) =>
            uploadFrameBlob(fu.uploadUrl, state.capturedFrames[idx].blob).then(() => {
              uploadedFrames.push({ key: fu.key, timestampSec: fu.timestampSec });
            })
          )
        );
        uploadedFrames.sort((a, b) => a.timestampSec - b.timestampSec);
      }
      if (state.cancelled) return;

      setStage("transcribe", "active");
      const started = await apiJson("/process", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          audioKey: presign.audioKey,
          fileName: file.name,
          titleHint: titleHint || undefined,
          frames: uploadedFrames.length ? uploadedFrames : undefined,
        }),
      });
      if (state.cancelled) return;

      try {
        localStorage.setItem(
          ACTIVE_JOB_KEY,
          JSON.stringify({ jobId: started.jobId, recipeId: started.recipeId })
        );
      } catch {
        // Ignore storage failures.
      }
      pollStatus(started.jobId, started.recipeId);
    } catch (err) {
      if (state.cancelled) return;
      showProcessingError("upload", err.message || "Could not start processing.");
    }
  }

  async function pollStatus(jobId, recipeId) {
    if (state.cancelled) return;
    try {
      const status = await apiJson(`/status/${encodeURIComponent(jobId)}`);
      if (state.cancelled) return;

      if (status.status === "transcribing") {
        setStage("transcribe", "active");
        state.pollTimer = setTimeout(() => pollStatus(jobId, status.recipeId || recipeId), POLL_INTERVAL_MS);
        return;
      }

      if (status.status === "awaiting_frames") {
        setStage("agent", "active");
        if (!state.burstHeadingShown) {
          state.burstHeadingShown = true;
          scrambleText($("processing-heading"), "Watching hands at cue moments…");
          $("stage-agent-desc").textContent = "Capturing 3-frame gesture bursts around spoken cues.";
        }
        if (state.burstJobId !== jobId) {
          state.burstJobId = jobId;
          try {
            await enrichWithBurstFrames(jobId, status.cues || []);
          } catch {
            state.burstJobId = null;
          }
          if (state.cancelled) return;
        }
        state.pollTimer = setTimeout(() => pollStatus(jobId, status.recipeId || recipeId), POLL_INTERVAL_MS);
        return;
      }

      if (status.status === "processing") {
        if (state.burstHeadingShown) {
          state.burstHeadingShown = false;
          $("processing-heading").textContent = "Writing down the recipe…";
          $("stage-agent-desc").textContent = "Strands Agent on Amazon Bedrock reads overlapping chunks + cue bursts.";
        }
        setStage("agent", "active");
        state.pollTimer = setTimeout(() => pollStatus(jobId, status.recipeId || recipeId), POLL_INTERVAL_MS);
        return;
      }

      if (status.status === "failed") {
        clearActiveJob();
        showProcessingError("agent", status.error || "Recipe extraction failed.");
        return;
      }

      if (status.status === "done") {
        setStage("save", "active");
        const finalId = status.recipeId || recipeId;
        const recipe = await apiJson(`/recipe/${encodeURIComponent(finalId)}`);
        setStage("save", "done");
        stopTimers();
        clearActiveJob();
        saveRecent(recipe);
        updateUrlRecipeParam(finalId);
        renderRecipe(recipe);
        return;
      }

      state.pollTimer = setTimeout(() => pollStatus(jobId, recipeId), POLL_INTERVAL_MS);
    } catch (err) {
      if (state.cancelled) return;
      showProcessingError("transcribe", err.message || "Lost contact with the server while checking status.");
    }
  }

  function updateUrlRecipeParam(recipeId) {
    const url = new URL(window.location.href);
    if (recipeId) url.searchParams.set("recipe", recipeId);
    else url.searchParams.delete("recipe");
    window.history.replaceState({}, "", url.toString());
  }

  /* -------------------- Recipe Rendering -------------------- */
  function cueIconSvg(kind) {
    const paths = {
      visual: '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>',
      aroma: '<path d="M8 18c0-3 2-4 2-7s-2-4-2-7M12 18c0-3 2-4 2-7s-2-4-2-7M16 18c0-3 2-4 2-7s-2-4-2-7"/>',
      texture: '<path d="M12 3 4 9l8 6 8-6-8-6Z"/><path d="m4 15 8 6 8-6"/>',
      sound: '<path d="M11 5 6 9H2v6h4l5 4V5Z"/><path d="M15.5 8.5a5 5 0 0 1 0 7"/>',
      timing: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
      technique: '<path d="M14 4 20 10M5 19l5-1 9-9-4-4-9 9-1 5Z"/>',
    };
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("width", "14");
    svg.setAttribute("height", "14");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "2");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");
    svg.innerHTML = paths[kind] || paths.technique;
    return svg;
  }

  function renderIngredients() {
    const recipe = state.currentRecipe;
    const listEl = $("ingredient-list");
    const emptyEl = $("ingredients-empty");
    listEl.innerHTML = "";
    const allItems = recipe.ingredients || [];
    $("ingredients-count").textContent = String(allItems.length);

    const visible =
      state.ingredientFilter === "approx" ? allItems.filter((item) => Boolean(item.approximate)) : allItems;

    if (!visible.length) {
      emptyEl.classList.remove("hidden");
      return;
    }
    emptyEl.classList.add("hidden");

    visible.forEach((item) => {
      const idx = allItems.indexOf(item);
      const checked = Boolean(state.checks.ingredients[idx]);
      const li = el("li", `ingredient-item${checked ? " is-checked" : ""}`);

      const label = el("label", "ingredient-label");
      const input = document.createElement("input");
      input.type = "checkbox";
      input.className = "check-input";
      input.checked = checked;
      input.addEventListener("change", () => {
        state.checks.ingredients[idx] = input.checked;
        li.classList.toggle("is-checked", input.checked);
        saveChecks(recipe.id);
      });

      const body = el("div", "ingredient-body");
      body.appendChild(el("p", "ingredient-name", item.name));

      const amtRow = el("div", "ingredient-amount-row");
      amtRow.appendChild(el("span", "ingredient-amount", item.amount || "as needed"));
      if (item.approximate) amtRow.appendChild(el("span", "approx-badge", "~ Andaaz se"));
      body.appendChild(amtRow);

      if (item.original_phrase) {
        const hi = el("p", "ingredient-hindi script-hi", `“${item.original_phrase}”`);
        hi.setAttribute("lang", "hi");
        body.appendChild(hi);
      }
      if (item.original_roman) {
        body.appendChild(el("p", "ingredient-hindi script-roman", `“${item.original_roman}”`));
      }

      if (item.approximate && item.guidance) {
        body.appendChild(el("p", "ingredient-guidance", `First-timer guide: ${item.guidance}`));
      }

      label.appendChild(input);
      label.appendChild(body);
      li.appendChild(label);
      listEl.appendChild(li);
    });
    requestAnimationFrame(syncIngredientsSticky);
  }

  function updateStepsProgress() {
    const steps = (state.currentRecipe && state.currentRecipe.steps) || [];
    const doneCount = steps.filter((_, idx) => Boolean(state.checks.steps[idx])).length;
    $("steps-progress").textContent = `${doneCount} / ${steps.length} done`;
    const allDone = steps.length > 0 && doneCount === steps.length;
    if (allDone && !state.lastAllDone) burstConfetti($("steps-progress"));
    state.lastAllDone = allDone;
  }

  function openLightbox(src, caption) {
    const dlg = $("frame-lightbox");
    $("lightbox-img").src = src;
    $("lightbox-caption").textContent = caption;
    if (typeof dlg.showModal === "function") dlg.showModal();
  }

  function jumpToTimestamp(sec, stepIndex) {
    const audio = $("recipe-audio");
    const target = Math.max(0, Number(sec) || 0);
    highlightActiveStep(stepIndex, target);

    if (audio.src) {
      audio.currentTime = Math.min(target, audio.duration || target);
      audio.play().catch(() => {});
      $("audio-status-label").textContent = `Playing from ${fmtTime(target)}`;
    } else {
      $("audio-current").textContent = fmtTime(target);
      $("audio-scrubber").value = String(target);
      $("audio-status-label").textContent = `Sample preview · highlighted step at ${fmtTime(target)} (upload real audio to play)`;
    }
  }

  function highlightActiveStep(explicitIndex, timeSec) {
    const steps = (state.currentRecipe && state.currentRecipe.steps) || [];
    let activeIdx = explicitIndex;
    if (activeIdx === undefined || activeIdx === null) {
      activeIdx = steps.findIndex((s) => timeSec >= s.start_sec && timeSec <= s.end_sec + 0.5);
    }
    document.querySelectorAll("#steps-list .step-card").forEach((card, idx) => {
      card.classList.toggle("is-playing", idx === activeIdx);
    });
  }

  function groupBurstsByStep(steps, frames) {
    const groups = new Map(); // burstGroup -> FrameRef[]
    (frames || []).forEach((f) => {
      if (!f || !f.burst_group || !f.url) return;
      if (!groups.has(f.burst_group)) groups.set(f.burst_group, []);
      groups.get(f.burst_group).push(f);
    });
    const assigned = new Map(); // stepIdx -> [{ group, phrase, frames }]
    groups.forEach((list, groupId) => {
      list.sort((a, b) => (a.timestamp_sec || 0) - (b.timestamp_sec || 0));
      const midTs = list[Math.floor(list.length / 2)].timestamp_sec || 0;
      let bestIdx = -1;
      let bestDist = Infinity;
      steps.forEach((step, idx) => {
        if (midTs >= step.start_sec - 2.0 && midTs <= step.end_sec + 2.0) {
          const stepMid = (step.start_sec + step.end_sec) / 2;
          const dist = Math.abs(midTs - stepMid);
          if (dist < bestDist) {
            bestDist = dist;
            bestIdx = idx;
          }
        }
      });
      if (bestIdx !== -1 && !assigned.has(bestIdx)) {
        assigned.set(bestIdx, {
          group: groupId,
          phrase: list[0].cue_phrase || "",
          frames: list.slice(0, 3),
        });
      }
    });
    return assigned;
  }

  function attachTilt(btn) {
    if (!btn || prefersReducedMotion() || (window.matchMedia && !window.matchMedia("(hover: hover)").matches)) return;
    btn.addEventListener("pointermove", (evt) => {
      const r = btn.getBoundingClientRect();
      const x = (evt.clientX - r.left) / r.width - 0.5;
      const y = (evt.clientY - r.top) / r.height - 0.5;
      btn.style.transform = `perspective(700px) rotateY(${(x * 7).toFixed(2)}deg) rotateX(${(-y * 7).toFixed(2)}deg) translateY(-2px)`;
    });
    btn.addEventListener("pointerleave", () => {
      btn.style.transform = "";
    });
  }

  function renderSteps() {
    const recipe = state.currentRecipe;
    const listEl = $("steps-list");
    listEl.innerHTML = "";
    const steps = recipe.steps || [];
    const burstsByStep = groupBurstsByStep(steps, recipe.frames || []);

    steps.forEach((step, idx) => {
      const done = Boolean(state.checks.steps[idx]);
      const li = el("li", `card step-card${done ? " is-completed" : ""}`);
      li.dataset.stepIndex = String(idx);

      const top = el("div", "step-card-top");
      const numTitle = el("div", "step-num-title");
      numTitle.appendChild(el("span", "step-number", step.order || idx + 1));
      numTitle.appendChild(el("h3", "", step.title));

      const controls = el("div", "step-controls no-print");
      const tsBtn = el("button", "timestamp-btn", `▶ ${fmtTime(step.start_sec)} – ${fmtTime(step.end_sec)}`);
      tsBtn.type = "button";
      tsBtn.setAttribute("aria-label", `Jump to step ${step.order || idx + 1} at ${fmtTime(step.start_sec)}`);
      tsBtn.addEventListener("click", () => jumpToTimestamp(step.start_sec, idx));

      const doneLabel = el("label", "step-done-toggle");
      const doneInput = document.createElement("input");
      doneInput.type = "checkbox";
      doneInput.checked = done;
      doneInput.addEventListener("change", () => {
        state.checks.steps[idx] = doneInput.checked;
        li.classList.toggle("is-completed", doneInput.checked);
        saveChecks(recipe.id);
        updateStepsProgress();
      });
      doneLabel.appendChild(doneInput);
      doneLabel.appendChild(el("span", "", "Done"));

      controls.appendChild(tsBtn);
      controls.appendChild(doneLabel);
      top.appendChild(numTitle);
      top.appendChild(controls);
      li.appendChild(top);

      li.appendChild(el("p", "step-action", step.action_english));

      const burst = burstsByStep.get(idx);
      if (burst && burst.frames.length >= 2) {
        const block = el("div", "step-burst-block");
        const hdr = el("div", "burst-header");
        hdr.appendChild(el("span", "burst-badge", "Gesture burst · Bedrock Vision"));
        if (burst.phrase) {
          const phr = el("span", "burst-phrase", `“${burst.phrase}”`);
          phr.setAttribute("lang", "hi");
          hdr.appendChild(phr);
        }
        block.appendChild(hdr);

        const strip = el("div", "burst-strip");
        const roleLabels = burst.frames.length === 3 ? ["t−1s", "cue", "t+1.5s"] : burst.frames.map((_, i) => `#${i + 1}`);
        burst.frames.forEach((bf, bIdx) => {
          const fBtn = el("button", "burst-frame-btn");
          fBtn.type = "button";
          fBtn.setAttribute("aria-label", `Enlarge burst frame at ${fmtTime(bf.timestamp_sec)}`);
          const img = document.createElement("img");
          img.src = bf.url;
          img.loading = "lazy";
          img.alt = `Gesture burst frame ${bIdx + 1} at ${fmtTime(bf.timestamp_sec)}`;
          fBtn.appendChild(img);
          const metaRow = el("div", "burst-frame-meta");
          metaRow.appendChild(el("span", "burst-role-tag", roleLabels[bIdx] || ""));
          metaRow.appendChild(el("span", "burst-ts-tag", fmtTime(bf.timestamp_sec)));
          fBtn.appendChild(metaRow);
          fBtn.addEventListener("click", () =>
            openLightbox(bf.url, `Step ${step.order || idx + 1} burst (${roleLabels[bIdx]} · ${fmtTime(bf.timestamp_sec)}) — ${step.visual_note || burst.phrase || step.title}`)
          );
          strip.appendChild(fBtn);
        });
        block.appendChild(strip);

        if (step.visual_note) {
          const vn = el("p", "burst-vision-note");
          vn.appendChild(el("strong", "", "Motion / visual read: "));
          vn.appendChild(document.createTextNode(step.visual_note));
          block.appendChild(vn);
        }
        li.appendChild(block);
      } else if (step.frame_url) {
        const frameRow = el("div", "step-frame-row");
        const frameBtn = el("button", "step-frame-btn");
        frameBtn.type = "button";
        const frameTs = step.frame_timestamp_sec != null ? step.frame_timestamp_sec : step.start_sec;
        frameBtn.setAttribute("aria-label", `Enlarge video keyframe from ${fmtTime(frameTs)}`);
        const img = document.createElement("img");
        img.src = step.frame_url;
        img.alt = `Cooking frame at ${fmtTime(frameTs)} for step ${step.order || idx + 1}`;
        frameBtn.appendChild(img);
        frameBtn.appendChild(el("span", "step-frame-badge", fmtTime(frameTs)));
        frameBtn.addEventListener("click", () =>
          openLightbox(step.frame_url, `Step ${step.order || idx + 1} (${fmtTime(frameTs)}) — ${step.visual_note || step.title}`)
        );
        attachTilt(frameBtn);
        frameRow.appendChild(frameBtn);

        const copy = el("div", "step-visual-copy");
        copy.appendChild(el("p", "step-visual-label", "Video keyframe · Bedrock Vision"));
        copy.appendChild(
          el("p", "", step.visual_note || `Captured at ${fmtTime(frameTs)} to align spoken cues with the pan.`)
        );
        frameRow.appendChild(copy);
        li.appendChild(frameRow);
      }

      if (step.original_hindi || step.original_roman) {
        const quote = document.createElement("blockquote");
        quote.className = "step-hindi-quote";
        quote.appendChild(el("span", "step-hindi-label", "Cook’s voice"));
        if (step.original_hindi) {
          const hiSpan = el("span", "script-hi", `“${step.original_hindi}”`);
          hiSpan.setAttribute("lang", "hi");
          quote.appendChild(hiSpan);
        }
        if (step.original_roman) {
          quote.appendChild(el("span", "script-roman", `“${step.original_roman}”`));
        }
        li.appendChild(quote);
      }

      if (step.cues && step.cues.length) {
        const cuesGrid = el("div", "cues-grid");
        step.cues.forEach((cue) => {
          const card = el("div", "cue-card");
          const head = el("div", "cue-head");
          const kindBadge = el("span", "cue-kind");
          kindBadge.appendChild(cueIconSvg(cue.kind));
          kindBadge.appendChild(document.createTextNode(CUE_LABELS[cue.kind] || cue.kind));
          head.appendChild(kindBadge);

          if (cue.timestamp_sec !== undefined && cue.timestamp_sec !== null) {
            const cBtn = el("button", "cue-time-btn", fmtTime(cue.timestamp_sec));
            cBtn.type = "button";
            cBtn.setAttribute("aria-label", `Jump to cue at ${fmtTime(cue.timestamp_sec)}`);
            cBtn.addEventListener("click", () => jumpToTimestamp(cue.timestamp_sec, idx));
            head.appendChild(cBtn);
          }
          card.appendChild(head);
          card.appendChild(el("p", "cue-english", cue.english));
          if (cue.original_hindi) {
            const ch = el("p", "cue-hindi script-hi", `“${cue.original_hindi}”`);
            ch.setAttribute("lang", "hi");
            card.appendChild(ch);
          }
          if (cue.original_roman) {
            card.appendChild(el("p", "cue-hindi script-roman", `“${cue.original_roman}”`));
          }
          cuesGrid.appendChild(card);
        });
        li.appendChild(cuesGrid);
      }

      if (step.heat_or_vessel || step.tip) {
        const extras = el("div", "step-extras");
        if (step.heat_or_vessel) {
          const line = el("p");
          line.appendChild(el("strong", "", "Setup: "));
          line.appendChild(document.createTextNode(step.heat_or_vessel));
          extras.appendChild(line);
        }
        if (step.tip) {
          const line = el("p");
          line.appendChild(el("strong", "", "Tip: "));
          line.appendChild(document.createTextNode(step.tip));
          extras.appendChild(line);
        }
        li.appendChild(extras);
      }

      listEl.appendChild(li);
    });

    updateStepsProgress();
  }

  function renderAwsTrace(recipe) {
    const panel = $("aws-trace-panel");
    const grid = $("aws-trace-grid");
    grid.innerHTML = "";
    const trace = recipe.pipeline_trace;
    if (!trace) {
      panel.classList.add("hidden");
      return;
    }
    panel.classList.remove("hidden");
    panel.open = false;

    const totalFrames = trace.frame_count != null ? trace.frame_count : 0;
    const burstCount = (recipe.frames || []).filter((f) => Boolean(f.burst_group)).length;
    const framesLabel = burstCount > 0 ? `${totalFrames} (${burstCount} gesture burst)` : String(totalFrames);

    const rows = [
      ["Transcribe job", trace.transcribe_job_name || "—"],
      ["Region", trace.region || "us-east-1"],
      ["Bedrock model (Strands)", trace.model_id || recipe.model_id || "—"],
      ["Chunks analyzed", String(trace.chunk_count != null ? trace.chunk_count : "—")],
      ["Video keyframes inspected", framesLabel],
      ["Worker duration", trace.processing_sec ? `${trace.processing_sec} s` : "—"],
      ["DynamoDB recipe ID", trace.recipe_id || recipe.id || "—"],
      ["S3 prefixes", `${trace.audio_prefix || "uploads/"} · ${trace.transcript_prefix || "transcripts/"} · ${trace.frames_prefix || "frames/"}`],
    ];
    rows.forEach(([label, val]) => {
      const box = el("div", "trace-item");
      box.appendChild(el("dt", "", label));
      box.appendChild(el("dd", "", val));
      grid.appendChild(box);
    });
  }

  function setupAudioBar(recipe) {
    const audio = $("recipe-audio");
    const playBtn = $("audio-play-btn");
    const scrubber = $("audio-scrubber");
    const durNode = $("audio-duration");
    const curNode = $("audio-current");
    const statusLabel = $("audio-status-label");

    audio.pause();
    $("play-icon").classList.remove("hidden");
    $("pause-icon").classList.add("hidden");
    curNode.textContent = "0:00";

    const duration = Number(recipe.duration_sec) || 0;
    durNode.textContent = fmtTime(duration);
    scrubber.max = String(duration || 100);
    scrubber.value = "0";

    if (recipe.audio_url) {
      audio.src = recipe.audio_url;
      playBtn.disabled = false;
      scrubber.disabled = false;
      statusLabel.textContent = "Click any timestamp below to hear that moment";
    } else {
      audio.removeAttribute("src");
      playBtn.disabled = true;
      scrubber.disabled = true;
      statusLabel.textContent = recipe.is_sample
        ? "Sample preview (no audio file) — timestamps still highlight each step"
        : "Audio link expired — refresh to generate a new playback link";
    }
  }

  function renderRecipe(recipe) {
    state.currentRecipe = recipe;
    state.ingredientFilter = "all";
    state.checks = loadChecks(recipe.id);

    document.querySelectorAll(".filter-tab").forEach((tab) => {
      const active = tab.dataset.filter === "all";
      tab.classList.toggle("is-active", active);
      tab.setAttribute("aria-pressed", String(active));
    });

    applyScriptMode(state.scriptMode);

    $("sample-banner").classList.toggle("hidden", !recipe.is_sample);
    $("recipe-eyebrow").textContent = recipe.is_sample ? "Sample Kitchen Recipe" : "Recorded Kitchen Recipe";
    $("recipe-title").textContent = recipe.title || "Home-Style Recipe";
    $("recipe-summary").textContent = recipe.dish_summary || "";

    const meta = $("recipe-meta");
    meta.innerHTML = "";
    const approxCount = (recipe.ingredients || []).filter((i) => i.approximate).length;
    const frameCount = (recipe.frames || []).length;
    const burstCount = (recipe.frames || []).filter((f) => Boolean(f.burst_group)).length;
    const pills = [
      { text: `${fmtTime(recipe.duration_sec)} audio` },
      { text: `${(recipe.steps || []).length} steps` },
      ...(frameCount > 0 ? [{ text: burstCount > 0 ? `${frameCount} frames · ${burstCount} burst` : `${frameCount} keyframes` }] : []),
      ...(recipe.estimated_time ? [{ text: recipe.estimated_time }] : []),
      ...(recipe.servings_note ? [{ text: recipe.servings_note }] : []),
      ...(approxCount > 0 ? [{ text: `${approxCount} andaaz se`, cls: "meta-pill-approx" }] : []),
    ];
    pills.forEach((p) => {
      meta.appendChild(el("li", `meta-pill${p.cls ? " " + p.cls : ""}`, p.text));
    });

    $("transcript-lang").textContent = recipe.language || "hi-IN";
    $("transcript-preview").textContent = recipe.transcript_preview || "No transcript preview available.";
    $("transcript-panel").open = false;

    setupAudioBar(recipe);
    renderIngredients();
    state.lastAllDone = false;
    renderSteps();
    revealChildren($("steps-list"), ".step-card");
    Array.from(meta.querySelectorAll(".meta-pill")).forEach((node) => {
      const match = /^(\d+)\s/.exec(node.textContent || "");
      if (match) animateCount(node, Number(match[1]), 600, node.textContent.replace(/^\d+/, "%d"));
    });
    renderAwsTrace(recipe);
    setView("recipe");
  }

  function recipeToMarkdown(recipe) {
    const lines = [`# ${recipe.title}`, ""];
    if (recipe.dish_summary) lines.push(recipe.dish_summary, "");
    const meta = [
      recipe.estimated_time && `**Time:** ${recipe.estimated_time}`,
      recipe.servings_note && `**Servings:** ${recipe.servings_note}`,
      `**Audio length:** ${fmtTime(recipe.duration_sec)}`,
    ].filter(Boolean);
    if (meta.length) lines.push(meta.join(" · "), "");

    lines.push("## Ingredients", "");
    (recipe.ingredients || []).forEach((ing) => {
      const approx = ing.approximate ? " *(approx / andaaz se)*" : "";
      const guide = ing.guidance ? ` — ${ing.guidance}` : "";
      const quote = [ing.original_phrase, ing.original_roman].filter(Boolean).join(" / ");
      const quotePart = quote ? ` (“${quote}”)` : "";
      lines.push(`- **${ing.name}** — ${ing.amount}${approx}${quotePart}${guide}`);
    });

    lines.push("", "## Method", "");
    (recipe.steps || []).forEach((step, idx) => {
      lines.push(`### ${step.order || idx + 1}. ${step.title} (${fmtTime(step.start_sec)}–${fmtTime(step.end_sec)})`, "");
      lines.push(step.action_english, "");
      if (step.visual_note) lines.push(`*Keyframe visual note:* ${step.visual_note}`, "");
      if (step.original_hindi) lines.push(`> Cook’s voice: “${step.original_hindi}”`, "");
      if (step.original_roman) lines.push(`> *${step.original_roman}*`, "");
      (step.cues || []).forEach((cue) => {
        const ts = cue.timestamp_sec != null ? ` @ ${fmtTime(cue.timestamp_sec)}` : "";
        const roman = cue.original_roman ? ` / *${cue.original_roman}*` : "";
        lines.push(`- **${CUE_LABELS[cue.kind] || cue.kind} cue${ts}:** ${cue.english} (“${cue.original_hindi}”${roman})`);
      });
      if (step.tip) lines.push("", `*Tip:* ${step.tip}`);
      lines.push("");
    });
    return lines.join("\n").trim();
  }

  async function openFeaturedOrSample() {
    stopTimers();
    if (state.featuredRecipeId && state.apiBaseUrl) {
      await openRecipeById(state.featuredRecipeId);
      return;
    }
    try {
      const resp = await fetch("sample-recipe.json");
      if (!resp.ok) throw new Error("Sample recipe file could not be loaded.");
      const data = await resp.json();
      updateUrlRecipeParam(null);
      renderRecipe(data);
    } catch (err) {
      showUploadError(err.message);
    }
  }

  async function openRecipeById(recipeId) {
    if (!state.apiBaseUrl) {
      showUploadError("Cannot load shared recipe: live API URL is not configured yet.");
      return;
    }
    try {
      const recipe = await apiJson(`/recipe/${encodeURIComponent(recipeId)}`);
      saveRecent(recipe);
      updateUrlRecipeParam(recipeId);
      renderRecipe(recipe);
    } catch (err) {
      updateUrlRecipeParam(null);
      setView("upload");
      showUploadError(err.message || "Could not load that recipe.");
    }
  }

  function returnToUpload() {
    state.cancelled = true;
    state.burstJobId = null;
    clearActiveJob();
    stopTimers();
    stopLiveRecording(true);
    $("recipe-audio").pause();
    updateUrlRecipeParam(null);
    setView("upload");
  }

  /* -------------------- Wire Events -------------------- */
  function init() {
    if (!state.apiBaseUrl) {
      $("api-config-notice").classList.remove("hidden");
    }
    if (state.featuredRecipeId && state.apiBaseUrl) {
      $("sample-btn").textContent = "View featured AWS recipe";
      $("header-sample-btn").textContent = "Featured recipe";
    }
    renderRecent();

    // Navigation
    $("brand-home").addEventListener("click", returnToUpload);
    $("header-new-btn").addEventListener("click", returnToUpload);
    $("sample-banner-upload-btn").addEventListener("click", returnToUpload);
    $("retry-upload-btn").addEventListener("click", returnToUpload);
    $("cancel-processing-btn").addEventListener("click", returnToUpload);
    $("sample-btn").addEventListener("click", openFeaturedOrSample);
    $("header-sample-btn").addEventListener("click", openFeaturedOrSample);

    // Input mode tabs & recorder
    $("tab-upload").addEventListener("click", () => switchInputMode("upload"));
    $("tab-record").addEventListener("click", () => switchInputMode("record"));
    $("rec-audio-btn").addEventListener("click", () => startLiveRecording(false));
    $("rec-video-btn").addEventListener("click", () => startLiveRecording(true));
    $("rec-stop-btn").addEventListener("click", () => stopLiveRecording(false));

    // File picker & drag-and-drop
    const audioInput = $("audio-input");
    const dropzone = $("dropzone");
    audioInput.addEventListener("change", () => setSelectedFile(audioInput.files[0]));
    $("clear-file-btn").addEventListener("click", () => {
      audioInput.value = "";
      setSelectedFile(null);
    });

    ["dragenter", "dragover"].forEach((evtName) => {
      dropzone.addEventListener(evtName, (evt) => {
        evt.preventDefault();
        dropzone.classList.add("is-dragover");
      });
    });
    ["dragleave", "drop"].forEach((evtName) => {
      dropzone.addEventListener(evtName, (evt) => {
        evt.preventDefault();
        dropzone.classList.remove("is-dragover");
      });
    });
    dropzone.addEventListener("drop", (evt) => {
      const file = evt.dataTransfer && evt.dataTransfer.files && evt.dataTransfer.files[0];
      if (file) setSelectedFile(file);
    });

    // Submit form
    $("upload-form").addEventListener("submit", (evt) => {
      evt.preventDefault();
      const err = validateAudioFile(state.selectedFile);
      if (err) {
        showUploadError(err);
        return;
      }
      startProcessing(state.selectedFile, $("title-hint").value.trim());
    });

    // Script toggle (Both / Roman / Devanagari)
    document.querySelectorAll(".script-btn").forEach((btn) => {
      btn.addEventListener("click", () => applyScriptMode(btn.dataset.script));
    });

    // Ingredient filters
    document.querySelectorAll(".filter-tab").forEach((tab) => {
      tab.addEventListener("click", () => {
        state.ingredientFilter = tab.dataset.filter;
        document.querySelectorAll(".filter-tab").forEach((btn) => {
          const active = btn === tab;
          btn.classList.toggle("is-active", active);
          btn.setAttribute("aria-pressed", String(active));
        });
        updateSlidingPill(document.querySelector(".filter-tabs"));
        renderIngredients();
      });
    });

    // Lightbox dialog
    $("lightbox-close-btn").addEventListener("click", () => $("frame-lightbox").close());
    $("frame-lightbox").addEventListener("click", (evt) => {
      if (evt.target === $("frame-lightbox")) $("frame-lightbox").close();
    });

    // Audio player controls
    const audio = $("recipe-audio");
    const playBtn = $("audio-play-btn");
    const scrubber = $("audio-scrubber");

    playBtn.addEventListener("click", () => {
      if (!audio.src) return;
      if (audio.paused) audio.play().catch(() => {});
      else audio.pause();
    });
    audio.addEventListener("play", () => {
      $("play-icon").classList.add("hidden");
      $("pause-icon").classList.remove("hidden");
      $("audio-bar").classList.add("is-audio-playing");
      playBtn.setAttribute("aria-label", "Pause recording");
    });
    audio.addEventListener("pause", () => {
      $("play-icon").classList.remove("hidden");
      $("pause-icon").classList.add("hidden");
      $("audio-bar").classList.remove("is-audio-playing");
      playBtn.setAttribute("aria-label", "Play recording");
    });
    audio.addEventListener("loadedmetadata", () => {
      if (Number.isFinite(audio.duration) && audio.duration > 0) {
        scrubber.max = String(audio.duration);
        $("audio-duration").textContent = fmtTime(audio.duration);
      }
    });
    audio.addEventListener("timeupdate", () => {
      $("audio-current").textContent = fmtTime(audio.currentTime);
      scrubber.value = String(audio.currentTime);
      highlightActiveStep(null, audio.currentTime);
    });
    scrubber.addEventListener("input", () => {
      if (!audio.src) return;
      audio.currentTime = Number(scrubber.value) || 0;
    });

    // Toolbar actions
    $("print-btn").addEventListener("click", () => window.print());
    $("copy-md-btn").addEventListener("click", async () => {
      if (!state.currentRecipe) return;
      try {
        await copyTextSafe(recipeToMarkdown(state.currentRecipe));
        showToast("Copied recipe as Markdown");
      } catch {
        showToast("Copy blocked — use Print / PDF instead");
      }
    });
    $("share-link-btn").addEventListener("click", async () => {
      if (!state.currentRecipe) return;
      if (state.currentRecipe.is_sample) {
        showToast("Upload a recording to create a shareable link");
        return;
      }
      try {
        await copyTextSafe(window.location.href);
        showToast("Copied share link");
      } catch {
        showToast("Copy the address bar URL to share");
      }
    });

    // Primary button magnetic pull + spotlight
    document.querySelectorAll(".btn-primary").forEach((btn) => {
      btn.addEventListener("pointermove", (evt) => {
        const rect = btn.getBoundingClientRect();
        const relX = evt.clientX - rect.left;
        const relY = evt.clientY - rect.top;
        btn.style.setProperty("--mx", `${relX}px`);
        btn.style.setProperty("--my", `${relY}px`);
        if (!prefersReducedMotion() && window.matchMedia && window.matchMedia("(hover: hover)").matches) {
          const dx = ((relX / rect.width) - 0.5) * 6;
          const dy = ((relY / rect.height) - 0.5) * 4;
          btn.style.transform = `translate(${dx.toFixed(1)}px, ${dy.toFixed(1)}px)`;
        }
      });
      btn.addEventListener("pointerleave", () => {
        btn.style.transform = "";
      });
    });

    // Global scroll progress & sliding pill resize sync
    window.addEventListener("scroll", () => requestAnimationFrame(updateScrollProgress), { passive: true });
    window.addEventListener("resize", () => {
      document.querySelectorAll(".has-sliding-pill").forEach(updateSlidingPill);
      syncIngredientsSticky();
      updateScrollProgress();
    }, { passive: true });
    requestAnimationFrame(mountSlidingPills);

    // Direct ?recipe=<id> deep-link takes priority over any stale active job
    const params = new URLSearchParams(window.location.search);
    const initialRecipeId = params.get("recipe");
    if (initialRecipeId && state.apiBaseUrl) {
      openRecipeById(initialRecipeId);
      return;
    }

    // Resume an in-flight job after a reload
    try {
      const active = JSON.parse(localStorage.getItem(ACTIVE_JOB_KEY) || "null");
      if (active && active.jobId && state.apiBaseUrl) {
        $("processing-file-name").textContent = "Resuming active job…";
        state.startedAtMs = Date.now();
        $("elapsed-time").textContent = "0:00";
        state.elapsedTimer = setInterval(() => {
          $("elapsed-time").textContent = fmtTime((Date.now() - state.startedAtMs) / 1000);
        }, 1000);
        setView("processing");
        pollStatus(active.jobId, active.recipeId);
        return;
      }
    } catch {
      // Ignore storage failures.
    }
  }

  init();
})();
