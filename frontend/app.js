/* PRISM — Post-Browser Web Agent Client */

(() => {
  "use strict";

  const state = {
    agentMode: "morph",
    blueprints: [],
    capsule: null,
    activeSurface: "brief",
    matrixWeights: {},
    matrixFilter: "",
    datasetFilter: "",
    flippedCards: new Set(),
    checkedActions: new Set(),
    isStreaming: false,
    speechPlaying: false,
    speechChapterIdx: 0,
    speechRate: 1.05,
    speechVoiceName: "",
    capsulesList: [],
    feedsList: [],
  };

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  // ------------------------------------------------------------------
  // Helpers
  // ------------------------------------------------------------------

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function showToast(msg) {
    const el = $("#toast");
    el.textContent = msg;
    el.classList.remove("is-hidden");
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => el.classList.add("is-hidden"), 2800);
  }

  function formatDuration(sec) {
    const m = Math.floor(sec / 60);
    const s = Math.max(0, Math.round(sec % 60));
    return m > 0 ? `${m}m ${String(s).padStart(2, "0")}s` : `${s}s`;
  }

  function renderCitePills(sourceIds) {
    if (!Array.isArray(sourceIds) || !sourceIds.length) return "";
    return sourceIds
      .map(
        (id) =>
          `<button type="button" class="cite-pill" data-cite-id="${escapeHtml(id)}" title="Inspect source ${escapeHtml(id)}">${escapeHtml(id)}</button>`
      )
      .join("");
  }

  function linkInlineCitations(text) {
    return escapeHtml(text).replace(
      /\[(S\d+)\]/g,
      (_, id) =>
        `<button type="button" class="cite-pill" data-cite-id="${id}" title="Inspect source ${id}">${id}</button>`
    );
  }

  // ------------------------------------------------------------------
  // Initialization
  // ------------------------------------------------------------------

  async function init() {
    bindEvents();
    await Promise.all([loadStatus(), loadBlueprints(), refreshLibrary()]);
    selectAgentMode("morph");
  }

  async function loadStatus() {
    try {
      const res = await fetch("/api/v1/status");
      if (!res.ok) return;
      const data = await res.json();
      const kMode = data.keenable_mode === "keyed" ? "Keenable Keyed" : "Keenable Live";
      const llm = data.active_llm_provider === "heuristic" ? "Structured Parser" : data.active_llm_provider;
      $("#engine-status").textContent = `${kMode} · ${llm}`;
    } catch {
      $("#engine-status").textContent = "Offline";
    }
  }

  async function loadBlueprints() {
    try {
      const res = await fetch("/api/v1/prism/blueprints");
      if (!res.ok) return;
      state.blueprints = await res.json();
    } catch {
      state.blueprints = [];
    }
  }

  async function refreshLibrary() {
    try {
      const [capRes, feedRes] = await Promise.all([
        fetch("/api/v1/prism/capsules"),
        fetch("/api/v1/prism/feeds"),
      ]);
      if (capRes.ok) state.capsulesList = await capRes.json();
      if (feedRes.ok) state.feedsList = await feedRes.json();
      $("#library-count").textContent = String(state.capsulesList.length + state.feedsList.length);
      renderLibraryDrawer();
    } catch {
      // ignore transient error
    }
  }

  function selectAgentMode(mode) {
    state.agentMode = mode;
    $$(".agent-tab").forEach((btn) => {
      const active = btn.dataset.mode === mode;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", String(active));
    });

    $("#schema-columns-row").classList.toggle("is-hidden", mode !== "schema");
    $("#btn-pin-feed-composer").classList.toggle("is-hidden", mode !== "pulse");

    const bp = state.blueprints.find((b) => b.mode === mode);
    if (bp) {
      $("#agent-explainer").innerHTML = `<strong>Replaces:</strong> ${escapeHtml(bp.replaces)} — ${escapeHtml(bp.description)}`;
      $("#starter-prompts").innerHTML = bp.starter_prompts
        .map(
          (p) =>
            `<button type="button" class="starter-chip" data-starter="${escapeHtml(p)}">${escapeHtml(p)}</button>`
        )
        .join("");
    }
  }

  // ------------------------------------------------------------------
  // Live SSE Stream Execution
  // ------------------------------------------------------------------

  async function runIntentStream(intentOverride) {
    if (state.isStreaming) return;
    const intent = (intentOverride ?? $("#intent-input").value).trim();
    if (intent.length < 3) return;
    $("#intent-input").value = intent;

    stopSpeech();
    state.isStreaming = true;
    $("#btn-synthesize").disabled = true;
    $("#btn-synthesize .btn-label").textContent = "Compiling…";

    const panel = $("#stream-panel");
    panel.classList.remove("is-hidden");
    $("#stream-queries").classList.add("is-hidden");
    $("#stream-queries").innerHTML = "";
    $("#stream-sources").classList.add("is-hidden");
    $("#stream-sources").innerHTML = "";
    setStreamStep("plan");
    $("#stream-status-text").textContent = "Planning zero-browser Keenable queries…";

    const startTs = performance.now();
    const timerHandle = setInterval(() => {
      const elapsed = ((performance.now() - startTs) / 1000).toFixed(1);
      $("#stream-timer").textContent = `${elapsed}s`;
    }, 100);

    const rawCols = $("#schema-columns-input").value.trim();
    const customColumns =
      state.agentMode === "schema" && rawCols
        ? rawCols.split(",").map((c) => c.trim()).filter(Boolean)
        : [];

    const payload = {
      intent,
      agent_mode: state.agentMode,
      custom_columns: customColumns,
      time_range: $("#time-range-select").value,
      deep_fetch: $("#deep-fetch-toggle").checked,
      max_sources: 6,
    };

    try {
      const resp = await fetch("/api/v1/prism/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });

      if (!resp.ok || !resp.body) {
        throw new Error(`Server returned HTTP ${resp.status}`);
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        const frames = buffer.split("\n\n");
        buffer = frames.pop() || "";

        for (const frame of frames) {
          const lines = frame.split("\n");
          let evName = "message";
          let dataStr = "";
          for (const line of lines) {
            if (line.startsWith("event:")) evName = line.slice(6).trim();
            else if (line.startsWith("data:")) dataStr += line.slice(5).trim();
          }
          if (!dataStr) continue;
          let parsed;
          try {
            parsed = JSON.parse(dataStr);
          } catch {
            continue;
          }
          handleStreamEvent(evName, parsed);
        }
      }
    } catch (err) {
      showToast(`Compilation error: ${err.message}`);
      $("#stream-status-text").textContent = `Error: ${err.message}`;
    } finally {
      clearInterval(timerHandle);
      state.isStreaming = false;
      $("#btn-synthesize").disabled = false;
      $("#btn-synthesize .btn-label").textContent = "Compile Surface";
    }
  }

  function setStreamStep(activeStep) {
    const order = ["plan", "search", "fetch", "synth"];
    const activeIdx = order.indexOf(activeStep);
    $$(".step-pill").forEach((pill) => {
      const idx = order.indexOf(pill.dataset.step);
      pill.classList.toggle("is-done", idx < activeIdx);
      pill.classList.toggle("is-active", idx === activeIdx);
    });
  }

  function handleStreamEvent(eventName, data) {
    if (eventName === "plan_ready") {
      setStreamStep("search");
      $("#stream-status-text").textContent = `Querying Keenable (${data.queries.length} parallel streams)…`;
      const qBox = $("#stream-queries");
      qBox.classList.remove("is-hidden");
      qBox.innerHTML = data.queries.map((q) => `<span class="query-tag">Q: ${escapeHtml(q)}</span>`).join("");
    } else if (eventName === "sources_acquired") {
      setStreamStep("fetch");
      $("#stream-status-text").textContent = `Acquired ${data.count} raw sources in ${data.search_ms}ms — fetching excerpts…`;
      const sBox = $("#stream-sources");
      sBox.classList.remove("is-hidden");
      sBox.innerHTML = (data.sources || [])
        .map(
          (s) =>
            `<span class="source-live-tag">${escapeHtml(s.source_id)} · ${escapeHtml(s.domain)}${s.is_independent ? " ★" : ""}</span>`
        )
        .join("");
    } else if (eventName === "deep_fetched") {
      setStreamStep("synth");
      $("#stream-status-text").textContent = `Fetched ${data.fetched_count} full streams (${data.fetch_ms}ms) — compiling 6 surfaces…`;
    } else if (eventName === "capsule_ready") {
      $("#stream-panel").classList.add("is-hidden");
      loadCapsuleIntoWorkspace(data);
      refreshLibrary();
    } else if (eventName === "error") {
      showToast(data.message || "Stream error");
    }
  }

  // ------------------------------------------------------------------
  // Workspace Rendering
  // ------------------------------------------------------------------

  function loadCapsuleIntoWorkspace(capsule) {
    stopSpeech();
    state.capsule = capsule;
    state.activeSurface = capsule.active_surface || capsule.recommended_surface || "brief";
    state.matrixFilter = "";
    state.datasetFilter = "";
    state.flippedCards = new Set();
    state.checkedActions = new Set();

    // Seed matrix weights from capsule criteria
    state.matrixWeights = {};
    for (const c of capsule.surfaces.matrix.criteria || []) {
      state.matrixWeights[c.key] = c.weight;
    }

    $("#command-stage").classList.add("is-compact");
    $("#workspace").classList.remove("is-hidden");

    // Header
    $("#capsule-agent-badge").textContent = `${capsule.agent_mode.toUpperCase()} AGENT`;
    $("#capsule-timestamp").textContent = new Date(capsule.updated_at).toLocaleTimeString([], {
      hour: "2-digit",
      minute: "2-digit",
    });
    $("#capsule-title").textContent = capsule.title;
    $("#capsule-subtitle").textContent = capsule.subtitle;
    $("#capsule-tldr").innerHTML = `<strong>Synthesis:</strong> ${linkInlineCitations(capsule.tldr)}`;

    // Key Metrics Strip
    const metricsEl = $("#capsule-metrics");
    metricsEl.innerHTML = (capsule.key_metrics || [])
      .map(
        (m) => `
      <div class="metric-item">
        <div class="metric-label">${escapeHtml(m.label)} ${renderCitePills(m.source_ids)}</div>
        <div class="metric-value">${escapeHtml(m.value)}</div>
        <div class="metric-detail">${escapeHtml(m.detail)}</div>
      </div>`
      )
      .join("");

    // Refraction Bar
    $("#sources-count-label").textContent = String((capsule.sources || []).length);
    $("#btn-download-md").href = `/api/v1/prism/capsules/${encodeURIComponent(capsule.capsule_id)}/brief.md`;
    updateSurfaceTabs();

    // Render active surface + drill history + telemetry + sources drawer
    renderActiveSurface();
    renderDrillHistory();
    renderTelemetry();
    renderSourcesDrawer();
  }

  function updateSurfaceTabs() {
    $$(".surface-tab").forEach((tab) => {
      tab.classList.toggle("is-active", tab.dataset.surface === state.activeSurface);
    });
  }

  function renderActiveSurface() {
    if (!state.capsule) return;
    const stage = $("#surface-stage");
    switch (state.activeSurface) {
      case "brief":
        stage.innerHTML = renderBriefSurface(state.capsule.surfaces.brief);
        break;
      case "matrix":
        stage.innerHTML = renderMatrixSurface(state.capsule.surfaces.matrix);
        bindMatrixInteractions();
        break;
      case "timeline":
        stage.innerHTML = renderTimelineSurface(state.capsule.surfaces.timeline);
        break;
      case "audio":
        stage.innerHTML = renderAudioSurface(state.capsule.surfaces.audio);
        bindAudioInteractions();
        break;
      case "deck":
        stage.innerHTML = renderDeckSurface(state.capsule.surfaces.deck);
        bindDeckInteractions();
        break;
      case "dataset":
        stage.innerHTML = renderDatasetSurface(state.capsule.surfaces.dataset);
        bindDatasetInteractions();
        break;
    }
  }

  // Surface 1: Editorial Brief
  function renderBriefSurface(brief) {
    const sectionsHtml = (brief.sections || [])
      .map((sec) => {
        const kickerClass = sec.signal_type === "caveat" ? "signal-kicker is-caveat" : "signal-kicker";
        const bullets = (sec.bullets || [])
          .map((b) => `<li>${linkInlineCitations(b)}</li>`)
          .join("");
        return `
        <section class="brief-section">
          <div class="${kickerClass}">${escapeHtml(sec.signal_type)} ${renderCitePills(sec.source_ids)}</div>
          <h3>${escapeHtml(sec.heading)}</h3>
          <p class="brief-summary">${linkInlineCitations(sec.summary)}</p>
          ${bullets ? `<ul class="brief-bullets">${bullets}</ul>` : ""}
        </section>`;
      })
      .join("");

    const contraHtml =
      brief.contradictions && brief.contradictions.length
        ? `<div class="brief-callout-box">
            <h4>Tension &amp; Verification Notes</h4>
            <ul class="brief-bullets">${brief.contradictions.map((c) => `<li>${linkInlineCitations(c)}</li>`).join("")}</ul>
          </div>`
        : "";

    const noiseHtml =
      brief.noise_filtered && brief.noise_filtered.length
        ? `<div class="noise-box">
            <strong>Zero-Browser Noise Stripped:</strong> ${brief.noise_filtered.map(escapeHtml).join(" · ")}
          </div>`
        : "";

    return `<div class="brief-grid">${sectionsHtml}${contraHtml}${noiseHtml}</div>`;
  }

  // Surface 2: Weighted Decision Matrix
  function computeWeightedScore(row, criteria) {
    let totalWeight = 0;
    let sum = 0;
    for (const c of criteria) {
      const w = state.matrixWeights[c.key] ?? c.weight;
      const val = row.scores?.[c.key] ?? 70;
      totalWeight += w;
      sum += val * w;
    }
    return totalWeight > 0 ? Math.round(sum / totalWeight) : 70;
  }

  function renderMatrixSurface(matrix) {
    const criteria = matrix.criteria || [];
    const slidersHtml = criteria
      .map((c) => {
        const w = state.matrixWeights[c.key] ?? c.weight;
        return `
        <div class="slider-item">
          <div class="slider-top">
            <label for="slider-${escapeHtml(c.key)}">${escapeHtml(c.label)}</label>
            <span class="mono" id="val-${escapeHtml(c.key)}">${w}%</span>
          </div>
          <input type="range" min="0" max="100" value="${w}" data-criterion="${escapeHtml(c.key)}" id="slider-${escapeHtml(c.key)}" />
          <div class="slider-desc">${escapeHtml(c.description)}</div>
        </div>`;
      })
      .join("");

    return `
      <div class="table-toolbar">
        <div>
          <strong>${escapeHtml(matrix.title)}</strong>
          <div class="row-sub">${escapeHtml(matrix.subtitle)}</div>
        </div>
        <input type="search" class="search-input-sm" id="matrix-filter-input" value="${escapeHtml(state.matrixFilter)}" placeholder="Filter rows…" />
      </div>
      ${slidersHtml ? `<div class="matrix-controls">${slidersHtml}</div>` : ""}
      <div class="matrix-table-wrap" id="matrix-table-mount">${renderMatrixTableInner(matrix)}</div>
    `;
  }

  function renderMatrixTableInner(matrix) {
    const criteria = matrix.criteria || [];
    const cols = matrix.columns || [];
    const filter = state.matrixFilter.trim().toLowerCase();

    const ranked = (matrix.rows || [])
      .map((row) => ({ row, score: computeWeightedScore(row, criteria) }))
      .filter(({ row }) => {
        if (!filter) return true;
        const blob = `${row.name} ${row.tagline} ${row.price_or_metric} ${Object.values(row.attributes || {}).join(" ")}`.toLowerCase();
        return blob.includes(filter);
      })
      .sort((a, b) => b.score - a.score);

    const headCols = cols.map((c) => `<th>${escapeHtml(c)}</th>`).join("");
    const bodyRows = ranked
      .map(({ row, score }, idx) => {
        const attrCells = cols.map((c) => `<td>${escapeHtml(row.attributes?.[c] ?? "—")}</td>`).join("");
        const pros = (row.pros || []).slice(0, 1).map((p) => `<div class="pro-line">+ ${escapeHtml(p)}</div>`).join("");
        const cons = (row.cons || []).slice(0, 1).map((c) => `<div class="con-line">− ${escapeHtml(c)}</div>`).join("");
        return `
        <tr>
          <td><span class="rank-badge ${idx === 0 ? "is-top" : ""}">#${idx + 1}</span></td>
          <td>
            <div class="row-name">${escapeHtml(row.name)} ${renderCitePills(row.source_ids)}</div>
            ${row.tagline ? `<div class="row-sub">${escapeHtml(row.tagline)}</div>` : ""}
            <div class="pros-cons">${pros}${cons}</div>
          </td>
          <td class="mono">${escapeHtml(row.price_or_metric || "—")}</td>
          ${attrCells}
          <td>
            <div class="score-bar-wrap">
              <div class="score-track"><div class="score-fill" style="width:${score}%"></div></div>
              <span class="mono">${score}</span>
            </div>
          </td>
        </tr>`;
      })
      .join("");

    return `
      <table class="data-table">
        <thead>
          <tr>
            <th>Rank</th>
            <th>Option</th>
            <th>Key Figure</th>
            ${headCols}
            <th>Fit Score</th>
          </tr>
        </thead>
        <tbody>${bodyRows || `<tr><td colspan="${cols.length + 4}">No matching rows.</td></tr>`}</tbody>
      </table>`;
  }

  function bindMatrixInteractions() {
    $$("input[data-criterion]").forEach((slider) => {
      slider.addEventListener("input", (e) => {
        const key = e.target.dataset.criterion;
        const val = Number(e.target.value);
        state.matrixWeights[key] = val;
        const label = $(`#val-${CSS.escape(key)}`);
        if (label) label.textContent = `${val}%`;
        const mount = $("#matrix-table-mount");
        if (mount && state.capsule) {
          mount.innerHTML = renderMatrixTableInner(state.capsule.surfaces.matrix);
        }
      });
    });

    const filterInput = $("#matrix-filter-input");
    if (filterInput) {
      filterInput.addEventListener("input", (e) => {
        state.matrixFilter = e.target.value;
        const mount = $("#matrix-table-mount");
        if (mount && state.capsule) {
          mount.innerHTML = renderMatrixTableInner(state.capsule.surfaces.matrix);
        }
      });
    }
  }

  // Surface 3: Timeline
  function renderTimelineSurface(timeline) {
    const nodes = (timeline.nodes || [])
      .map(
        (n) => `
      <div class="timeline-node ${n.significance === "change" || n.significance === "warning" ? "is-change" : ""}">
        <div class="timeline-date">${escapeHtml(n.date_label)} ${renderCitePills(n.source_ids)}</div>
        <h3 class="timeline-title">${escapeHtml(n.title)}</h3>
        <p class="timeline-detail">${linkInlineCitations(n.detail)}</p>
      </div>`
      )
      .join("");

    return `
      <div style="margin-bottom:1.25rem;">
        <strong>${escapeHtml(timeline.title)}</strong>
        <div class="row-sub">${escapeHtml(timeline.subtitle)}</div>
      </div>
      <div class="timeline-list">${nodes || "<p>No dated events extracted.</p>"}</div>
    `;
  }

  // Surface 4: Spoken Audio Briefing (Web Speech API)
  function renderAudioSurface(audio) {
    const supported = "speechSynthesis" in window;
    const chaptersHtml = (audio.chapters || [])
      .map(
        (ch, idx) => `
      <div class="chapter-card ${state.speechPlaying && state.speechChapterIdx === idx ? "is-playing" : ""}" data-chapter-idx="${idx}">
        <div class="chapter-head">
          <span>${ch.index}. ${escapeHtml(ch.title)} ${renderCitePills(ch.source_ids)}</span>
          <span class="mono" style="font-size:0.76rem;color:var(--ink-muted);">${formatDuration(ch.duration_sec)}</span>
        </div>
        <p class="chapter-script">${escapeHtml(ch.script)}</p>
      </div>`
      )
      .join("");

    return `
      <div class="audio-studio">
        <div class="audio-player-card">
          <div class="audio-player-top">
            <div>
              <div class="audio-kicker">${escapeHtml(audio.host_style)} · ${formatDuration(audio.total_duration_sec)}</div>
              <h3 class="audio-title">${escapeHtml(audio.title)}</h3>
            </div>
            <button type="button" class="btn-audio-ghost" id="btn-download-script">Download Script</button>
          </div>
          <div class="audio-controls">
            <button type="button" class="btn-audio" id="btn-audio-play" ${supported ? "" : "disabled"}>
              ${state.speechPlaying ? "Stop Playback" : "Play Briefing"}
            </button>
            <button type="button" class="btn-audio-ghost" id="btn-audio-next" ${supported ? "" : "disabled"}>Next Chapter</button>
            <select class="audio-select" id="audio-rate-select" aria-label="Playback speed">
              <option value="0.9" ${state.speechRate === 0.9 ? "selected" : ""}>0.9x</option>
              <option value="1.05" ${state.speechRate === 1.05 ? "selected" : ""}>1.05x</option>
              <option value="1.25" ${state.speechRate === 1.25 ? "selected" : ""}>1.25x</option>
              <option value="1.45" ${state.speechRate === 1.45 ? "selected" : ""}>1.45x</option>
            </select>
            <select class="audio-select" id="audio-voice-select" aria-label="Narrator voice"></select>
          </div>
          ${supported ? "" : `<p style="font-size:0.8rem;margin:0.75rem 0 0;color:#fca5a5;">Web Speech synthesis is unavailable in this environment — full spoken script is ready below.</p>`}
        </div>
        <div class="chapters-list">${chaptersHtml}</div>
      </div>
    `;
  }

  function populateVoices() {
    const sel = $("#audio-voice-select");
    if (!sel || !("speechSynthesis" in window)) return;
    const voices = window.speechSynthesis.getVoices().filter((v) => v.lang.startsWith("en"));
    sel.innerHTML =
      `<option value="">System Default Voice</option>` +
      voices
        .slice(0, 12)
        .map(
          (v) =>
            `<option value="${escapeHtml(v.name)}" ${v.name === state.speechVoiceName ? "selected" : ""}>${escapeHtml(v.name)}</option>`
        )
        .join("");
  }

  function speakChapter(idx) {
    if (!("speechSynthesis" in window) || !state.capsule) return;
    const chapters = state.capsule.surfaces.audio.chapters || [];
    if (idx >= chapters.length) {
      stopSpeech();
      return;
    }
    window.speechSynthesis.cancel();
    state.speechPlaying = true;
    state.speechChapterIdx = idx;
    updateAudioUIState();

    const ch = chapters[idx];
    const utt = new SpeechSynthesisUtterance(`${ch.title}. ${ch.script}`);
    utt.rate = state.speechRate;
    if (state.speechVoiceName) {
      const voice = window.speechSynthesis.getVoices().find((v) => v.name === state.speechVoiceName);
      if (voice) utt.voice = voice;
    }
    utt.onend = () => {
      if (state.speechPlaying) speakChapter(idx + 1);
    };
    utt.onerror = () => stopSpeech();
    window.speechSynthesis.speak(utt);
  }

  function stopSpeech() {
    state.speechPlaying = false;
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    updateAudioUIState();
  }

  function updateAudioUIState() {
    const playBtn = $("#btn-audio-play");
    if (playBtn) playBtn.textContent = state.speechPlaying ? "Stop Playback" : "Play Briefing";
    $$(".chapter-card").forEach((el) => {
      const idx = Number(el.dataset.chapterIdx);
      el.classList.toggle("is-playing", state.speechPlaying && idx === state.speechChapterIdx);
    });
  }

  function bindAudioInteractions() {
    populateVoices();
    if ("speechSynthesis" in window) {
      window.speechSynthesis.onvoiceschanged = populateVoices;
    }

    $("#btn-audio-play")?.addEventListener("click", () => {
      if (state.speechPlaying) stopSpeech();
      else speakChapter(state.speechChapterIdx || 0);
    });

    $("#btn-audio-next")?.addEventListener("click", () => {
      const len = state.capsule?.surfaces.audio.chapters?.length || 1;
      speakChapter((state.speechChapterIdx + 1) % len);
    });

    $("#audio-rate-select")?.addEventListener("change", (e) => {
      state.speechRate = Number(e.target.value);
      if (state.speechPlaying) speakChapter(state.speechChapterIdx);
    });

    $("#audio-voice-select")?.addEventListener("change", (e) => {
      state.speechVoiceName = e.target.value;
      if (state.speechPlaying) speakChapter(state.speechChapterIdx);
    });

    $$(".chapter-card").forEach((card) => {
      card.addEventListener("click", (e) => {
        if (e.target.closest(".cite-pill")) return;
        speakChapter(Number(card.dataset.chapterIdx));
      });
    });

    $("#btn-download-script")?.addEventListener("click", () => {
      if (!state.capsule) return;
      const audio = state.capsule.surfaces.audio;
      const text = [
        audio.title,
        "=".repeat(audio.title.length),
        "",
        ...audio.chapters.map((c) => `Chapter ${c.index}: ${c.title}\n${c.script}\n`),
      ].join("\n");
      const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${state.capsule.capsule_id}-audio-brief.txt`;
      a.click();
      URL.revokeObjectURL(url);
    });
  }

  // Surface 5: Interactive Deck & Checklist
  function renderDeckSurface(deck) {
    const cardsHtml = (deck.cards || [])
      .map((card) => {
        const flipped = state.flippedCards.has(card.id);
        return `
        <div class="flip-card ${flipped ? "is-flipped" : ""}" data-card-id="${escapeHtml(card.id)}" tabindex="0" role="button">
          <div>
            <div class="flip-tag">${escapeHtml(card.tag)} ${flipped ? renderCitePills(card.source_ids) : ""}</div>
            <div class="flip-body">${escapeHtml(flipped ? card.back : card.front)}</div>
          </div>
          <div class="flip-hint">${flipped ? "Grounded answer · click to flip back" : "Click to reveal answer →"}</div>
        </div>`;
      })
      .join("");

    const checkHtml = (deck.checklist || [])
      .map((item) => {
        const checked = state.checkedActions.has(item.id);
        return `
        <label class="check-item ${checked ? "is-checked" : ""}">
          <input type="checkbox" data-action-id="${escapeHtml(item.id)}" ${checked ? "checked" : ""} />
          <div>
            <div class="check-title">${escapeHtml(item.title)}</div>
            <div class="check-detail">${escapeHtml(item.detail)}</div>
          </div>
        </label>`;
      })
      .join("");

    return `
      <div class="table-toolbar">
        <div>
          <strong>${escapeHtml(deck.title)}</strong>
          <div class="row-sub">${escapeHtml(deck.subtitle)}</div>
        </div>
        <button type="button" class="btn-subtle" id="btn-flip-all">Flip All Cards</button>
      </div>
      <div class="deck-layout">
        <div class="flip-grid">${cardsHtml}</div>
        <div class="checklist-box">
          <h3>Action Checklist</h3>
          ${checkHtml || "<p class='row-sub'>No checklist items.</p>"}
        </div>
      </div>
    `;
  }

  function bindDeckInteractions() {
    $$(".flip-card").forEach((card) => {
      const toggle = (e) => {
        if (e.target.closest(".cite-pill")) return;
        const id = card.dataset.cardId;
        if (state.flippedCards.has(id)) state.flippedCards.delete(id);
        else state.flippedCards.add(id);
        renderActiveSurface();
      };
      card.addEventListener("click", toggle);
      card.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          toggle(e);
        }
      });
    });

    $("#btn-flip-all")?.addEventListener("click", () => {
      const cards = state.capsule?.surfaces.deck.cards || [];
      if (state.flippedCards.size === cards.length) state.flippedCards.clear();
      else cards.forEach((c) => state.flippedCards.add(c.id));
      renderActiveSurface();
    });

    $$("input[data-action-id]").forEach((box) => {
      box.addEventListener("change", (e) => {
        const id = e.target.dataset.actionId;
        if (e.target.checked) state.checkedActions.add(id);
        else state.checkedActions.delete(id);
        e.target.closest(".check-item")?.classList.toggle("is-checked", e.target.checked);
      });
    });
  }

  // Surface 6: Structured Dataset & Live API
  function renderDatasetSurface(ds) {
    const capId = encodeURIComponent(state.capsule.capsule_id);
    const jsonUrl = `${window.location.origin}/api/v1/prism/capsules/${capId}/data.json`;
    const csvUrl = `/api/v1/prism/capsules/${capId}/data.csv`;

    return `
      <div class="table-toolbar">
        <div>
          <strong>${escapeHtml(ds.title)}</strong>
          <div class="row-sub">${escapeHtml(ds.description)} (${(ds.rows || []).length} records)</div>
        </div>
        <div style="display:flex;gap:0.45rem;flex-wrap:wrap;align-items:center;">
          <input type="search" class="search-input-sm" id="dataset-filter-input" value="${escapeHtml(state.datasetFilter)}" placeholder="Search dataset…" />
          <a href="${csvUrl}" class="btn-subtle btn-link" download>Download CSV</a>
          <a href="/api/v1/prism/capsules/${capId}/data.json" class="btn-subtle btn-link" target="_blank" rel="noopener">Open JSON</a>
        </div>
      </div>

      <div class="matrix-table-wrap" id="dataset-table-mount">${renderDatasetTableInner(ds)}</div>

      <div class="api-card">
        <div class="api-card-head">
          <span class="mono">LIVE WEB-AS-AN-API ENDPOINT</span>
          <button type="button" class="btn-audio-ghost" id="btn-copy-curl">Copy curl</button>
        </div>
        <pre class="api-code" id="curl-snippet">curl -s "${escapeHtml(jsonUrl)}" | jq '.rows'</pre>
      </div>
    `;
  }

  function renderDatasetTableInner(ds) {
    const cols = ds.columns || [];
    const q = state.datasetFilter.trim().toLowerCase();
    const rows = (ds.rows || []).filter((r) => {
      if (!q) return true;
      return Object.values(r).join(" ").toLowerCase().includes(q);
    });

    const th = cols.map((c) => `<th>${escapeHtml(c)}</th>`).join("");
    const tr = rows
      .map((r) => {
        const tds = cols
          .map((c) => {
            const val = String(r[c] ?? "—");
            if (/^S\d+$/.test(val)) return `<td>${renderCitePills([val])}</td>`;
            if (val.startsWith("http://") || val.startsWith("https://")) {
              return `<td><a href="${escapeHtml(val)}" target="_blank" rel="noopener" class="source-title">${escapeHtml(val.slice(0, 42))}…</a></td>`;
            }
            return `<td>${escapeHtml(val)}</td>`;
          })
          .join("");
        return `<tr>${tds}</tr>`;
      })
      .join("");

    return `
      <table class="data-table">
        <thead><tr>${th}</tr></thead>
        <tbody>${tr || `<tr><td colspan="${cols.length || 1}">No matching records.</td></tr>`}</tbody>
      </table>`;
  }

  function bindDatasetInteractions() {
    $("#dataset-filter-input")?.addEventListener("input", (e) => {
      state.datasetFilter = e.target.value;
      const mount = $("#dataset-table-mount");
      if (mount && state.capsule) {
        mount.innerHTML = renderDatasetTableInner(state.capsule.surfaces.dataset);
      }
    });

    $("#btn-copy-curl")?.addEventListener("click", async () => {
      const cmd = $("#curl-snippet")?.textContent || "";
      try {
        await navigator.clipboard.writeText(cmd);
        showToast("Copied live API curl command");
      } catch {
        showToast("Copy unavailable — select snippet manually");
      }
    });
  }

  // ------------------------------------------------------------------
  // Drill-Down, Telemetry & Drawers
  // ------------------------------------------------------------------

  function renderDrillHistory() {
    const el = $("#drill-history");
    const items = state.capsule?.follow_ups || [];
    el.innerHTML = items
      .map(
        (f) => `
      <div class="drill-note">
        <div class="drill-q">Follow-up: ${escapeHtml(f.question)} ${renderCitePills(f.added_source_ids)}</div>
        <p class="drill-a">${linkInlineCitations(f.answer)}</p>
      </div>`
      )
      .join("");
  }

  function renderTelemetry() {
    const t = state.capsule?.telemetry;
    if (!t) return;
    $("#telemetry-footer").innerHTML = `
      <span>Total: ${t.total_latency_ms}ms (Keenable search ${t.search_latency_ms}ms)</span>
      <span>Webpages avoided: ${t.webpages_avoided}</span>
      <span>Est. HTML/JS skipped: ~${(t.estimated_html_kb_skipped / 1024).toFixed(1)} MB</span>
      <span>Pure signal distilled: ${t.pure_signal_kb} KB</span>
      <span>Engine: ${escapeHtml(t.llm_provider)} / ${escapeHtml(t.keenable_mode)}</span>
    `;
  }

  function renderSourcesDrawer(highlightId) {
    const body = $("#sources-drawer-body");
    const sources = state.capsule?.sources || [];
    body.innerHTML = sources
      .map(
        (s) => `
      <div class="source-card ${highlightId === s.source_id ? "is-highlighted" : ""}" id="src-card-${escapeHtml(s.source_id)}">
        <div class="source-head">
          <span class="meta-tag">${escapeHtml(s.source_id)} · ${escapeHtml(s.domain)}</span>
          <span class="mono" style="font-size:0.72rem;color:var(--ink-muted);">${escapeHtml((s.published_at || "Live").slice(0, 10))}</span>
        </div>
        <a href="${escapeHtml(s.url)}" target="_blank" rel="noopener" class="source-title">${escapeHtml(s.title)} ↗</a>
        <p class="source-excerpt">${escapeHtml((s.snippet || s.fetched_excerpt || "").slice(0, 280))}…</p>
      </div>`
      )
      .join("");
  }

  function renderLibraryDrawer() {
    const capPanel = $("#library-capsules-panel");
    if (!state.capsulesList.length) {
      capPanel.innerHTML = `<p class="row-sub">No Data Capsules compiled yet. Run any intent to save one automatically.</p>`;
    } else {
      capPanel.innerHTML = state.capsulesList
        .map(
          (c) => `
        <div class="lib-card" data-open-capsule="${escapeHtml(c.capsule_id)}">
          <div class="source-head">
            <span class="meta-tag">${escapeHtml(c.agent_mode)}</span>
            <span class="mono" style="font-size:0.72rem;color:var(--ink-muted);">${c.source_count} sources · ${c.total_latency_ms}ms</span>
          </div>
          <div class="row-name">${escapeHtml(c.title)}</div>
          <p class="source-excerpt">${escapeHtml(c.tldr.slice(0, 130))}…</p>
          <div class="lib-card-actions">
            <span class="mono" style="font-size:0.7rem;color:var(--ink-muted);">${escapeHtml(c.recommended_surface)}</span>
            <button type="button" class="btn-subtle btn-sm" data-delete-capsule="${escapeHtml(c.capsule_id)}">Delete</button>
          </div>
        </div>`
        )
        .join("");
    }

    const feedsEl = $("#feeds-list");
    if (!state.feedsList.length) {
      feedsEl.innerHTML = `<p class="row-sub">No Living Pulse Feeds yet. Pin any topic to monitor real web deltas without checking websites.</p>`;
    } else {
      feedsEl.innerHTML = state.feedsList
        .map((f) => {
          const deltaHtml = f.last_delta
            ? `<div class="delta-banner"><strong>Last delta (${f.last_delta.new_sources_count} new):</strong> ${escapeHtml(f.last_delta.summary.slice(0, 150))}</div>`
            : "";
          return `
          <div class="source-card" style="margin-top:0.7rem;">
            <div class="source-head">
              <span class="row-name">${escapeHtml(f.name)}</span>
              <span class="mono" style="font-size:0.7rem;color:var(--ink-muted);">${escapeHtml(f.time_range)}</span>
            </div>
            <div class="row-sub">${escapeHtml(f.intent)}</div>
            ${deltaHtml}
            <div class="lib-card-actions">
              <button type="button" class="btn-primary btn-sm" data-refresh-feed="${escapeHtml(f.feed_id)}">Refresh Delta</button>
              <button type="button" class="btn-subtle btn-sm" data-delete-feed="${escapeHtml(f.feed_id)}">Remove</button>
            </div>
          </div>`;
        })
        .join("");
    }
  }

  function openDrawer(drawerId) {
    closeAllDrawers();
    $("#drawer-backdrop").classList.remove("is-hidden");
    $(drawerId).classList.remove("is-hidden");
  }

  function closeAllDrawers() {
    $("#drawer-backdrop").classList.add("is-hidden");
    $("#sources-drawer").classList.add("is-hidden");
    $("#library-drawer").classList.add("is-hidden");
  }

  // ------------------------------------------------------------------
  // Event Binding
  // ------------------------------------------------------------------

  function bindEvents() {
    // Agent mode tabs
    $$(".agent-tab").forEach((tab) => {
      tab.addEventListener("click", () => selectAgentMode(tab.dataset.mode));
    });

    // Starter prompt chips
    $("#starter-prompts").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-starter]");
      if (!btn) return;
      runIntentStream(btn.dataset.starter);
    });

    // Intent submit & Cmd+Enter
    $("#intent-form").addEventListener("submit", (e) => {
      e.preventDefault();
      runIntentStream();
    });

    $("#intent-input").addEventListener("keydown", (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
        e.preventDefault();
        runIntentStream();
      }
    });

    // Surface Refraction tabs
    $$(".surface-tab").forEach((tab) => {
      tab.addEventListener("click", () => {
        if (!state.capsule) return;
        stopSpeech();
        state.activeSurface = tab.dataset.surface;
        updateSurfaceTabs();
        renderActiveSurface();
      });
    });

    // Custom Reshape bar
    $("#btn-toggle-reshape").addEventListener("click", () => {
      $("#reshape-form").classList.toggle("is-hidden");
      $("#reshape-input").focus();
    });
    $("#btn-cancel-reshape").addEventListener("click", () => {
      $("#reshape-form").classList.add("is-hidden");
    });
    $("#reshape-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!state.capsule) return;
      const instructions = $("#reshape-input").value.trim();
      if (!instructions) return;
      $("#btn-apply-reshape").disabled = true;
      $("#btn-apply-reshape").textContent = "Reshaping…";
      try {
        const res = await fetch(
          `/api/v1/prism/capsules/${encodeURIComponent(state.capsule.capsule_id)}/refract`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ target_surface: state.activeSurface, instructions }),
          }
        );
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const updated = await res.json();
        $("#reshape-input").value = "";
        $("#reshape-form").classList.add("is-hidden");
        loadCapsuleIntoWorkspace(updated);
        showToast("Surface refracted from cached Data Capsule");
      } catch (err) {
        showToast(`Refract failed: ${err.message}`);
      } finally {
        $("#btn-apply-reshape").disabled = false;
        $("#btn-apply-reshape").textContent = "Apply Lens";
      }
    });

    // Follow-up Drill-Down
    $("#drill-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!state.capsule) return;
      const question = $("#drill-input").value.trim();
      if (!question) return;
      $("#btn-drill-submit").disabled = true;
      $("#btn-drill-submit").textContent = "Querying…";
      try {
        const res = await fetch(
          `/api/v1/prism/capsules/${encodeURIComponent(state.capsule.capsule_id)}/drill`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              question,
              fetch_more_data: $("#drill-fetch-more").checked,
            }),
          }
        );
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const updated = await res.json();
        $("#drill-input").value = "";
        loadCapsuleIntoWorkspace(updated);
        showToast("Capsule updated with follow-up findings");
      } catch (err) {
        showToast(`Drill-down failed: ${err.message}`);
      } finally {
        $("#btn-drill-submit").disabled = false;
        $("#btn-drill-submit").textContent = "Drill Down";
      }
    });

    // Click any [S#] citation pill -> open & highlight Provenance Drawer
    document.addEventListener("click", (e) => {
      const citeBtn = e.target.closest("[data-cite-id]");
      if (!citeBtn || !state.capsule) return;
      const sid = citeBtn.dataset.citeId;
      renderSourcesDrawer(sid);
      openDrawer("#sources-drawer");
      setTimeout(() => {
        $(`#src-card-${CSS.escape(sid)}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
      }, 60);
    });

    // Drawers
    $("#btn-open-sources").addEventListener("click", () => {
      renderSourcesDrawer();
      openDrawer("#sources-drawer");
    });
    $("#btn-open-library").addEventListener("click", () => {
      refreshLibrary();
      openDrawer("#library-drawer");
    });
    $("#drawer-backdrop").addEventListener("click", closeAllDrawers);
    $$("[data-close-drawer]").forEach((b) => b.addEventListener("click", closeAllDrawers));

    // Library drawer tabs
    $$(".drawer-tab").forEach((tab) => {
      tab.addEventListener("click", () => {
        const target = tab.dataset.libTab;
        $$(".drawer-tab").forEach((t) => t.classList.toggle("is-active", t === tab));
        $("#library-capsules-panel").classList.toggle("is-hidden", target !== "capsules");
        $("#library-feeds-panel").classList.toggle("is-hidden", target !== "feeds");
      });
    });

    // Library capsule open / delete
    $("#library-capsules-panel").addEventListener("click", async (e) => {
      const delBtn = e.target.closest("[data-delete-capsule]");
      if (delBtn) {
        e.stopPropagation();
        const id = delBtn.dataset.deleteCapsule;
        await fetch(`/api/v1/prism/capsules/${encodeURIComponent(id)}`, { method: "DELETE" });
        await refreshLibrary();
        showToast("Capsule deleted");
        return;
      }
      const card = e.target.closest("[data-open-capsule]");
      if (!card) return;
      const res = await fetch(`/api/v1/prism/capsules/${encodeURIComponent(card.dataset.openCapsule)}`);
      if (res.ok) {
        loadCapsuleIntoWorkspace(await res.json());
        closeAllDrawers();
      }
    });

    // Pin Living Feed from composer or current capsule
    const pinFeed = async (name, intent) => {
      if (!intent || intent.length < 3) {
        showToast("Enter a topic intent first");
        return;
      }
      const res = await fetch("/api/v1/prism/feeds", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: name.slice(0, 60),
          intent,
          agent_mode: "pulse",
          time_range: "month",
        }),
      });
      if (res.ok) {
        await refreshLibrary();
        showToast("Pinned as Living Pulse Feed");
      }
    };

    $("#btn-pin-feed-composer").addEventListener("click", () => {
      const intent = $("#intent-input").value.trim();
      pinFeed(intent, intent);
    });
    $("#btn-pin-current").addEventListener("click", () => {
      if (!state.capsule) return;
      pinFeed(state.capsule.title, state.capsule.intent);
    });

    // Create / Refresh / Delete Living Feeds in drawer
    $("#create-feed-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const name = $("#feed-name-input").value.trim();
      const intent = $("#feed-intent-input").value.trim();
      if (!name || !intent) return;
      await pinFeed(name, intent);
      $("#feed-name-input").value = "";
      $("#feed-intent-input").value = "";
    });

    $("#feeds-list").addEventListener("click", async (e) => {
      const refBtn = e.target.closest("[data-refresh-feed]");
      if (refBtn) {
        const id = refBtn.dataset.refreshFeed;
        refBtn.disabled = true;
        refBtn.textContent = "Checking Delta…";
        try {
          const res = await fetch(`/api/v1/prism/feeds/${encodeURIComponent(id)}/refresh`, {
            method: "POST",
          });
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          const data = await res.json();
          await refreshLibrary();
          loadCapsuleIntoWorkspace(data.capsule);
          closeAllDrawers();
          showToast(data.feed.last_delta?.summary || "Feed refreshed");
        } catch (err) {
          showToast(`Feed refresh failed: ${err.message}`);
        } finally {
          refBtn.disabled = false;
          refBtn.textContent = "Refresh Delta";
        }
        return;
      }

      const delBtn = e.target.closest("[data-delete-feed]");
      if (delBtn) {
        const id = delBtn.dataset.deleteFeed;
        await fetch(`/api/v1/prism/feeds/${encodeURIComponent(id)}`, { method: "DELETE" });
        await refreshLibrary();
        showToast("Feed removed");
      }
    });
  }

  document.addEventListener("DOMContentLoaded", init);
})();
