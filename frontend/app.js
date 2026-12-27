/* LivePhoto Studio · no dependencies or build step. */
(() => {
  "use strict";

  // All editor times are integer milliseconds, matching the native clip model.
  const MIN = 500, MAX = 6000, DEFAULT = 3000;
  const PAD = 22;
  const MAX_COVER_BYTES = 30 * 1024 * 1024;

  const VIDEO_EXTS = /\.(mp4|mov|m4v|mkv|webm|avi|3gp|3g2|ts|mts|m2ts|flv|wmv|mpg|mpeg)$/i;
  const IMAGE_EXTS = /\.(jpe?g|png|webp|bmp|gif)$/i;

  const FORMAT_LABELS_SHORT = {
    huawei_jpg: "华为 / 荣耀动态照片 · JPG",
    android_jpg: "安卓实况图 · JPG",
    ios_zip: "iOS 实况包 · ZIP",
    ios_livp: "iOS 实况归档 · LIVP",
    both: "安卓 + iOS 双格式",
  };

  const QUALITY_LABELS = {
    high: "高质量",
    balanced: "均衡",
    compat: "兼容优先",
  };

  const QUALITY_PRESET_EDGE = { compat: 1920 };
  const $ = id => document.getElementById(id);
  const video = $("videoPlayer");
  const timeline = $("clipTimeline");
  const slider = $("coverSlider");
  const choice = name => document.querySelector(`input[name="${name}"]:checked`).value;
  const clamp = (value, low, high) => Math.min(Math.max(value, low), high);
  const seconds = ms => (ms / 1000).toFixed(3);
  const stamp = ms => (Math.round(ms / 100) / 10).toFixed(1) + "s";

  const queue = [];
  const radioNames = ["aspect_ratio", "quality", "output_format", "cover_filter", "cover_frame", "motion_effect"];
  const defaults = Object.fromEntries(radioNames.map(name => [name, choice(name)]));
  const videoEffects = [$("filterVideoToggle"), $("frameVideoToggle")];
  for (const toggle of videoEffects) defaults[toggle.name] = toggle.defaultChecked;
  let active = null;
  let processing = null;
  let replaceVideo = false;
  let previewUrl = null;
  let previewRequest = null;
  let source = null;
  let total = 0;
  let clip = null;
  let position = 0;
  let track = null;
  let drag = null;
  let busy = false;
  let animation = 0;
  let custom = null;
  let frameTimer = 0;
  let frameVersion = 0;
  let historyVersion = 0;

  function formatBytes(bytes) {
    const value = Number(bytes) || 0;
    if (value < 1024) return `${value} B`;
    if (value < 1024 * 1024) return `${(value / 1024).toFixed(value < 10240 ? 1 : 0)} KB`;
    if (value < 1024 * 1024 * 1024) return `${(value / (1024 * 1024)).toFixed(value < 10 * 1024 * 1024 ? 2 : 1)} MB`;
    return `${(value / (1024 * 1024 * 1024)).toFixed(2)} GB`;
  }

  function formatDate(iso) {
    if (!iso) return "";
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return "";
    const pad = (n) => String(n).padStart(2, "0");
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }

  function updateRangeFill(input) {
    if (!input) return;
    const min = Number(input.min) || 0;
    const max = Number(input.max) || 0;
    const value = Number(input.value) || 0;
    const pct = max > min ? clamp(((value - min) / (max - min)) * 100, 0, 100) : 0;
    input.style.setProperty("--pct", `${pct}%`);
  }

  function errorDetail(data, fallback) {
    if (data && typeof data.detail === "string" && data.detail) return data.detail;
    if (data && Array.isArray(data.detail)) {
      const text = data.detail
        .map((item) => (item && typeof item.msg === "string" ? item.msg : ""))
        .filter(Boolean)
        .join("；");
      if (text) return text;
    }
    if (data && typeof data.message === "string" && data.message) return data.message;
    return fallback;
  }

  async function requestJson(url, options) {
    let response;
    try {
      response = await fetch(url, options);
    } catch (_) {
      const error = new Error("无法连接本地服务，请确认 LivePhoto Studio 后台仍在运行");
      error.status = 0;
      throw error;
    }
    let data = null;
    try {
      data = await response.json();
    } catch (_) {
      data = null;
    }
    if (!response.ok) {
      const error = new Error(errorDetail(data, `请求失败（HTTP ${response.status}）`));
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function createEl(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  // "打开文件位置" is only offered when the page is opened from this computer
  // (desktop window or http://127.0.0.1 / http://localhost); the backend also
  // rejects non-loopback requests with HTTP 403.
  function isLocalAccess() {
    const host = String(window.location.hostname || "").toLowerCase();
    return host === "localhost" || host === "127.0.0.1" || host === "::1" || host === "[::1]" || host.endsWith(".localhost");
  }

  function icon(name) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    const use = document.createElementNS(svg.namespaceURI, "use");
    svg.setAttribute("class", "icon");
    svg.setAttribute("aria-hidden", "true");
    use.setAttribute("href", "#i-" + name);
    svg.append(use);
    return svg;
  }

  function toast(message, type = "info") {
    const note = createEl("div", "toast " + type, message);
    $("toastRegion").replaceChildren(note);
    setTimeout(() => note.remove(), 3500);
  }

  async function loadInfo() {
    try {
      const { ffmpeg } = await requestJson("/api/info");
      $("brand").title = ["服务在线", ffmpeg.version, ffmpeg.path].filter(Boolean).join(" · ");
    } catch {
      $("brand").title = "服务未连接";
      toast("无法连接本地服务，请确认 LivePhoto Studio 已启动", "error");
    }
  }

  async function openGithub(url) {
    try {
      await requestJson("/api/open-url", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url }),
      });
    } catch (error) {
      toast(error.message, "error");
    }
  }

  $("aboutBtn").onclick = () => {
    $("aboutTitle").focus({ preventScroll: true });
    $("aboutCard").scrollIntoView({ block: "start" });
  };

  $("copyWechatBtn").onclick = async () => {
    try {
      await navigator.clipboard.writeText($("wechat").textContent);
    } catch {
      // Some WebView2 hosts restrict the async clipboard API.
      const selection = window.getSelection();
      selection.selectAllChildren($("wechat"));
      if (!document.execCommand("copy")) return toast("请手动复制已选中的微信号", "error");
      selection.removeAllRanges();
    }
    toast("微信号已复制", "success");
  };

  let repoUrl;
  async function loadAbout() {
    try {
      const about = await requestJson("/api/about");
      repoUrl = about.repo_url;
      $("appName").textContent = about.app;
      $("appVersion").textContent = "v" + about.version;
      $("author").textContent = "作者：" + about.author;
      $("wechat").textContent = about.wechat;
      $("repoName").textContent = new URL(repoUrl).pathname.slice(1);
      $("repoBtn").onclick = () => openGithub(repoUrl);
      $("appVersion").hidden = $("contact").hidden = $("repoBtn").hidden = false;
    } catch {
      $("author").textContent = "暂时无法读取软件信息";
    }
  }

  function renderUpdate(result, silent) {
    const available = result.status === "update_available";
    const failed = result.status === "error";
    if (silent && failed) return;

    const panel = $("updatePanel");
    const github = result.repo_url || repoUrl;
    panel.hidden = false;
    panel.classList.toggle("available", available);
    $("updateDot").hidden = !available;
    $("aboutBtn").title = available ? result.message : "关于与软件更新";
    $("updateStatus").textContent = result.message;
    $("githubFallback").hidden = !failed || !github;
    $("githubFallback").onclick = () => openGithub(github);
    $("downloadUpdateBtn").hidden = !available;
    $("downloadLabel").textContent = silent ? "下载更新" : "下载新版本";
    $("downloadUpdateBtn").onclick = () => openGithub(result.download_url);
    $("assetInfo").hidden = !available;
    $("assetInfo").textContent = result.asset_name
      ? [result.asset_name, result.asset_size && formatBytes(result.asset_size)].filter(Boolean).join(" · ")
      : "前往 GitHub 发布页选择下载文件";
    $("releaseNotes").hidden = !available || !result.release_notes;
    $("releaseNotes").textContent = result.release_notes || "";
    if (!silent) panel.scrollIntoView({ block: "nearest" });
  }

  // A click during the startup check joins the same request and shows its result.
  let pendingUpdate;
  async function checkUpdate(silent = false) {
    const button = $("checkUpdateBtn");
    if (!silent) {
      button.disabled = true;
      $("updateSpinner").hidden = false;
      $("checkLabel").textContent = "检查中…";
    }
    pendingUpdate ??= requestJson("/api/update/check").catch(error => ({
      status: "error", message: error.message,
    }));
    const result = await pendingUpdate;
    pendingUpdate = null;
    if (silent && button.disabled) return;
    button.disabled = false;
    $("updateSpinner").hidden = true;
    $("checkLabel").textContent = "检查更新";
    renderUpdate(result, silent);
  }
  $("checkUpdateBtn").onclick = () => checkUpdate();

  function clearResult() {
    $("convertError").hidden = $("resultCard").hidden = true;
  }

  function syncExportButton() {
    $("convertBtn").disabled = busy || total < MIN || !$("coverError").hidden;
  }

  function setBusy(task = "") {
    busy = Boolean(task);
    $("editor").inert = busy;
    $("cleanupBtn").disabled = $("addVideoBtn").disabled = $("batchAddBtn").disabled = busy;
    renderQueue();
    $("changeVideoBtn").disabled = busy;
    $("chooseVideoBtn").disabled = busy;
    $("uploadProgress").hidden = task !== "upload";
    $("convertSpinner").hidden = task !== "convert";
    $("convertBtn").setAttribute("aria-busy", String(task === "convert"));
    $("convertBtnText").textContent = task === "convert" ? "正在生成实况图…" : "生成实况图";
    syncExportButton();
    if (busy) {
      video.pause();
      drag = null;
      timeline.classList.remove("moving");
    }
  }

  function uploadOne(file, index, count) {
    return new Promise((resolve, reject) => {
      if (!file.type.startsWith("video/") && !VIDEO_EXTS.test(file.name)) {
        reject(new Error("请选择视频文件（支持 MP4 / MOV / WebM / MKV 等常见格式）"));
        return;
      }
      const prefix = count > 1 ? `(${index + 1}/${count}) ` : "";
      $("uploadProgressLabel").textContent = prefix + "正在上传 " + file.name;
      const form = new FormData();
      form.append("file", file);
      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/upload");
      xhr.responseType = "json";
      xhr.upload.onprogress = event => {
        if (!event.lengthComputable) return;
        const pct = Math.round((index + event.loaded / event.total) * 100 / count);
        $("uploadBar").value = pct;
        $("uploadPercent").textContent = pct + "%";
        if (event.loaded === event.total) $("uploadProgressLabel").textContent = prefix + "正在读取视频信息…";
      };
      xhr.onloadend = () => {
        const data = xhr.response;
        if (xhr.status >= 200 && xhr.status < 300 && data?.video_id && data.duration > 0) resolve(data);
        else reject(new Error(errorDetail(data, "上传失败，请检查视频文件和本地服务")));
      };
      xhr.send(form);
    });
  }

  async function upload(files, replace = false) {
    if (!files.length || busy) return;
    $("uploadError").hidden = true;
    $("uploadBar").value = 0;
    $("uploadPercent").textContent = "0%";
    setBusy("upload");
    window.scrollTo(0, 0);
    const errors = [];
    const added = [];
    try {
      for (const [i, file] of files.entries()) {
        try {
          const data = await uploadOne(file, i, files.length);
          const end = Math.min(DEFAULT, Math.round(data.duration * 1000));
          added.push({
            data, clip: { start: 0, end, cover: Math.floor(end / 2) },
            settings: { ...defaults, mute: !data.has_audio, audio_fade: false, frame_caption: "" },
            custom: null, result: null, error: "",
          });
        } catch (error) {
          errors.push(file.name + " · " + error.message);
        }
      }
      if (added.length) {
        if (replace && active) queue.splice(queue.indexOf(active), 1, ...added);
        else queue.push(...added);
        $("batchProgress").hidden = true;
        openProject(added[0]);
      }
      if (errors.length) {
        $("uploadError").textContent = errors.join("；");
        $("uploadError").hidden = false;
      }
    } finally {
      setBusy();
    }
  }

  function chooseVideos(replace) {
    if (busy) return;
    replaceVideo = replace;
    $("videoInput").click();
  }
  $("videoInput").onchange = event => {
    const files = Array.from(event.target.files);
    event.target.value = "";
    upload(files, replaceVideo);
  };
  $("dropzone").onclick = $("addVideoBtn").onclick = $("batchAddBtn").onclick = () => chooseVideos(false);
  $("changeVideoBtn").onclick = () => chooseVideos(true);
  window.addEventListener("dragover", event => {
    event.preventDefault();
    event.dataTransfer.dropEffect = busy ? "none" : "copy";
    if (!busy && event.dataTransfer.types.includes("Files")) {
      $("dropzone").classList.add("dragging");
      $("dropOverlay").hidden = !source;
    }
  });
  function hideDropTarget() {
    $("dropzone").classList.remove("dragging");
    $("dropOverlay").hidden = true;
  }
  window.addEventListener("dragleave", event => {
    if (!event.relatedTarget) hideDropTarget();
  });
  window.addEventListener("drop", event => {
    event.preventDefault();
    hideDropTarget();
    upload(Array.from(event.dataTransfer.files));
  });

  function openProject(entry) {
    active = entry;
    const data = entry?.data;
    custom = entry?.custom;
    previewRequest?.abort();
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = null;
    clearTimeout(frameTimer);
    frameVersion++;
    source = data;
    total = data ? Math.max(1, Math.round(data.duration * 1000)) : 0;
    clip = null;
    $("welcome").hidden = !!data;
    $("workspace").hidden = $("changeVideoBtn").hidden = !data;
    clearResult();
    $("uploadError").hidden = true;
    $("coverPreviewImg").removeAttribute("src");
    $("coverPreviewImg").hidden = true;
    $("coverError").hidden = true;
    $("videoError").hidden = true;
    $("videoLoading").hidden = false;
    $("playBtn").disabled = $("useCurrentFrameBtn").disabled = true;
    video.removeAttribute("src");
    video.load();
    window.scrollTo(0, 0);
    if (!data) return;

    $("changeVideoBtn").title = [data.filename, formatBytes(data.size), data.width + " × " + data.height,
      data.fps && data.fps + " fps", data.has_audio ? "含音轨" : "无音轨"].filter(Boolean).join(" · ");
    $("loopToggle").checked = true;
    $("loopToggle").disabled = false;
    $("muteToggle").disabled = !data.has_audio;
    $("muteToggle").checked = video.muted = entry.settings.mute;
    $("fadeToggle").disabled = entry.settings.mute;
    $("fadeToggle").checked = entry.settings.audio_fade;
    $("muteDesc").textContent = data.has_audio ? "静音导出" : "原视频无音轨";
    $("frameCaption").value = entry.settings.frame_caption;
    for (const toggle of videoEffects) toggle.checked = entry.settings[toggle.name];
    for (const radio of $("editor").querySelectorAll('input[type="radio"]')) {
      radio.checked = entry.settings[radio.name] === radio.value;
    }
    $("shortVideoWarning").hidden = total >= MIN;
    $("resetClipBtn").disabled = total < MIN;
    video.src = data.video_url || "/api/video/" + encodeURIComponent(data.video_id);
    updateCoverControls();
    updateDimensions();
    applyClip({ ...entry.clip });
    if (custom) loadCover();
    if (entry.result) renderResult(entry.result);
    renderQueue();
  }

  // Match the centered crop and even pixel dimensions used by the encoder.
  function computeTargetDimensions(srcWidth, srcHeight, aspect, quality) {
    const srcW = Math.max(2, Math.round(Number(srcWidth) || 0));
    const srcH = Math.max(2, Math.round(Number(srcHeight) || 0));
    const maxEdge = QUALITY_PRESET_EDGE[quality] || null;

    if (aspect === "original") {
      let w = Math.max(2, srcW - (srcW % 2));
      let h = Math.max(2, srcH - (srcH % 2));
      if (maxEdge && Math.max(w, h) > maxEdge) {
        const scale = maxEdge / Math.max(w, h);
        w = Math.max(2, Math.round((w * scale) / 2) * 2);
        h = Math.max(2, Math.round((h * scale) / 2) * 2);
        if (w > maxEdge) w -= 2;
        if (h > maxEdge) h -= 2;
      }
      return [w, h];
    }

    const parts = aspect.split(":").map(Number);
    if (parts.length !== 2 || !parts[0] || !parts[1]) return [srcW, srcH];
    const [rw, rh] = parts;
    const factor = rw % 2 || rh % 2 ? 2 : 1;
    const unitW = rw * factor;
    const unitH = rh * factor;
    let k = Math.min(Math.floor(srcW / unitW), Math.floor(srcH / unitH));
    if (maxEdge) k = Math.min(k, Math.floor(maxEdge / Math.max(unitW, unitH)));
    k = Math.max(1, k);
    return [unitW * k, unitH * k];
  }

  function updateCoverControls() {
    $("filterVideoRow").hidden = choice("cover_filter") === "none";
    $("frameCaption").hidden = $("frameVideoRow").hidden = choice("cover_frame") === "none";
  }

  function updateDimensions() {
    const [w, h] = computeTargetDimensions(source.width, source.height, choice("aspect_ratio"), choice("quality"));
    const preview = $("coverPreviewImg");
    const framed = choice("cover_frame") !== "none" && $("frameVideoToggle").checked;
    const [width, height] = framed && preview.naturalWidth ? [preview.naturalWidth, preview.naturalHeight] : [w, h];
    $("dimensionPreview").textContent = `${width} × ${height} 像素 · H.264`;
    $("workspace").style.setProperty("--ratio", w / h);
  }
  $("coverPreviewImg").onload = () => { if (source) updateDimensions(); };

  function updateMotionDuration() {
    const factor = ["boomerang", "loop2"].includes(choice("motion_effect")) ? 2 : 1;
    $("motionDuration").textContent = "导出时长 " + stamp((clip.end - clip.start) * factor) + " · 播放器预览原片段";
  }

  function saveChanges() {
    clearResult();
    active.clip = { ...clip };
    active.custom = custom;
    active.result = null;
    active.error = "";
    for (const name of radioNames) active.settings[name] = choice(name);
    for (const toggle of videoEffects) active.settings[toggle.name] = toggle.checked;
    active.settings.mute = $("muteToggle").checked;
    active.settings.audio_fade = $("fadeToggle").checked;
    active.settings.frame_caption = $("frameCaption").value;
    $("batchProgress").hidden = true;
    renderQueue();
  }

  $("editor").addEventListener("change", event => {
    if (event.target.type !== "radio" && !videoEffects.includes(event.target) &&
        !["muteToggle", "fadeToggle"].includes(event.target.id)) return;
    const name = event.target.name;
    if (["aspect_ratio", "quality", "cover_frame", "apply_frame_to_video"].includes(name)) updateDimensions();
    updateCoverControls();
    $("fadeToggle").disabled = video.muted = $("muteToggle").checked;
    if (video.muted) $("fadeToggle").checked = false;
    saveChanges();
    updateMotionDuration();
    if (["aspect_ratio", "quality", "cover_filter", "cover_frame"].includes(name) ||
        (name === "apply_frame_to_video" && choice("quality") === "compat")) loadCover(75);
  });
  $("frameCaption").oninput = () => {
    saveChanges();
    loadCover(220);
  };

  // Seek on the full source. Only constrain playback when loop is enabled.
  function seek(ms) {
    video.pause();
    const target = clamp(ms, 0, total - 1);
    if (!video.error && video.readyState >= 1) video.currentTime = target / 1000;
    showPosition(target);
  }

  function showPosition(ms) {
    position = clamp(ms, 0, total);
    $("currentTimeLabel").textContent = stamp(position);
    if (!track || !clip) return;
    const { left, right, rail, span } = track;
    const { start, end } = clip;
    let x;
    if (position < start) x = PAD + (left - PAD) * position / start;
    else if (position > end) x = right + (PAD + rail - right) * (position - end) / (total - end);
    else x = left + span * (position - start) / (end - start);
    $("playhead").style.left = x + "px";
  }

  function keepInLoop() {
    const ms = Math.round(video.currentTime * 1000);
    if ($("loopToggle").checked && (ms < clip.start || ms >= clip.end - 1)) {
      video.currentTime = clip.start / 1000;
    }
  }

  async function play() {
    if (!clip || busy || video.error) return;
    keepInLoop();
    try {
      await video.play();
    } catch (error) {
      if (error.name !== "AbortError") toast("预览播放失败，请检查视频格式", "error");
    }
  }

  function refreshPlayback() {
    if (!clip || video.paused) return;
    keepInLoop();
    showPosition(Math.round(video.currentTime * 1000));
    animation = requestAnimationFrame(refreshPlayback);
  }

  function syncPlayer() {
    const playing = !video.paused;
    $("playBtn").classList.toggle("playing", playing);
    $("playBtn").setAttribute("aria-label", playing ? "暂停" : "播放");
    cancelAnimationFrame(animation);
    if (playing) refreshPlayback();
  }

  $("playBtn").onclick = video.onclick = () => video.paused ? play() : video.pause();
  $("loopToggle").onchange = event => {
    if (!video.paused) keepInLoop();
    else if (event.target.checked) seek(clip.start);
  };
  video.onplay = video.onpause = syncPlayer;
  video.onended = () => { if ($("loopToggle").checked) play(); };
  video.onloadedmetadata = () => { if (clip) video.currentTime = position / 1000; };
  video.onloadeddata = () => {
    $("videoLoading").hidden = true;
    $("playBtn").disabled = $("useCurrentFrameBtn").disabled = false;
  };
  video.ontimeupdate = () => {
    if (!clip || video.error) return;
    if (!video.paused) keepInLoop();
    showPosition(Math.round(video.currentTime * 1000));
  };
  video.onerror = () => {
    if (!source || !video.error) return;
    $("videoLoading").hidden = true;
    $("videoError").hidden = false;
    $("playBtn").disabled = $("useCurrentFrameBtn").disabled = $("loopToggle").disabled = true;
  };

  // Keep a usable selection on long videos. Map the remaining travel to the
  // remaining source time so both extremes still line up with the end ticks.
  const ticks = Array.from({ length: 45 }, () => $("timelineTicks").appendChild(createEl("i")));
  const handles = { left: $("timelineStartHandle"), right: $("timelineEndHandle"), body: $("timelineBody") };

  function drawTrack() {
    if (!clip) return;
    const rail = Math.max(1, timeline.clientWidth - 2 * PAD);
    const duration = clip.end - clip.start;
    const span = clamp(rail * duration / total, Math.min(rail, PAD * 1.6), rail);
    const travel = rail - span;
    const left = PAD + travel * clip.start / Math.max(1, total - duration);
    const right = left + span;
    track = { rail, span, travel, left, right, duration };
    timeline.style.setProperty("--left", left + "px");
    timeline.style.setProperty("--span", span + "px");
    ticks.forEach((tick, i) => {
      const x = PAD + rail * i / 44;
      tick.style.left = x + "px";
      tick.classList.toggle("active", x >= left && x <= right);
    });
    showPosition(position);
  }
  new ResizeObserver(drawTrack).observe(timeline);

  function bounds(part, range) {
    if (total < MIN) return part === "right" ? [total, total] : [0, 0];
    if (part === "left") return [Math.max(0, range.end - MAX), range.end - MIN];
    if (part === "right") return [range.start + MIN, Math.min(total, range.start + MAX)];
    return [0, total - (range.end - range.start)];
  }

  function applyClip(next, atEnd = false) {
    const previous = clip;
    clip = next;
    clip.cover = clamp(clip.cover, clip.start, clip.end);
    if (previous && (previous.start !== clip.start || previous.end !== clip.end || previous.cover !== clip.cover)) {
      saveChanges();
    }
    updateMotionDuration();
    $("startValue").textContent = stamp(clip.start);
    $("endValue").textContent = stamp(clip.end);
    $("clipDurationPill").textContent = stamp(clip.end - clip.start).slice(0, -1) + " 秒";
    $("timelineEndLabel").textContent = stamp(total);
    for (const [part, handle] of Object.entries(handles)) {
      const [min, max] = bounds(part, clip);
      const value = part === "right" ? clip.end : clip.start;
      handle.setAttribute("aria-valuemin", seconds(min));
      handle.setAttribute("aria-valuemax", seconds(max));
      handle.setAttribute("aria-valuenow", seconds(value));
      handle.setAttribute("aria-valuetext", seconds(value) + " 秒");
      handle.setAttribute("aria-disabled", String(min === max));
    }
    drawTrack();
    seek(atEnd ? clip.end : clip.start);
    syncCover();
    if (!custom && (previous?.cover !== clip.cover || !$("coverError").hidden)) loadCover(previous ? 130 : 0);
  }

  function resetClip() {
    const end = Math.min(DEFAULT, total);
    applyClip({ start: 0, end, cover: Math.floor(end / 2) });
  }
  $("resetClipBtn").onclick = resetClip;

  function adjust(part, original, target) {
    const value = clamp(target, ...bounds(part, original));
    const next = { ...original };
    if (part === "left") next.start = value;
    else if (part === "right") next.end = value;
    else {
      next.start = value;
      next.end = value + (original.end - original.start);
    }
    applyClip(next, part === "right");
  }

  function region(x) {
    if (x >= track.left && x <= track.right) return "body";
    if (x < track.left && x >= track.left - PAD * 1.3) return "left";
    if (x > track.right && x <= track.right + PAD * 1.3) return "right";
    return "outside";
  }

  timeline.onpointerdown = event => {
    if (event.button !== 0 || !event.isPrimary || busy || total < MIN) return;
    const origin = timeline.getBoundingClientRect().left;
    const part = region(event.clientX - origin);
    drag = { id: event.pointerId, origin, x: event.clientX, part, track, clip, moved: false };
    timeline.setPointerCapture(event.pointerId);
    handles[part]?.focus({ preventScroll: true });
  };

  function moveDrag(event, released = false) {
    if (!drag || event.pointerId !== drag.id) return;
    const { part, clip: initial, track: startTrack } = drag;
    const dx = event.clientX - drag.x;
    if (!drag.moved && Math.abs(dx) < 3 && !(released && part === "outside")) return;
    drag.moved = true;
    timeline.classList.toggle("moving", part === "body");
    const { duration, rail, travel } = startTrack;
    if (part === "outside") {
      const center = Math.round((event.clientX - drag.origin - PAD) / rail * total);
      adjust("body", initial, center - Math.floor(duration / 2));
    } else if (part === "body") {
      adjust(part, initial, initial.start + Math.round(dx * (total - duration) / Math.max(1, travel)));
    } else {
      // Slow down edge trimming independently of the full-source slide speed.
      const edge = part === "right" ? initial.end : initial.start;
      adjust(part, initial, edge + Math.round(dx * Math.min(total, 15000) / rail));
    }
  }

  timeline.onpointermove = event => moveDrag(event);
  timeline.onpointerup = event => moveDrag(event, true);
  timeline.onlostpointercapture = event => {
    if (drag?.id !== event.pointerId) return;
    drag = null;
    timeline.classList.remove("moving");
  };
  for (const [part, handle] of Object.entries(handles)) {
    handle.onkeydown = event => {
      if (total < MIN) return;
      const step = part === "body" || event.shiftKey ? 500 : 100;
      const value = part === "right" ? clip.end : clip.start;
      const [min, max] = bounds(part, clip);
      const targets = {
        ArrowLeft: value - step, ArrowDown: value - step, Home: min,
        ArrowRight: value + step, ArrowUp: value + step, End: max,
      };
      if (!Object.hasOwn(targets, event.key)) return;
      event.preventDefault();
      adjust(part, clip, targets[event.key]);
    };
  }

  // A custom image overrides the preview, but still needs a video timestamp.
  function syncCover() {
    $("useCurrentFrameBtn").hidden = !!custom;
    $("clearCustomCoverBtn").hidden = !custom;
    $("coverLabel").textContent = custom ? "实况照片时间点" : "封面微调";
    slider.min = seconds(clip.start);
    slider.max = seconds(clip.end);
    slider.value = seconds(clip.cover);
    $("coverTimeValue").textContent = seconds(clip.cover) + "s";
    updateRangeFill(slider);
  }

  function projectForm(entry, preview = false) {
    const form = new FormData();
    form.set("video_id", entry.data.video_id);
    for (const key of ["start", "end", "cover"]) form.set(key + "_time", seconds(entry.clip[key]));
    for (const [name, value] of Object.entries(entry.settings)) {
      if (name === "frame_caption" && entry.settings.cover_frame === "none") continue;
      if (preview && ["output_format", "motion_effect", "mute", "audio_fade", "apply_filter_to_video"].includes(name)) continue;
      form.set(name, String(value));
    }
    if (entry.custom) form.set("custom_cover", entry.custom);
    return form;
  }

  function loadCover(delay = 0) {
    clearTimeout(frameTimer);
    previewRequest?.abort();
    const version = ++frameVersion;
    $("coverLoading").hidden = false;
    $("coverError").hidden = true;
    syncExportButton();
    frameTimer = setTimeout(async () => {
      previewRequest = new AbortController();
      try {
        const response = await fetch("/api/cover-preview", {
          method: "POST", body: projectForm(active, true), signal: previewRequest.signal,
        });
        if (!response.ok) throw new Error("预览失败");
        const blob = await response.blob();
        if (version !== frameVersion) return;
        if (previewUrl) URL.revokeObjectURL(previewUrl);
        previewUrl = URL.createObjectURL(blob);
        $("coverPreviewImg").src = previewUrl;
        $("coverPreviewImg").title = custom?.name || seconds(clip.cover) + "s";
        $("coverPreviewImg").hidden = false;
      } catch {
        if (version !== frameVersion) return;
        $("coverPreviewImg").hidden = true;
        $("coverError").hidden = false;
        syncExportButton();
        toast(custom ? "封面读取失败，请更换图片" : "封面读取失败，请调整时间或重新选择视频", "error");
      } finally {
        if (version === frameVersion) $("coverLoading").hidden = true;
      }
    }, delay);
  }

  function setCover(ms) {
    clip.cover = clamp(ms, clip.start, clip.end);
    saveChanges();
    syncCover();
    seek(clip.cover);
    if (!custom) loadCover(100);
  }
  slider.oninput = () => setCover(Math.round(slider.valueAsNumber * 1000));
  $("useCurrentFrameBtn").onclick = () => setCover(Math.round(video.currentTime * 1000));
  $("pickCustomCoverBtn").onclick = () => $("customCoverInput").click();

  $("customCoverInput").onchange = event => {
    const file = event.target.files[0];
    event.target.value = "";
    if (!file || !source || busy) return;
    if (!file.type.startsWith("image/") && !IMAGE_EXTS.test(file.name)) {
      return toast("请选择图片文件（JPG / PNG / WebP / BMP / GIF）", "error");
    }
    if (file.size > MAX_COVER_BYTES) return toast("请选择 30 MB 以内的图片", "error");
    custom = file;
    saveChanges();
    syncCover();
    loadCover();
  };
  $("clearCustomCoverBtn").onclick = () => {
    custom = null;
    saveChanges();
    syncCover();
    loadCover();
  };

  // Queue entries own their settings. Only completed, unedited entries have a result.
  function renderQueue() {
    $("batchCard").hidden = queue.length < 2;
    $("addVideoBtn").hidden = queue.length !== 1;
    if (queue.length < 2) return;
    const pending = queue.filter(entry => !entry.result).length;
    $("batchConvertBtn").textContent = pending ? `一键批量生成 (${pending})` : "全部已完成";
    $("batchConvertBtn").disabled = busy || !pending;
    $("batchDownloadBtn").disabled = busy || pending === queue.length;
    $("queueList").replaceChildren(...queue.map(entry => {
      const row = createEl("div", "row queue-row" + (entry === active ? " current" : ""));
      const pick = createEl("button", "queue-pick");
      pick.disabled = busy;
      pick.setAttribute("aria-pressed", String(entry === active));
      pick.title = entry.data.filename;
      const info = createEl("span", "item-info");
      const { start, end } = entry.clip;
      info.append(createEl("span", "item-name", entry.data.filename),
        createEl("span", "hint", `${stamp(entry.data.duration * 1000)} · ${stamp(start)} – ${stamp(end)}`));
      if (entry.error) info.append(createEl("span", "hint error", entry.error));
      const status = entry === processing ? "转换中" : entry.error ? "失败" : entry.result ? "已完成" : "待转换";
      pick.append(info, createEl("span", "badge" + (entry.error ? " error" : entry.result ? " done" : ""), status));
      pick.onclick = () => {
        if (entry !== active) openProject(entry);
        $("editor").scrollIntoView({ block: "start", behavior: "smooth" });
      };
      const remove = createEl("button", "round");
      remove.disabled = busy;
      remove.title = "移出队列";
      remove.setAttribute("aria-label", remove.title + " " + entry.data.filename);
      remove.append(icon("trash"));
      remove.onclick = () => {
        const index = queue.indexOf(entry);
        queue.splice(index, 1);
        $("batchProgress").hidden = true;
        if (entry === active) openProject(queue[index] || queue[index - 1]);
        else renderQueue();
      };
      row.append(pick, remove);
      return row;
    }));
  }

  async function convertEntry(entry) {
    processing = entry;
    entry.error = "";
    entry.result = null;
    renderQueue();
    try {
      entry.result = await requestJson("/api/convert", { method: "POST", body: projectForm(entry) });
      if (entry === active) renderResult(entry.result);
    } catch (error) {
      entry.error = error.message;
    } finally {
      processing = null;
      renderQueue();
    }
  }

  $("convertBtn").onclick = async () => {
    if (busy || !source || total < MIN) return;
    setBusy("convert");
    clearResult();
    $("batchProgress").hidden = true;
    try {
      await convertEntry(active);
      if (active.error) {
        $("convertError").textContent = active.error;
        $("convertError").hidden = false;
        $("convertError").scrollIntoView({ block: "nearest" });
      } else {
        loadHistory();
        $("resultCard").scrollIntoView({ block: "nearest", behavior: "smooth" });
      }
    } finally {
      setBusy();
    }
  };

  $("batchConvertBtn").onclick = async () => {
    if (busy) return;
    const pending = queue.filter(entry => !entry.result);
    if (!pending.length) return;
    setBusy("batch");
    $("convertError").hidden = true;
    $("batchProgress").hidden = false;
    $("batchBar").max = pending.length;
    $("batchBar").value = 0;
    try {
      for (const [index, entry] of pending.entries()) {
        $("batchStatus").textContent = `正在转换 ${index + 1} / ${pending.length}`;
        const task = convertEntry(entry);
        $("queueList").children[queue.indexOf(entry)].scrollIntoView({ block: "nearest" });
        await task;
        $("batchBar").value = index + 1;
      }
      const failed = queue.filter(entry => entry.error).length;
      $("batchStatus").textContent = `已完成 ${queue.length - failed} / ${queue.length}` +
        (failed ? ` · ${failed} 项失败，可调整后重试或下载已完成的文件` : "");
      loadHistory();
    } finally {
      setBusy();
    }
  };

  $("batchDownloadBtn").onclick = async () => {
    const ids = queue.filter(entry => entry.result).map(entry => entry.result.id);
    if (busy || !ids.length) return;
    setBusy("download");
    try {
      const response = await fetch("/api/download-batch", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ item_ids: ids }),
      });
      if (!response.ok) throw new Error(errorDetail(await response.json(), "打包失败"));
      const link = createEl("a");
      link.href = URL.createObjectURL(await response.blob());
      link.download = "LivePhotoStudio-Batch.zip";
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 60000);
    } catch (error) {
      toast(error.message, "error");
    } finally {
      setBusy();
    }
  };

  function primary(item) {
    return item.files.find(file => file.is_primary) || item.files[0] || item;
  }

  function itemInfo(item) {
    const file = primary(item);
    const row = createEl("article", "item");
    row.dataset.itemId = item.id;
    if (item.preview_url) {
      const img = createEl("img");
      img.src = item.preview_url;
      img.loading = "lazy";
      img.alt = "成品封面";
      row.append(img);
    }
    const info = createEl("div", "item-info");
    const name = createEl("p", "item-name", file.filename || item.title);
    const badge = createEl("span", "badge", FORMAT_LABELS_SHORT[item.output_format] || item.format_label);
    const size = createEl("span", "hint", formatBytes(file.size || item.total_size));
    const details = [
      formatDate(item.created_at), item.width + " × " + item.height, stamp(item.duration * 1000),
      item.aspect_ratio === "original" ? "原比例" : item.aspect_ratio, QUALITY_LABELS[item.quality],
      item.muted ? "静音" : item.has_audio ? "保留声音" : "无音轨",
    ];
    info.append(name, badge, size, createEl("p", "hint", details.filter(Boolean).join(" · ")));
    row.append(info);
    return row;
  }

  function download(file, compact = false) {
    const link = createEl("a", compact ? "round download" : "download");
    link.href = file.download_url;
    link.download = file.filename || "";
    link.title = "下载 " + link.download;
    link.setAttribute("aria-label", link.title);
    link.append(icon("download"));
    if (!compact) link.append("下载成品");
    return link;
  }

  function revealButton(item, compact = false) {
    const button = createEl("button", compact ? "round reveal" : "reveal");
    button.title = "打开文件位置";
    button.setAttribute("aria-label", button.title);
    button.append(icon("folder"));
    if (!compact) button.append(button.title);
    button.onclick = async () => {
      button.disabled = true;
      try {
        await requestJson(`/api/reveal/${encodeURIComponent(item.id)}`, { method: "POST" });
      } catch (error) {
        toast(error.status === 403 ? "仅在本机访问时才能打开文件位置" : error.message, "error");
      } finally {
        button.disabled = false;
      }
    };
    return button;
  }

  function renderResult(item) {
    $("resultInfo").replaceChildren(itemInfo(item));
    $("resultCard").dataset.itemId = item.id;
    const actions = $("resultActions");
    const main = primary(item);
    actions.replaceChildren(download(main));
    if (isLocalAccess()) actions.append(revealButton(item));
    // Dual-format exports also offer each member separately.
    for (const file of item.files) {
      if (file === main) continue;
      const link = createEl("a", "outlined", file.kind === "ios_zip" ? "下载 iOS 包" : "下载安卓图");
      link.href = file.download_url;
      link.download = file.filename;
      link.title = file.filename + " · " + formatBytes(file.size);
      actions.append(link);
    }
    $("resultCard").hidden = false;
  }
  $("closeResultBtn").onclick = () => { $("resultCard").hidden = true; };

  function historyItem(item) {
    const row = itemInfo(item);
    const actions = createEl("div", "item-actions");
    actions.append(download(primary(item), true));
    if (isLocalAccess()) actions.append(revealButton(item, true));
    const remove = createEl("button", "round remove");
    remove.title = "删除这条记录";
    remove.setAttribute("aria-label", remove.title);
    remove.append(icon("trash"));
    remove.onclick = async () => {
      if (busy || !confirm("确定删除这条转换记录和对应文件吗？此操作不可恢复。")) return;
      remove.disabled = true;
      try {
        await requestJson(`/api/history/${encodeURIComponent(item.id)}`, { method: "DELETE" });
        if ($("resultCard").dataset.itemId === item.id) $("resultCard").hidden = true;
        const entry = queue.find(candidate => candidate.result?.id === item.id);
        if (entry) {
          entry.result = null;
          $("batchProgress").hidden = true;
          renderQueue();
        }
        await loadHistory();
      } catch (error) {
        remove.disabled = false;
        toast(error.message, "error");
      }
    };
    actions.append(remove);
    row.append(actions);
    return row;
  }

  async function loadHistory() {
    const version = ++historyVersion;
    try {
      const { items } = await requestJson("/api/history");
      if (version !== historyVersion) return;
      $("historyList").replaceChildren(...items.map(historyItem));
      $("historyEmpty").hidden = items.length > 0;
    } catch (error) {
      toast(error.message, "error");
    }
  }

  $("cleanupBtn").onclick = async () => {
    if (busy || !confirm("将清理所有已上传的原始视频与临时文件，保留转换记录和成品。确定继续吗？")) return;
    setBusy("cleanup");
    try {
      const result = await requestJson("/api/cleanup", { method: "POST" });
      queue.length = 0;
      openProject(null);
      toast("清理完成，释放 " + formatBytes(result.freed_bytes), "success");
      loadHistory();
      loadInfo();
    } catch (error) {
      toast(error.message, "error");
    } finally {
      setBusy();
    }
  };

  loadInfo();
  loadHistory();
  loadAbout();
  checkUpdate(true);
})();
