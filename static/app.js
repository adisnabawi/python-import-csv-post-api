"use strict";

(function () {
  const csrf = document.querySelector('meta[name="csrf-token"]').content;

  // ------------------------------------------------------------ helpers

  function el(tag, attrs, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else node.setAttribute(k, v);
    }
    for (const c of children) if (c != null) node.append(c);
    return node;
  }

  async function api(path, options = {}) {
    const headers = Object.assign({ "X-CSRF-Token": csrf }, options.headers || {});
    const resp = await fetch(path, Object.assign({}, options, {
      headers, credentials: "same-origin",
    }));
    if (resp.status === 401) {
      window.location.href = "/login";
      throw new Error("Please log in again.");
    }
    let data = {};
    try { data = await resp.json(); } catch (_) { /* not JSON */ }
    if (!resp.ok) throw new Error(data.error || `Request failed (${resp.status}).`);
    return data;
  }

  const STATUS_LABELS = {
    queued: "Queued", counting: "Counting rows", running: "Running",
    cancelling: "Stopping", done: "Done", cancelled: "Stopped", error: "Error",
  };
  const ACTIVE = new Set(["queued", "counting", "running", "cancelling"]);

  function statusBadge(node, status, failed) {
    node.textContent = STATUS_LABELS[status] || status;
    let tone = "neutral";
    if (ACTIVE.has(status)) tone = "active";
    else if (status === "error" || (status === "done" && failed > 0)) tone = "bad";
    else if (status === "done") tone = "good";
    node.className = `badge badge-${tone}`;
  }

  function fmtTime(ts) {
    return new Date(ts * 1000).toLocaleString();
  }

  function fmtNum(n) {
    return Number(n).toLocaleString();
  }

  // ------------------------------------------------------------ import form

  const form = document.getElementById("import-form");
  if (form) {
    const presets = JSON.parse(form.dataset.presets);
    const presetSel = document.getElementById("preset");
    const mapping = document.getElementById("mapping");
    const mappingField = document.getElementById("mapping-field");
    const hint = document.getElementById("preset-hint");
    const autoHint = hint.textContent;
    const filesInput = document.getElementById("files");
    const fileList = document.getElementById("file-list");
    const dropzone = document.getElementById("dropzone");
    const delimiterSel = document.getElementById("delimiter");
    const errorBox = document.getElementById("form-error");
    const startBtn = document.getElementById("start");

    const mappingText = (m) => Object.entries(m).map(([k, v]) => `${k}=${v}`).join("\n");

    function updatePreset() {
      const value = presetSel.value;
      if (value === "auto") {
        mappingField.hidden = true;
        hint.textContent = autoHint;
      } else if (value === "custom") {
        mappingField.hidden = false;
        mapping.readOnly = false;
        if (!mapping.value.trim()) mapping.value = mappingText(Object.values(presets)[0]);
        hint.textContent = "Write your own mapping. Every file must have these columns.";
        mapping.focus();
      } else {
        mappingField.hidden = false;
        mapping.readOnly = true;
        mapping.value = mappingText(presets[value]);
        hint.textContent = `Every file must have the ${value} preset's columns.`;
      }
    }
    presetSel.addEventListener("change", updatePreset);
    updatePreset();

    function detectPreset(header) {
      const cols = new Set(header);
      let best = null;
      for (const [name, m] of Object.entries(presets)) {
        const need = Object.values(m);
        if (need.every((c) => cols.has(c)) &&
            (!best || need.length > Object.keys(presets[best]).length)) best = name;
      }
      return best;
    }

    // Minimal CSV header parse (handles quotes) for the preview only
    function parseHeader(line, delim) {
      const out = [];
      let cur = "", quoted = false;
      for (let i = 0; i < line.length; i++) {
        const ch = line[i];
        if (quoted) {
          if (ch === '"' && line[i + 1] === '"') { cur += '"'; i++; }
          else if (ch === '"') quoted = false;
          else cur += ch;
        } else if (ch === '"') quoted = true;
        else if (ch === delim) { out.push(cur); cur = ""; }
        else cur += ch;
      }
      out.push(cur);
      return out.map((s) => s.trim());
    }

    async function describeFile(file) {
      const text = await file.slice(0, 64 * 1024).text();
      const first = text.replace(/^﻿/, "").split(/\r?\n/)[0] || "";
      return parseHeader(first, delimiterSel.value);
    }

    async function renderFiles() {
      fileList.replaceChildren();
      for (const file of filesInput.files) {
        const item = el("li", {}, el("strong", { text: file.name }),
          el("span", { class: "muted small", text: ` ${(file.size / 1024).toFixed(1)} KB` }));
        fileList.append(item);
        if (!file.name.toLowerCase().endsWith(".csv")) {
          item.append(el("div", { class: "small bad", text: "Not a .csv file" }));
          continue;
        }
        try {
          const header = await describeFile(file);
          const preset = detectPreset(header);
          item.append(el("div", { class: "small muted", text: `Columns: ${header.join(", ")}` }));
          item.append(el("div", {
            class: "small " + (preset ? "good" : "warn"),
            text: preset ? `Matches preset: ${preset}` : "No preset matches; use a custom mapping",
          }));
        } catch (_) {
          item.append(el("div", { class: "small warn", text: "Could not read the header" }));
        }
      }
    }
    filesInput.addEventListener("change", renderFiles);
    delimiterSel.addEventListener("change", renderFiles);

    ["dragenter", "dragover"].forEach((t) => dropzone.addEventListener(t, (e) => {
      e.preventDefault();
      dropzone.classList.add("over");
    }));
    ["dragleave", "drop"].forEach((t) => dropzone.addEventListener(t, () => {
      dropzone.classList.remove("over");
    }));
    dropzone.addEventListener("drop", (e) => {
      e.preventDefault();
      if (e.dataTransfer && e.dataTransfer.files.length) {
        filesInput.files = e.dataTransfer.files;
        renderFiles();
      }
    });

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      errorBox.hidden = true;
      startBtn.disabled = true;
      startBtn.textContent = "Starting…";
      try {
        const data = await api("/api/jobs", { method: "POST", body: new FormData(form) });
        window.location.href = data.url;
      } catch (err) {
        errorBox.textContent = err.message;
        errorBox.hidden = false;
        startBtn.disabled = false;
        startBtn.textContent = "Start import";
      }
    });

    // Recent imports
    const jobsList = document.getElementById("jobs");
    const jobsEmpty = document.getElementById("jobs-empty");

    async function refreshJobs() {
      let anyActive = false;
      try {
        const { jobs } = await api("/api/jobs");
        jobsEmpty.hidden = jobs.length > 0;
        jobsList.replaceChildren(...jobs.map((j) => {
          if (ACTIVE.has(j.status)) anyActive = true;
          const badge = el("span");
          statusBadge(badge, j.status, j.failed);
          const bar = el("progress", { max: String(Math.max(j.total, 1)) });
          bar.value = j.status === "done" ? Math.max(j.total, 1) : j.processed;
          const link = el("a", { href: `/jobs/${encodeURIComponent(j.id)}`, class: "job-link" },
            el("span", { class: "job-files", text: j.files.join(", ") }), badge);
          return el("li", {}, link, bar,
            el("div", { class: "small muted", text:
              `${j.dry_run ? "Dry run · " : ""}${fmtNum(j.processed)} of ${fmtNum(j.total)} rows` +
              (j.failed ? ` · ${fmtNum(j.failed)} failed` : "") +
              ` · ${fmtTime(j.created)}` }));
        }));
      } catch (_) { /* try again on the next tick */ }
      setTimeout(refreshJobs, anyActive ? 1500 : 5000);
    }
    refreshJobs();
  }

  // ------------------------------------------------------------ progress page

  const jobBox = document.getElementById("job");
  if (jobBox) {
    const id = jobBox.dataset.jobId;
    const $ = (x) => document.getElementById(x);
    const logList = $("log");
    const errorsOnly = $("errors-only");
    const cancelBtn = $("cancel");
    let since = 0;
    const MAX_LOG = 2000;

    errorsOnly.addEventListener("change", () => {
      logList.classList.toggle("errors-only", errorsOnly.checked);
    });

    cancelBtn.addEventListener("click", async () => {
      cancelBtn.disabled = true;
      cancelBtn.textContent = "Stopping…";
      try {
        await api(`/api/jobs/${encodeURIComponent(id)}/cancel`, { method: "POST" });
      } catch (err) {
        cancelBtn.disabled = false;
        cancelBtn.textContent = "Stop import";
        $("progress-text").textContent = err.message;
      }
    });

    function render(j) {
      statusBadge($("status"), j.status, j.failed);
      $("sent").textContent = fmtNum(j.sent);
      $("failed").textContent = fmtNum(j.failed);
      $("failed").classList.toggle("bad", j.failed > 0);
      $("total").textContent = j.status === "queued" || j.status === "counting" ? "–" : fmtNum(j.total);
      $("skipped").textContent = fmtNum(j.skipped_files);
      $("skipped").classList.toggle("bad", j.skipped_files > 0);
      $("current").textContent = j.current ? `Working on ${j.current}` : "";

      const bar = $("bar");
      const active = ACTIVE.has(j.status);
      if (j.status === "queued" || j.status === "counting") {
        bar.removeAttribute("value");  // indeterminate
        $("progress-text").textContent = STATUS_LABELS[j.status] + "…";
      } else {
        bar.max = Math.max(j.total, 1);
        bar.value = active ? j.processed : (j.status === "done" ? bar.max : j.processed);
        const pct = j.total ? Math.round((j.processed / j.total) * 100) : (active ? 0 : 100);
        $("progress-text").textContent =
          `${fmtNum(j.processed)} of ${fmtNum(j.total)} rows (${active ? pct : (j.status === "done" ? 100 : pct)}%)`;
      }

      const FILE_STATES = { waiting: "Waiting", reading: "In progress", done: "Done", skipped: "Skipped" };
      $("file-stats").replaceChildren(...j.file_stats.map((f) => {
        const state = el("td", { class: f.state === "skipped" ? "bad" : "",
          text: (FILE_STATES[f.state] || f.state) + (f.error ? `: ${f.error}` : "") });
        if (f.state === "waiting" && !active) state.textContent = "Not reached";
        return el("tr", {},
          el("td", { text: f.name }),
          el("td", { text: f.mapping || "–" }),
          el("td", { class: "num", text: fmtNum(f.sent) }),
          el("td", { class: "num" + (f.failed ? " bad" : ""), text: fmtNum(f.failed) }),
          state);
      }));

      if (!active) {
        cancelBtn.hidden = true;
      } else if (j.status === "cancelling") {
        cancelBtn.disabled = true;
        cancelBtn.textContent = "Stopping…";
      }

      if (j.log.length) {
        const atBottom = logList.scrollTop + logList.clientHeight >= logList.scrollHeight - 8;
        const frag = document.createDocumentFragment();
        for (const entry of j.log) {
          frag.append(el("li", { class: `log-${entry.level}`, text: entry.text }));
        }
        logList.append(frag);
        // Trim old non-error lines first so errors stay visible
        let extra = logList.childElementCount - MAX_LOG;
        for (const li of Array.from(logList.children)) {
          if (extra <= 0) break;
          if (!li.classList.contains("log-error")) { li.remove(); extra--; }
        }
        if (atBottom) logList.scrollTop = logList.scrollHeight;
        since = j.seq;
      }
      return active;
    }

    async function poll() {
      let active = true;
      try {
        active = render(await api(`/api/jobs/${encodeURIComponent(id)}?since=${since}`));
      } catch (err) {
        $("progress-text").textContent = err.message;
      }
      if (active) setTimeout(poll, 1000);
    }
    poll();
  }
})();
