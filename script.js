(() => {
  "use strict";

  const byId = (id) => document.getElementById(id);
  const form = byId("url-form");
  const input = byId("url-input");
  const paste = byId("paste-btn");
  const format = byId("format");
  const quality = byId("quality");
  const auto = byId("auto");
  const analyze = byId("analyze-btn");
  const preview = byId("preview");
  const progress = byId("progress");
  const zone = byId("progress-zone");
  const actions = byId("actions");
  const save = byId("save-link");
  const status = byId("status");
  let busy = false;
  let expiryTimer;

  function message(text = "", kind = "") {
    status.textContent = text;
    status.className = kind;
  }

  function setBusy(value, label = "Download") {
    busy = value;
    for (const control of form.elements) control.disabled = value;
    analyze.disabled = value;
    byId("download-label").textContent = label;
    form.setAttribute("aria-busy", String(value));
  }

  function updateOptions() {
    byId("quality-label").hidden = format.value === "mp3";
    analyze.hidden = auto.checked;
    byId("hint").textContent = auto.checked
      ? "Paste a public video link to start downloading automatically."
      : "Paste a public video link, choose a format and press Download.";
  }

  function clearResult() {
    clearTimeout(expiryTimer);
    zone.hidden = actions.hidden = true;
    save.removeAttribute("href");
    message();
  }

  function resetLink() {
    clearResult();
    preview.hidden = true;
    for (const option of quality.options) option.disabled = false;
  }

  function showProgress(percent, text) {
    zone.hidden = false;
    if (Number.isFinite(percent)) {
      progress.value = percent;
      byId("percent").textContent = percent + "%";
    } else {
      progress.removeAttribute("value");
      byId("percent").textContent = "";
    }
    message(text);
  }

  function fileSize(bytes) {
    return bytes >= 1048576 ? (bytes / 1048576).toFixed(1) + " MB" : Math.ceil(bytes / 1024) + " KB";
  }

  function showPreview(data) {
    const duration = data.duration;
    const details = [data.title, data.platform];
    if (duration) details.push(Math.floor(duration / 60) + ":" + String(duration % 60).padStart(2, "0"));
    const heights = data.heights || [];
    if (heights.length) details.push("Up to " + heights[0] + "p");
    preview.textContent = details.join(" · ");
    preview.hidden = false;
    const options = Array.from(quality.options);
    const available = options.filter((option) => heights.includes(Number(option.value)));
    if (available.length) {
      const preferred = Number(quality.value);
      for (const option of options) option.disabled = !available.includes(option);
      quality.value = (available.find((option) => Number(option.value) <= preferred) || available.at(-1)).value;
    }
    message();
  }

  async function post(endpoint, payload) {
    if (!/^https?:$/.test(location.protocol)) {
      throw new Error("Start the app with Start.cmd or python server.py, then open the local address.");
    }
    const response = await fetch("/api/" + endpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal: AbortSignal.timeout?.(120000)
    });
    const data = await response.json().catch(() => null);
    if (!data) throw new Error("The Python server is unavailable. Open the app through server.py.");
    if (!response.ok) throw new Error(data.error || "Could not start. Please retry.");
    return data;
  }

  function waitForFile(session) {
    return new Promise((resolve, reject) => {
      const stream = new EventSource("/api/events?session=" + encodeURIComponent(session));
      let retries = 0;
      function fail(reason) {
        stream.close();
        reject(new Error(reason));
      }
      stream.addEventListener("progress", (event) => {
        const data = JSON.parse(event.data);
        const speed = data.speed ? " · " + fileSize(data.speed) + "/s" : "";
        showProgress(data.percent, data.phase + "…" + speed);
      });
      stream.addEventListener("done", (event) => {
        stream.close();
        resolve(JSON.parse(event.data));
      });
      stream.addEventListener("failed", (event) => fail(JSON.parse(event.data).message));
      stream.onerror = () => {
        if (stream.readyState === EventSource.CLOSED || ++retries > 4) {
          fail("Download connection lost. Check the server and try again.");
        } else {
          message("Reconnecting…");
        }
      };
    });
  }

  function offerSave(session, data) {
    showProgress(100, "");
    const info = [data.filename, fileSize(data.size)];
    if (data.ext !== "mp3" && data.height) info.push(data.height + "p");
    message("Ready to save · " + info.join(" · "), "success");
    save.href = "/api/file?session=" + encodeURIComponent(session);
    save.download = data.filename;
    save.hidden = actions.hidden = false;
    expiryTimer = setTimeout(() => {
      save.hidden = true;
      message("Save link expired. Press Download to prepare another copy.");
    }, data.expiresIn * 1000);
    save.click();
  }

  async function run(previewOnly) {
    if (busy) return;
    clearResult();
    const url = input.value.trim();
    if (!/^(https?:\/\/)?[a-z0-9.-]+\.[a-z]{2,}\/[^\s\\]+$/i.test(url)) {
      message("Paste a single video link from a supported platform.", "error");
      input.focus();
      return;
    }

    setBusy(true, previewOnly ? "Checking…" : "Working…");
    try {
      if (previewOnly) {
        message("Checking video details…");
        showPreview(await post("analyze", { url }));
      } else {
        showProgress(null, "Preparing download…");
        const { session } = await post("download", { url, format: format.value, quality: quality.value });
        offerSave(session, await waitForFile(session));
      }
    } catch (error) {
      zone.hidden = true;
      if (error.name === "TimeoutError") message("The request timed out. Please try again.", "error");
      else if (error instanceof TypeError) message("Cannot reach the server. Is the app running?", "error");
      else message(error.message, "error");
    } finally {
      setBusy(false);
    }
  }

  function onPaste(text) {
    if (busy) return;
    resetLink();
    // A phone's Share action may include a caption alongside the URL.
    const links = text.match(/https?:\/\/[^\s<>"']+/gi);
    input.value = links?.length === 1 ? links[0] : text.trim();
    if (links?.length > 1) {
      message("Paste just one video link.", "error");
    } else if (auto.checked) {
      run(false);
    }
  }

  input.addEventListener("paste", (event) => {
    const text = event.clipboardData?.getData("text/plain");
    if (!text) return;
    event.preventDefault();
    onPaste(text);
  });
  input.addEventListener("input", (event) => {
    if (event.inputType === "insertFromPaste") onPaste(input.value);
    else resetLink();
  });
  paste.addEventListener("click", async () => {
    input.focus();
    paste.disabled = true;
    try {
      const text = await navigator.clipboard.readText();
      if (busy) return;
      if (text.trim()) onPaste(text);
      else message("Clipboard is empty. Copy a video link first.", "error");
    } catch {
      if (!busy) message("Clipboard unavailable. Paste directly into the link box.", "error");
    } finally {
      paste.disabled = busy;
    }
  });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    run(false);
  });
  analyze.addEventListener("click", () => run(true));
  byId("reset-btn").addEventListener("click", () => {
    resetLink();
    input.value = "";
    input.focus();
  });
  byId("help-btn").addEventListener("click", () => byId("help").showModal());
  auto.addEventListener("change", updateOptions);
  format.addEventListener("change", updateOptions);
  updateOptions();
})();
