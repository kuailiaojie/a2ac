"use strict";

(() => {
  const MAX_BYTES = 10 * 1024 * 1024;
  const MAX_ACCOUNTS = 1000;
  const MAX_HISTORY = 12;
  const PAGE_SIZE = 100;
  const SESSION_KEY = "a2ac.ui.session-token";
  const ACTIVE = new Set(["queued", "running", "stopping"]);
  const JOB_STATUSES = new Set([...ACTIVE, "completed", "cancelled", "failed"]);
  const RESULT_STATUSES = new Set(["success", "failed", "skipped", "cancelled"]);
  const EVENT_STATUSES = new Set([...RESULT_STATUSES, "processing", "retrying"]);
  const BROWSERS = { auto: "自动选择", chrome: "Google Chrome", msedge: "Microsoft Edge", chromium: "Chromium" };
  const LABELS = {
    queued: "排队中", running: "运行中", stopping: "停止中", completed: "已结束",
    cancelled: "已取消", failed: "失败", success: "成功", skipped: "已跳过",
    processing: "处理中", retrying: "等待重试"
  };
  const ERRORS = {
    empty_input: "请先选择账号文件，或在粘贴区输入内容。",
    input_too_large: "输入超过 10 MiB，请拆分文件后重试。",
    input_unreadable: "无法读取文件。请选择 UTF-8 编码的文本文件。",
    too_many_accounts: "每批最多 1,000 个账号，请拆分后再导入。",
    account_limit_exceeded: "每批最多 1,000 个账号，请拆分后再导入。",
    invalid_record: "每行必须包含邮箱、密码、2FA 密钥三段，使用四个连字符分隔。无 2FA 时也要保留末尾分隔符。",
    invalid_email: "邮箱格式不符合要求，请检查对应源行。",
    invalid_password: "密码不能为空或包含控制字符，请检查对应源行。",
    invalid_totp_secret: "2FA 密钥格式不符合要求，请检查对应源行。",
    duplicate_account: "输入中存在重复账号，请检查对应源行。",
    invalid_options: "运行设置不符合要求，请检查输出目录、超时、条数及重试次数。",
    invalid_proxy: "代理设置不符合要求。请使用带端口的固定 HTTP 地址，且将认证信息单独填写。",
    active_job: "已有任务正在运行，请等待结束或先停止当前任务。",
    job_active: "已有任务正在运行，请等待结束或先停止当前任务。",
    job_running: "已有任务正在运行，请等待结束或先停止当前任务。",
    job_conflict: "已有任务正在运行，请等待结束或先停止当前任务。",
    job_not_found: "找不到该任务。服务可能已经重启，请重新连接。",
    report_unavailable: "脱敏报告尚未准备好，请等待任务结束。",
    playwright_not_installed: "本机尚未安装 Playwright，请根据终端提示完成环境准备。",
    browser_unavailable: "未找到可用浏览器，请检查本机环境或改选已安装的浏览器。",
    browser_closed: "浏览器已关闭，本行未完成。",
    browser_navigation_error: "浏览器导航发生网络错误。",
    login_timeout: "等待授权超时，本行未完成。",
    challenge_required: "遇到验证挑战，已停止本行处理，不会自动重试。",
    extra_verification_required: "需要额外验证，已停止本行处理，不会自动重试。",
    login_rejected: "登录被拒绝，不会猜测凭据或自动重试。",
    rate_limited: "服务触发限流，不会自动重试。",
    stopped_after_rate_limit: "前序条目触发限流，本行未继续处理。",
    totp_secret_required: "此账号需要 2FA 密钥，但输入未提供。",
    unexpected_login_origin: "授权页面来源与预期不符，已安全停止。",
    authorization_denied: "授权被拒绝，本行未完成。",
    oauth_session_used: "授权会话已使用，不会重复交换授权码。",
    oauth_session_expired: "授权会话已过期。",
    invalid_callback: "授权回调不符合要求，已安全停止。",
    invalid_callback_origin: "授权回调来源不符合要求，已安全停止。",
    oauth_state_mismatch: "授权会话校验未通过，已安全停止。",
    token_account_mismatch: "授权响应的账号与预期不符，已安全停止。",
    token_nonce_mismatch: "授权响应的随机值校验未通过，已安全停止。",
    invalid_token_response: "授权服务响应不符合导出要求。",
    invalid_token_expiry: "授权响应的过期时间格式不符合要求。",
    token_network_error: "授权交换发生网络错误，不会重复使用授权码。",
    token_http_429: "授权服务触发限流，不会自动重试。",
    insecure_token_endpoint: "授权端点未满足安全要求，已安全停止。",
    invalid_token_endpoint: "授权端点不符合要求，已安全停止。",
    unsafe_output_path: "输出路径不安全，请改用独立的本地目录。",
    output_unwritable: "本地输出目录不可写，请检查目录权限。",
    output_exists: "输出文件已存在，未覆盖。",
    invalid_existing_export: "已有导出文件不完整或格式不符合要求。",
    output_write_failed: "本地文件写入失败，请检查目录权限及可用空间。",
    cancelled: "已取消，未继续处理。",
    unexpected_error: "处理发生异常，请查看本机终端中的脱敏提示。",
    invalid_response: "本机服务返回了无法识别的数据，请确认前后端版本一致。",
    request_timeout: "等待本机服务响应超时，任务不一定已经停止。",
    disconnected: "暂时无法连接本机服务，请确认终端中的工具仍在运行。",
    unauthorized: "本页会话凭据已失效，请从可信本机终端重新打开完整地址。"
  };
  const $ = (id) => document.getElementById(id);
  const ui = Object.fromEntries([
    "theme", "connection-state", "connection-label", "app-version", "connection-notice", "connection-title",
    "connection-detail", "reconnect", "storage-note", "export-form", "task-fields", "drop-zone", "source-file",
    "source-text", "source-name", "source-size", "file-progress", "paste-details", "clear-input", "validate-input",
    "validation-label", "input-feedback", "validated-preview", "validated-lines", "validated-more", "output", "browser",
    "timeout", "limit", "retries", "headless", "overwrite", "proxy-details", "proxy-enabled", "proxy-fields",
    "proxy-server", "proxy-username", "proxy-password", "form-feedback", "start-job", "start-label", "start-help",
    "activity-title", "activity-empty", "job-content", "job-status", "job-caption", "view-active", "job-progress",
    "progress-ratio", "job-detail", "counts-summary", "job-error", "stop-job", "stop-help", "download-report",
    "report-label", "report-feedback", "job-options-list", "result-filter", "results-count", "results-list", "results-empty",
    "results-empty-title", "results-empty-detail", "load-more", "event-list", "events-empty", "history-list", "history-empty",
    "run-diagnostics", "diagnostics-content", "diagnostics-values", "diagnostic-notes", "diagnostics-empty",
    "diagnostics-feedback", "announcer", "error-announcer"
  ].map((id) => [id, $(id)]));

  const state = {
    connection: "connecting", hasState: false, version: null, jobs: [], activeId: null, selectedId: null,
    source: null, fileText: "", fileName: "", bytes: 0, validation: null,
    fileReading: false, validating: false, submitting: false, stopPending: false, reportBusy: null,
    diagnosticsBusy: false, uncertainSubmission: null, filter: "all", visible: PAGE_SIZE,
    resultsKey: "", eventsKey: "", optionsKey: "", paused: false
  };
  let token = "";
  let sessionGeneration = 0;
  let mutationGeneration = 0;
  let inputGeneration = 0;
  let fileGeneration = 0;
  let pollTimer = null;
  let pollPromise = null;
  const historyNodes = new Map();

  class ApiError extends Error {
    constructor(code, line = null, status = 0, safeHint = "") {
      const hint = typeof safeHint === "string" ? safeHint.slice(0, 500) : "";
      super(ERRORS[code] || hint || "操作未完成，请查看本机终端中的脱敏提示。");
      this.code = code;
      this.line = positiveInteger(line);
      this.status = status;
    }
  }

  function positiveInteger(value) {
    return Number.isSafeInteger(value) && value > 0 && value <= MAX_BYTES ? value : null;
  }

  function integer(value, min, max, fallback = 0) {
    return Number.isSafeInteger(value) && value >= min && value <= max ? value : fallback;
  }

  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = String(text);
    return element;
  }

  function announce(message, critical = false) {
    const target = critical ? ui["error-announcer"] : ui.announcer;
    // Avoid repeating the same connection failure on every poll.
    if (target.textContent !== message) target.textContent = message;
  }

  function feedback(target, message = "", tone = "error", speak = false) {
    target.textContent = message;
    target.dataset.tone = tone;
    target.hidden = !message;
    if (message && speak) announce(message, tone === "error");
  }

  function errorText(error) {
    const base = error instanceof ApiError ? error.message : ERRORS.unexpected_error;
    return error instanceof ApiError && error.line ? `源文件第 ${error.line} 行：${base}` : base;
  }

  function cleanCode(value) {
    return typeof value === "string" && /^[a-z][a-z0-9_]{0,79}$/.test(value) ? value : "";
  }

  function resultError(code) {
    return ERRORS[code] || "本行未完成，请查看本机终端中的脱敏提示。";
  }

  function setConnection(connection) {
    const changed = state.connection !== connection;
    state.connection = connection;
    ui["connection-state"].dataset.state = connection;
    ui["connection-label"].textContent = {
      connecting: "正在连接本机服务", connected: "本机服务已连接", disconnected: "本机服务未连接",
      unauthenticated: "需要重新打开可信地址", untrusted: "请从本机地址打开"
    }[connection];
    const problem = ["disconnected", "unauthenticated", "untrusted"].includes(connection);
    ui["connection-notice"].hidden = !problem;
    ui.reconnect.hidden = connection !== "disconnected" || !token;
    if (problem) {
      const messages = {
        disconnected: ["连接暂时中断，任务状态尚未确认", "请确认本机终端中的工具仍在运行。本页会自动重连；断开连接或关闭页面不会停止后台任务，请勿重复提交。"],
        unauthenticated: ["缺少或已失效的本页会话凭据", "请回到可信本机终端，重新打开工具打印的完整地址（含 #token=…）。无需手动填写令牌，也不要分享该地址。"],
        untrusted: ["此界面只允许连接本机服务", "请从可信本机终端打开工具打印的 127.0.0.1 完整地址。此页面不会向当前地址发送账号输入。"]
      }[connection];
      ui["connection-title"].textContent = messages[0];
      ui["connection-detail"].textContent = messages[1];
      if (changed) announce(messages.join("。"), true);
    } else if (changed && connection === "connected" && state.hasState) {
      announce("已恢复与本机服务的连接，任务状态已同步。");
    }
    renderControls();
  }

  function removeStoredToken() {
    try { window.sessionStorage.removeItem(SESSION_KEY); } catch (_) { /* Storage may be unavailable. */ }
  }

  function expireSession(requestToken) {
    if (requestToken !== token) return;
    token = "";
    sessionGeneration += 1;
    removeStoredToken();
    window.clearTimeout(pollTimer);
    setConnection("unauthenticated");
  }

  function establishSession() {
    window.clearTimeout(pollTimer);
    sessionGeneration += 1;
    const fragment = new URLSearchParams(window.location.hash.slice(1));
    const incoming = fragment.has("token");
    let candidate = incoming ? fragment.get("token") || "" : "";
    let fragmentRemoved = true;
    if (window.location.hash) {
      try {
        window.history.replaceState(null, "", window.location.pathname + window.location.search);
      } catch (_) {
        fragmentRemoved = false;
      }
    }
    const loopback = ["127.0.0.1", "localhost", "[::1]", "::1"].includes(window.location.hostname);
    const localProtocol = ["http:", "https:"].includes(window.location.protocol);
    if (!loopback || !localProtocol) {
      token = "";
      setConnection("untrusted");
      return;
    }
    try {
      if (!incoming) candidate = window.sessionStorage.getItem(SESSION_KEY) || "";
      if (incoming && candidate && fragmentRemoved) window.sessionStorage.setItem(SESSION_KEY, candidate);
      else if (incoming) window.sessionStorage.removeItem(SESSION_KEY);
      ui["storage-note"].hidden = true;
    } catch (_) {
      ui["storage-note"].hidden = false;
    }
    token = fragmentRemoved && candidate.length <= 4096 && !/[\r\n]/.test(candidate) ? candidate : "";
    candidate = "";
    if (!token) {
      removeStoredToken();
      setConnection("unauthenticated");
      return;
    }
    state.hasState = false;
    setConnection("connecting");
    pollState();
  }

  async function api(path, { method = "GET", body, blob = false, timeout = 20000 } = {}) {
    if (!token) throw new ApiError("unauthorized", null, 401);
    const requestToken = token;
    const controller = new AbortController();
    const timeoutId = window.setTimeout(() => controller.abort(), timeout);
    const headers = { Authorization: `Bearer ${requestToken}`, Accept: "application/json" };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    try {
      const response = await window.fetch(`/api/${path}`, {
        method, headers, body: body === undefined ? undefined : JSON.stringify(body),
        cache: "no-store", credentials: "omit", redirect: "error", signal: controller.signal
      });
      if (!response.ok) {
        let data = {};
        try { data = await response.json(); } catch (_) { /* Never render an HTML error page. */ }
        if (response.status === 401 || response.status === 403) {
          expireSession(requestToken);
          throw new ApiError("unauthorized", null, response.status);
        }
        throw new ApiError(cleanCode(data?.error) || "api_error", data?.line, response.status, data?.message);
      }
      if (blob) return await response.blob();
      try { return await response.json(); } catch (_) { throw new ApiError("invalid_response"); }
    } catch (error) {
      if (error instanceof ApiError) throw error;
      throw new ApiError(controller.signal.aborted ? "request_timeout" : "disconnected");
    } finally {
      window.clearTimeout(timeoutId);
    }
  }

  function normalizeSnapshot(raw) {
    if (!raw || typeof raw.id !== "string" || !raw.id || raw.id.length > 200 || !JOB_STATUSES.has(raw.status)) {
      throw new ApiError("invalid_response");
    }
    const options = raw.options || {};
    const results = (Array.isArray(raw.results) ? raw.results : []).slice(0, MAX_ACCOUNTS)
      .filter((item) => item && RESULT_STATUSES.has(item.status) && positiveInteger(item.line))
      .map((item) => ({
        index: integer(item.index, 0, MAX_ACCOUNTS), line: item.line, status: item.status,
        error: cleanCode(item.error), attempts: integer(item.attempts, 1, 4, null)
      })).sort((a, b) => a.line - b.line || a.index - b.index);
    const events = (Array.isArray(raw.events) ? raw.events : []).slice(-200)
      .filter((item) => item && EVENT_STATUSES.has(item.status) && positiveInteger(item.line))
      .map((item) => ({
        line: item.line, status: item.status, error: cleanCode(item.error),
        attempt: integer(item.attempt, 1, 4, null), delay: typeof item.delay === "number" && item.delay >= 0 && item.delay <= 600 ? item.delay : null,
        seq: integer(item.seq, 0, Number.MAX_SAFE_INTEGER, 0)
      }));
    return {
      id: raw.id, status: raw.status, total: integer(raw.total, 0, MAX_ACCOUNTS),
      counts: Object.fromEntries([...RESULT_STATUSES].map((key) => [key, integer(raw.counts?.[key], 0, MAX_ACCOUNTS)])),
      results, events,
      options: {
        browser: Object.hasOwn(BROWSERS, options.browser) ? options.browser : null,
        output: typeof options.output === "string" ? options.output.slice(0, 2048) : "",
        timeout: integer(options.timeout, 10, 600, null), retries: integer(options.retries, 0, 3, null),
        limit: integer(options.limit, 1, MAX_ACCOUNTS, null),
        headless: typeof options.headless === "boolean" ? options.headless : null,
        overwrite: typeof options.overwrite === "boolean" ? options.overwrite : null,
        proxy_enabled: typeof options.proxy_enabled === "boolean" ? options.proxy_enabled : null
      },
      started_at: raw.started_at, finished_at: raw.finished_at,
      report_available: raw.report_available === true, error: cleanCode(raw.error)
    };
  }

  function applyState(data) {
    if (!data || !Array.isArray(data.jobs) || !(data.active_job === null || typeof data.active_job === "string")) {
      throw new ApiError("invalid_response");
    }
    const previousJobs = new Map(state.jobs.map((job) => [job.id, job]));
    const received = data.jobs.slice(0, MAX_HISTORY).map(normalizeSnapshot);
    const oldActive = state.activeId;
    // The server snapshot is authoritative: evicted jobs no longer have reports.
    state.jobs = received;
    state.activeId = data.active_job;
    if ((state.activeId && state.activeId !== oldActive) || !state.jobs.some((job) => job.id === state.selectedId)) {
      state.selectedId = state.activeId || state.jobs[0]?.id || null;
      resetResultView();
    }
    state.version = ["string", "number"].includes(typeof data.version) ? String(data.version).slice(0, 80) : null;
    ui["app-version"].textContent = state.version ? `a2ac ${state.version}` : "服务未提供版本";
    if (state.uncertainSubmission) {
      const newJob = received.find((job) => !state.uncertainSubmission.has(job.id));
      if (newJob) {
        clearRawInput();
        state.selectedId = newJob.id;
        feedback(ui["form-feedback"], "已从本机服务恢复新任务记录，原始输入及代理密码已清空。", "info", true);
      } else {
        feedback(ui["form-feedback"], "连接已恢复，未发现新的任务记录。请先确认任务现场，再决定是否重新开始。", "info", true);
      }
      state.uncertainSubmission = null;
    }
    for (const job of received) {
      const previous = previousJobs.get(job.id);
      if (previous && ACTIVE.has(previous.status) && !ACTIVE.has(job.status)) {
        announce(`任务${LABELS[job.status]}。成功 ${job.counts.success} 条，失败 ${job.counts.failed} 条，跳过 ${job.counts.skipped} 条，取消 ${job.counts.cancelled} 条。`);
      }
    }
    state.hasState = true;
    setConnection("connected");
    renderAll();
  }

  function acceptJob(raw) {
    const job = normalizeSnapshot(raw);
    state.jobs = [job, ...state.jobs.filter((item) => item.id !== job.id)].slice(0, MAX_HISTORY);
    state.activeId = ACTIVE.has(job.status) ? job.id : (state.activeId === job.id ? null : state.activeId);
    state.selectedId = job.id;
    resetResultView();
    renderAll();
    return job;
  }

  function schedulePoll() {
    window.clearTimeout(pollTimer);
    if (!token || state.paused) return;
    const delay = document.hidden || state.connection === "disconnected" ? 3000 : 1000;
    pollTimer = window.setTimeout(pollState, delay);
  }

  function pollState() {
    window.clearTimeout(pollTimer);
    if (!token || state.paused) return Promise.resolve();
    if (pollPromise) return pollPromise;
    if (state.submitting || state.stopPending) {
      schedulePoll();
      return Promise.resolve();
    }
    const generation = sessionGeneration;
    const mutation = mutationGeneration;
    pollPromise = (async () => {
      try {
        const data = await api("state");
        if (generation === sessionGeneration && mutation === mutationGeneration) applyState(data);
      } catch (error) {
        if (generation !== sessionGeneration || mutation !== mutationGeneration) return;
        if (token) {
          setConnection("disconnected");
          if (error.code === "invalid_response") ui["connection-detail"].textContent = ERRORS.invalid_response;
        }
      } finally {
        pollPromise = null;
        schedulePoll();
      }
    })();
    return pollPromise;
  }

  function currentJob() {
    return state.jobs.find((job) => job.id === state.selectedId) || null;
  }

  function renderControls() {
    const active = Boolean(state.activeId);
    const connected = Boolean(token) && state.connection === "connected" && state.hasState;
    const locked = !connected || active || state.fileReading || state.validating || state.submitting || Boolean(state.uncertainSubmission);
    ui["task-fields"].disabled = locked;
    ui["proxy-fields"].disabled = !ui["proxy-enabled"].checked;
    ui["proxy-server"].required = ui["proxy-enabled"].checked;
    ui["start-job"].disabled = locked;
    ui["validate-input"].textContent = state.validating ? "正在校验…" : "校验格式";
    ui["file-progress"].hidden = !state.fileReading;
    ui["start-label"].textContent = state.submitting ? "正在提交…" : active ? "任务运行中，设置已锁定" : "开始授权与导出";
    ui["start-help"].textContent = active
      ? "当前有任务正在运行，导入与设置已锁定。关闭页面不会停止任务。"
      : state.uncertainSubmission
        ? "提交结果尚未确认，正在同步任务记录。请勿重复提交。"
        : "同一时间只运行一个任务。成功提交后，原始输入会从本页清空。";
    ui["run-diagnostics"].disabled = !connected || state.diagnosticsBusy;
    ui["run-diagnostics"].textContent = state.diagnosticsBusy ? "正在检查…" : "检查本机环境";
    const job = currentJob();
    const selectedActive = job && job.id === state.activeId && ACTIVE.has(job.status);
    ui["stop-job"].hidden = !selectedActive;
    ui["stop-job"].disabled = !connected || state.stopPending || job?.status === "stopping";
    ui["stop-job"].textContent = state.stopPending ? "正在发送停止请求…" : job?.status === "stopping" ? "正在停止，请稍候…" : "停止任务";
    ui["stop-help"].hidden = !selectedActive;
    ui["download-report"].disabled = !connected || !job?.report_available || state.reportBusy !== null;
    ui["report-label"].textContent = state.reportBusy === job?.id ? "正在下载…" : "下载脱敏报告";
    ui["view-active"].hidden = !state.activeId || state.selectedId === state.activeId;
  }

  function renderSource() {
    if (state.fileReading) {
      ui["source-name"].textContent = "正在读取本地文件…";
    } else if (state.source === "file") {
      ui["source-name"].textContent = `文件 · ${state.fileName}`;
    } else if (state.source === "paste") {
      ui["source-name"].textContent = "粘贴文本 · 仅在本页内存";
    } else {
      ui["source-name"].textContent = "尚未选择来源";
    }
    ui["source-size"].textContent = state.bytes ? formatBytes(state.bytes) : "";
    ui["validated-preview"].hidden = !state.validation;
    if (!state.validation) {
      ui["validated-lines"].replaceChildren();
      ui["validation-label"].textContent = "可先校验，也可直接开始";
      return;
    }
    ui["validation-label"].textContent = `格式通过 · ${state.validation.total} 条`;
    const fragment = document.createDocumentFragment();
    for (const line of state.validation.lines.slice(0, 8)) {
      const item = node("li");
      item.append(lineNode(line), node("span", "", "格式通过"));
      fragment.append(item);
    }
    ui["validated-lines"].replaceChildren(fragment);
    const more = Math.max(0, state.validation.total - 8);
    ui["validated-more"].hidden = !more;
    ui["validated-more"].textContent = more ? `另有 ${more} 条；不会在页面展开原始内容。` : "";
  }

  function invalidateInput() {
    inputGeneration += 1;
    state.validation = null;
    ui["source-file"].removeAttribute("aria-invalid");
    ui["source-text"].removeAttribute("aria-invalid");
    feedback(ui["input-feedback"]);
    feedback(ui["form-feedback"]);
  }

  function clearRawInput({ clearProxyPassword = true } = {}) {
    fileGeneration += 1;
    invalidateInput();
    state.fileReading = false;
    state.source = null;
    state.fileText = "";
    state.fileName = "";
    state.bytes = 0;
    ui["source-file"].value = "";
    ui["source-text"].value = "";
    if (clearProxyPassword) {
      ui["proxy-password"].value = "";
      ui["proxy-password"].setCustomValidity("");
      ui["proxy-password"].removeAttribute("aria-invalid");
    }
    renderSource();
  }

  function sourceText() {
    return state.source === "file" ? state.fileText : ui["source-text"].value;
  }

  function checkInput() {
    const text = sourceText();
    if (!text.trim()) throw new ApiError("empty_input");
    if (text.length > MAX_BYTES || new Blob([text]).size > MAX_BYTES) throw new ApiError("input_too_large");
    // Count non-empty records without allocating a potentially huge split-lines array.
    let count = 0;
    let nonempty = false;
    for (let i = 0; i <= text.length; i += 1) {
      const code = text.charCodeAt(i);
      const end = i === text.length || code === 10 || code === 13 || code === 11 || code === 12 || code === 133 || code === 8232 || code === 8233;
      if (end) {
        if (nonempty) count += 1;
        nonempty = false;
        if (count > MAX_ACCOUNTS) throw new ApiError("too_many_accounts");
      } else if (!nonempty && text[i].trim()) {
        nonempty = true;
      }
    }
    return text;
  }

  function inputError(error, target = null) {
    const element = target || (state.source === "paste" ? ui["source-text"] : ui["source-file"]);
    if (element === ui["source-text"]) ui["paste-details"].open = true;
    element.setAttribute("aria-invalid", "true");
    feedback(ui["input-feedback"], errorText(error), "error", true);
    focusInputError();
  }

  function focusInputError() {
    if (ui["task-fields"].disabled || ui["input-feedback"].hidden || ui["input-feedback"].dataset.tone !== "error") return;
    const target = ui["source-text"].getAttribute("aria-invalid") === "true" ? ui["source-text"] : ui["source-file"];
    target.focus();
  }

  async function loadFile(file) {
    if (ui["task-fields"].disabled || !file) return;
    clearRawInput({ clearProxyPassword: false });
    const generation = ++fileGeneration;
    state.fileName = file.name;
    if (file.size > MAX_BYTES) {
      inputError(new ApiError("input_too_large"));
      return;
    }
    state.fileReading = true;
    renderSource();
    renderControls();
    try {
      const buffer = await file.arrayBuffer();
      if (generation !== fileGeneration) return;
      const text = new TextDecoder("utf-8", { fatal: true }).decode(buffer);
      if (new Blob([text]).size > MAX_BYTES) throw new ApiError("input_too_large");
      state.source = "file";
      state.fileText = text;
      state.bytes = file.size;
      announce("文件已读入本页内存，可先校验格式。文件名不会发送到服务端。");
    } catch (error) {
      if (generation === fileGeneration) inputError(error instanceof ApiError ? error : new ApiError("input_unreadable"));
    } finally {
      if (generation === fileGeneration) {
        state.fileReading = false;
        renderSource();
        renderControls();
        focusInputError();
      }
    }
  }

  async function validateInput() {
    if (ui["task-fields"].disabled) return;
    let text;
    try { text = checkInput(); } catch (error) { inputError(error); return; }
    const generation = inputGeneration;
    state.validating = true;
    feedback(ui["input-feedback"]);
    renderControls();
    try {
      const data = await api("validate", { method: "POST", body: { text }, timeout: 30000 });
      if (generation !== inputGeneration) return;
      if (data.valid !== true || !Number.isSafeInteger(data.total) || data.total < 1 || data.total > MAX_ACCOUNTS ||
          !Array.isArray(data.lines) || data.lines.length !== data.total || !data.lines.every(positiveInteger)) {
        throw new ApiError("invalid_response");
      }
      state.validation = { total: data.total, lines: data.lines };
      ui["source-file"].removeAttribute("aria-invalid");
      ui["source-text"].removeAttribute("aria-invalid");
      feedback(ui["input-feedback"], "格式校验通过。此结果不代表密码、2FA 密钥或现有令牌有效。", "success", true);
    } catch (error) {
      if (generation === inputGeneration) {
        state.validation = null;
        inputError(error);
        if (["disconnected", "request_timeout"].includes(error.code)) setConnection("disconnected");
      }
    } finally {
      text = "";
      state.validating = false;
      renderSource();
      renderControls();
      // Focus can only move back to a control once its fieldset is enabled.
      if (!ui["input-feedback"].hidden && ui["input-feedback"].dataset.tone === "error" && !ui["task-fields"].disabled) {
        (state.source === "paste" ? ui["source-text"] : ui["source-file"]).focus();
      }
    }
  }

  function fieldError(element, message) {
    element.setCustomValidity(message);
    element.setAttribute("aria-invalid", "true");
    for (let parent = element.parentElement; parent; parent = parent.parentElement) {
      if (parent instanceof HTMLDetailsElement) parent.open = true;
    }
    feedback(ui["form-feedback"], message, "error", true);
    element.focus();
    return null;
  }

  function numberOption(element, min, max, label, optional = false) {
    const value = element.value.trim();
    if (optional && value === "") return { value: null };
    if (!/^\d+$/.test(value) || !Number.isSafeInteger(Number(value)) || Number(value) < min || Number(value) > max) {
      fieldError(element, `${label}必须是 ${min}–${max} 之间的整数。`);
      return null;
    }
    return { value: Number(value) };
  }

  function readOptions() {
    const output = ui.output.value.trim();
    if (!output || output.length > 2048 || /[\u0000-\u001f\u007f]/.test(output)) return fieldError(ui.output, "请填写有效的本地输出目录，不要包含控制字符。");
    const timeout = numberOption(ui.timeout, 10, 600, "单账号超时");
    if (!timeout) return null;
    const limit = numberOption(ui.limit, 1, MAX_ACCOUNTS, "本次条数", true);
    if (!limit) return null;
    const retries = numberOption(ui.retries, 0, 3, "重试次数");
    if (!retries) return null;
    if (!Object.hasOwn(BROWSERS, ui.browser.value)) return fieldError(ui.browser, "请选择列表中的浏览器。");
    let proxy = null;
    if (ui["proxy-enabled"].checked) {
      const server = ui["proxy-server"].value.trim();
      const explicitPort = /^http:\/\/(?:\[[0-9a-fA-F:.]+\]|[^\s/?#:@]+):(\d{1,5})\/?$/.exec(server);
      let valid = Boolean(explicitPort) && Number(explicitPort[1]) >= 1 && Number(explicitPort[1]) <= 65535 && server.length <= 2048;
      try {
        const parsed = new URL(server);
        valid = valid && parsed.protocol === "http:" && Boolean(parsed.hostname) && !parsed.username && !parsed.password &&
          !parsed.search && !parsed.hash && ["", "/"].includes(parsed.pathname);
      } catch (_) { valid = false; }
      if (!valid) return fieldError(ui["proxy-server"], "请填写固定的 http://主机:端口 地址，不含路径、查询参数或认证信息。");
      const username = ui["proxy-username"].value;
      const password = ui["proxy-password"].value;
      if (username.length > 256 || /[:\u0000-\u001f\u007f]/.test(username)) return fieldError(ui["proxy-username"], "代理用户名不能包含冒号或控制字符，且不能超过 256 个字符。");
      if (password.length > 1024 || /[\u0000-\u001f\u007f]/.test(password)) return fieldError(ui["proxy-password"], "代理密码不能包含控制字符，且不能超过 1,024 个字符。");
      proxy = { server: server.replace(/\/$/, ""), username, password };
    }
    return {
      output, browser: ui.browser.value, timeout: timeout.value, limit: limit.value,
      headless: ui.headless.checked, overwrite: ui.overwrite.checked, retries: retries.value, proxy
    };
  }

  async function startJob(event) {
    event.preventDefault();
    if (ui["start-job"].disabled) return;
    let text;
    try { text = checkInput(); } catch (error) { inputError(error); return; }
    let options = readOptions();
    if (!options) return;
    feedback(ui["form-feedback"]);
    const knownJobs = new Set(state.jobs.map((job) => job.id));
    state.submitting = true;
    mutationGeneration += 1;
    renderControls();
    try {
      const raw = await api("jobs", { method: "POST", body: { text, options }, timeout: 30000 });
      // Once accepted, do not retain raw credentials even if the response is malformed.
      clearRawInput();
      mutationGeneration += 1;
      const job = acceptJob(raw);
      feedback(ui["form-feedback"], "任务已提交，原始输入与代理密码已清空。", "success");
      announce(`任务已提交，共 ${job.total} 条。原始输入与代理密码已清空。`);
      ui["activity-title"].focus();
    } catch (error) {
      if (["disconnected", "request_timeout", "invalid_response"].includes(error.code) || error.status >= 500) {
        // Never automatically replay a possibly accepted job creation request.
        state.uncertainSubmission = knownJobs;
        setConnection("disconnected");
        feedback(ui["form-feedback"], "提交结果尚未确认。正在同步任务记录，请勿重复开始；恢复连接不等于重新提交。", "error", true);
      } else if (error.line || ["empty_input", "input_too_large", "too_many_accounts", "invalid_record", "invalid_email", "invalid_password", "invalid_totp_secret", "duplicate_account"].includes(error.code)) {
        inputError(error);
      } else {
        feedback(ui["form-feedback"], errorText(error), "error", true);
      }
    } finally {
      text = "";
      options = null;
      state.submitting = false;
      mutationGeneration += 1;
      renderControls();
      focusInputError();
      pollState();
    }
  }

  async function stopJob() {
    const job = currentJob();
    if (!job || job.id !== state.activeId || ui["stop-job"].disabled) return;
    state.stopPending = true;
    mutationGeneration += 1;
    feedback(ui["report-feedback"]);
    renderControls();
    try {
      const raw = await api(`jobs/${encodeURIComponent(job.id)}/stop`, { method: "POST", body: {} });
      mutationGeneration += 1;
      acceptJob(raw);
      announce("停止请求已送达。已写出的文件会保留，请等待任务完成收尾。");
    } catch (error) {
      feedback(ui["report-feedback"], `${errorText(error)} 停止结果尚未确认，请先同步任务状态。`, "error", true);
      if (["disconnected", "request_timeout"].includes(error.code)) setConnection("disconnected");
    } finally {
      state.stopPending = false;
      mutationGeneration += 1;
      renderControls();
      pollState();
    }
  }

  async function downloadReport() {
    const job = currentJob();
    if (!job || ui["download-report"].disabled) return;
    state.reportBusy = job.id;
    feedback(ui["report-feedback"]);
    renderControls();
    try {
      const blob = await api(`jobs/${encodeURIComponent(job.id)}/report`, { blob: true, timeout: 30000 });
      const url = URL.createObjectURL(blob);
      const link = node("a");
      link.href = url;
      link.download = `a2ac-report-${job.id.replace(/[^a-zA-Z0-9_-]/g, "").slice(0, 64) || "local"}.json`;
      document.body.append(link);
      try { link.click(); } finally {
        link.remove();
        window.setTimeout(() => URL.revokeObjectURL(url), 60000);
      }
      if (state.selectedId === job.id) feedback(ui["report-feedback"], "已请求下载服务端生成的脱敏报告。导出凭据文件仍只在本地输出目录中。", "success", true);
    } catch (error) {
      if (state.selectedId === job.id) feedback(ui["report-feedback"], errorText(error), "error", true);
      if (["disconnected", "request_timeout"].includes(error.code)) setConnection("disconnected");
    } finally {
      state.reportBusy = null;
      renderControls();
    }
  }

  function timestamp(value) {
    if (value === null || value === undefined || value === "") return null;
    if (!["string", "number"].includes(typeof value)) return null;
    const date = new Date(typeof value === "number" && value < 1e12 ? value * 1000 : value);
    return Number.isNaN(date.getTime()) ? null : date;
  }

  function formatDate(value) {
    const date = timestamp(value);
    if (!date) return "时间未提供";
    return date.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false });
  }

  function formatDuration(job) {
    const start = timestamp(job.started_at);
    const end = timestamp(job.finished_at) || (ACTIVE.has(job.status) ? new Date() : null);
    if (!start || !end) return "";
    const seconds = Math.max(0, Math.floor((end - start) / 1000));
    if (seconds < 60) return `${seconds} 秒`;
    if (seconds < 3600) return `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`;
    return `${Math.floor(seconds / 3600)} 小时 ${Math.floor(seconds % 3600 / 60)} 分`;
  }

  function formatBytes(bytes) {
    return bytes < 1024 ? `${bytes} B` : bytes < 1024 * 1024 ? `${(bytes / 1024).toFixed(1)} KiB` : `${(bytes / 1024 / 1024).toFixed(1)} MiB`;
  }

  function lineNode(line) {
    const element = node("span", "line-number");
    const visual = node("span", "", `L${String(line).padStart(3, "0")}`);
    visual.setAttribute("aria-hidden", "true");
    element.append(visual, node("span", "sr-only", `源文件第 ${line} 行`));
    return element;
  }

  function badge(status) {
    const element = node("span", "status-badge", LABELS[status] || "未知状态");
    element.dataset.status = status;
    return element;
  }

  function keyValues(target, pairs) {
    const fragment = document.createDocumentFragment();
    for (const [label, value] of pairs) fragment.append(node("dt", "", label), node("dd", "", value));
    target.replaceChildren(fragment);
  }

  function resetResultView() {
    state.filter = "all";
    state.visible = PAGE_SIZE;
    state.resultsKey = "";
    state.eventsKey = "";
    state.optionsKey = "";
    ui["result-filter"].value = "all";
    feedback(ui["report-feedback"]);
  }

  function renderAll() {
    renderControls();
    renderJob();
    renderHistory();
  }

  function renderJob() {
    const job = currentJob();
    ui["activity-empty"].hidden = Boolean(job);
    ui["job-content"].hidden = !job;
    ui["job-status"].dataset.status = job?.status || "idle";
    ui["job-status"].textContent = job ? LABELS[job.status] : "尚未开始";
    if (!job) return;
    const done = Math.min(job.total, Object.values(job.counts).reduce((sum, value) => sum + value, 0));
    const elapsed = formatDuration(job);
    ui["job-caption"].textContent = `${formatDate(job.started_at)}${elapsed ? ` · 已用 ${elapsed}` : ""}`;
    ui["job-progress"].max = Math.max(1, job.total);
    ui["job-progress"].value = done;
    ui["job-progress"].setAttribute("aria-valuetext", `已处理 ${done} 条，共 ${job.total} 条`);
    ui["progress-ratio"].textContent = `${done} / ${job.total}`;
    const latest = job.events.at(-1);
    let detail = {
      queued: "任务已进入队列，等待开始。",
      running: "正在处理。请留意打开的浏览器中的授权过程。",
      stopping: "正在停止并完成收尾。已写出的文件会保留，未开始的条目将取消。",
      completed: job.counts.failed ? "任务已结束，部分条目未完成。可筛选失败项查看脱敏原因。" : "任务已结束，可在下方查看逐行处理结果。",
      cancelled: "任务已取消。已完成的本地文件仍然保留。",
      failed: "任务未能正常完成。已生成的文件不会因此删除。"
    }[job.status];
    if (job.status === "running" && latest?.status === "processing") {
      detail = `正在处理源文件第 ${latest.line} 行${latest.attempt ? ` · 第 ${latest.attempt} 次尝试` : ""}。请留意浏览器中的授权过程。`;
    } else if (job.status === "running" && latest?.status === "retrying") {
      detail = `源文件第 ${latest.line} 行在提交认证信息前遇到临时网络失败${latest.delay !== null ? `，等待 ${latest.delay} 秒` : ""}${latest.attempt ? `后进行第 ${latest.attempt} 次尝试` : "后重试"}。`;
    }
    ui["job-detail"].textContent = detail;
    const summary = document.createDocumentFragment();
    for (const status of ["success", "failed", "skipped", "cancelled"]) {
      summary.append(node("span", `count-${status}`, `${LABELS[status]} ${job.counts[status]}`));
    }
    ui["counts-summary"].replaceChildren(summary);
    ui["job-error"].hidden = !job.error;
    ui["job-error"].textContent = job.error ? resultError(job.error) : "";
    const optionsKey = job.id + JSON.stringify(job.options);
    if (optionsKey !== state.optionsKey) {
      const options = job.options;
      const booleanLabel = (value, yes, no) => value === null ? "未提供" : value ? yes : no;
      keyValues(ui["job-options-list"], [
        ["输出目录", options.output || "未提供"], ["浏览器", BROWSERS[options.browser] || "未提供"],
        ["单账号超时", options.timeout === null ? "未提供" : `${options.timeout} 秒`],
        ["处理条数", options.limit === null ? "全部" : `前 ${options.limit} 条`],
        ["临时网络重试", options.retries === null ? "未提供" : `最多 ${options.retries} 次，仅认证前临时网络失败`],
        ["浏览器窗口", booleanLabel(options.headless, "隐藏", "显示")],
        ["已有导出", booleanLabel(options.overwrite, "重新授权并覆盖", "跳过已有完整文件，不检查令牌有效性")],
        ["固定代理", booleanLabel(options.proxy_enabled, "已启用，不轮换", "未启用")]
      ]);
      state.optionsKey = optionsKey;
    }
    renderResults(job);
    renderEvents(job);
  }

  function rowDetail(result) {
    if (result.status === "success") return "已写入本地输出目录。";
    if (result.status === "skipped") return "保留已有完整导出，未检查令牌有效性。";
    if (result.status === "cancelled") return "本行已取消，未继续处理。";
    return resultError(result.error);
  }

  function renderResults(job) {
    const key = `${job.id}|${job.status}|${state.filter}|${state.visible}|${JSON.stringify(job.results)}`;
    if (key === state.resultsKey) return;
    state.resultsKey = key;
    const filtered = job.results.filter((result) => state.filter === "all" || result.status === state.filter);
    const shown = filtered.slice(0, state.visible);
    const fragment = document.createDocumentFragment();
    for (const result of shown) {
      const row = node("li", "line-row");
      const main = node("div", "row-main");
      main.append(badge(result.status), node("span", "row-detail", rowDetail(result)));
      const attempts = node("span", "row-tail", result.attempts === null ? "—" : `${result.attempts} 次\n尝试`);
      attempts.setAttribute("aria-label", result.attempts === null ? "未提供尝试次数" : `共尝试 ${result.attempts} 次`);
      row.append(lineNode(result.line), main, attempts);
      fragment.append(row);
    }
    ui["results-list"].replaceChildren(fragment);
    ui["results-count"].textContent = `显示 ${shown.length} / ${filtered.length} 条${state.filter !== "all" ? ` · ${LABELS[state.filter]}` : ""} · 按源行排列`;
    ui["results-empty"].hidden = filtered.length !== 0;
    ui["results-empty-title"].textContent = job.results.length === 0 ? "尚无已结束的条目" : "没有符合筛选条件的结果";
    ui["results-empty-detail"].textContent = job.results.length === 0
      ? ACTIVE.has(job.status) ? "正在运行的条目可在最近活动中查看，结束后会显示在这里。" : "此任务没有逐行结果，请查看任务状态及脱敏提示。"
      : "可以切换到“全部”，查看其他状态。";
    ui["load-more"].hidden = shown.length >= filtered.length;
    ui["load-more"].textContent = `再显示 ${Math.min(PAGE_SIZE, filtered.length - shown.length)} 条`;
  }

  function renderEvents(job) {
    const events = job.events.slice(-20).reverse();
    const key = job.id + JSON.stringify(events);
    if (key === state.eventsKey) return;
    state.eventsKey = key;
    const fragment = document.createDocumentFragment();
    for (const event of events) {
      const item = node("li");
      let text = LABELS[event.status];
      if (event.status === "processing" && event.attempt) text += ` · 第 ${event.attempt} 次尝试`;
      if (event.status === "retrying") text += `${event.delay !== null ? ` · 等待 ${event.delay} 秒` : ""}${event.attempt ? ` · 下一次为第 ${event.attempt} 次尝试` : ""}，仅限认证前临时网络失败`;
      if (event.status === "failed") text += ` · ${resultError(event.error)}`;
      if (event.status === "success") text += " · 已写入本地目录";
      if (event.status === "skipped") text += " · 保留已有完整文件，不检查令牌有效性";
      item.append(lineNode(event.line), node("span", event.status === "retrying" ? "event-retry" : event.status === "failed" ? "event-failed" : "", text));
      fragment.append(item);
    }
    ui["event-list"].replaceChildren(fragment);
    ui["events-empty"].hidden = events.length !== 0;
  }

  function selectJob(id) {
    if (!state.jobs.some((job) => job.id === id)) return;
    state.selectedId = id;
    resetResultView();
    renderAll();
    ui["activity-title"].focus();
    ui["activity-title"].scrollIntoView({ block: "start", behavior: "auto" });
  }

  function renderHistory() {
    ui["history-empty"].hidden = state.jobs.length !== 0;
    for (const [id, entry] of historyNodes) {
      if (!state.jobs.some((job) => job.id === id)) {
        entry.item.remove();
        historyNodes.delete(id);
      }
    }
    state.jobs.forEach((job, index) => {
      let entry = historyNodes.get(job.id);
      if (!entry) {
        const item = node("li");
        const button = node("button", "history-button");
        button.type = "button";
        const date = node("span", "history-date mono");
        const summary = node("span", "history-summary");
        const status = badge(job.status);
        button.append(date, summary, status);
        button.addEventListener("click", () => selectJob(job.id));
        item.append(button);
        entry = { item, button, date, summary, status };
        historyNodes.set(job.id, entry);
      }
      entry.button.setAttribute("aria-pressed", String(job.id === state.selectedId));
      entry.date.textContent = formatDate(job.started_at);
      entry.summary.textContent = `共 ${job.total} 条 · 成功 ${job.counts.success} · 失败 ${job.counts.failed} · 跳过 ${job.counts.skipped} · 取消 ${job.counts.cancelled}`;
      entry.status.textContent = LABELS[job.status];
      entry.status.dataset.status = job.status;
      // Update keyed nodes in place so polling does not destroy keyboard focus.
      const current = ui["history-list"].children[index];
      if (current !== entry.item) ui["history-list"].insertBefore(entry.item, current || null);
    });
  }

  async function runDiagnostics() {
    if (ui["run-diagnostics"].disabled) return;
    state.diagnosticsBusy = true;
    feedback(ui["diagnostics-feedback"], "正在检查本机依赖，不访问外网…", "info");
    renderControls();
    try {
      const data = await api("diagnostics", { method: "POST", body: {}, timeout: 30000 });
      if (!data || typeof data.playwright !== "boolean" || !Array.isArray(data.browsers) || !Array.isArray(data.notes)) throw new ApiError("invalid_response");
      const pairs = [
        ["Python", typeof data.python === "string" ? data.python.slice(0, 2048) : "未提供"],
        ["运行版本", ["string", "number"].includes(typeof data.version) ? String(data.version).slice(0, 100) : "未提供"],
        ["Playwright", data.playwright ? "已安装" : "未安装"]
      ];
      for (const browser of data.browsers.slice(0, 12)) {
        if (browser && typeof browser.name === "string" && typeof browser.available === "boolean") {
          pairs.push([BROWSERS[browser.name] || browser.name.slice(0, 60), browser.available ? "可用" : "不可用"]);
        }
      }
      keyValues(ui["diagnostics-values"], pairs);
      const notes = document.createDocumentFragment();
      for (const note of data.notes.slice(0, 20)) {
        if (typeof note === "string") notes.append(node("li", "", note.slice(0, 1000)));
      }
      ui["diagnostic-notes"].replaceChildren(notes);
      ui["diagnostics-content"].hidden = false;
      ui["diagnostics-empty"].hidden = true;
      feedback(ui["diagnostics-feedback"], "本机环境检查完成。此检查不验证账号或令牌，也不测试代理连通性。", "success", true);
    } catch (error) {
      feedback(ui["diagnostics-feedback"], errorText(error), "error", true);
      if (["disconnected", "request_timeout"].includes(error.code)) setConnection("disconnected");
    } finally {
      state.diagnosticsBusy = false;
      renderControls();
    }
  }

  ui.theme.addEventListener("change", () => {
    if (ui.theme.value === "system") document.documentElement.removeAttribute("data-theme");
    else if (["light", "dark"].includes(ui.theme.value)) document.documentElement.dataset.theme = ui.theme.value;
    // Appearance is intentionally not persisted: only the UI session token may use storage.
  });
  ui["source-file"].addEventListener("change", () => {
    const files = ui["source-file"].files;
    if (files?.length === 1) loadFile(files[0]);
  });
  let dragDepth = 0;
  ui["drop-zone"].addEventListener("dragenter", (event) => {
    event.preventDefault();
    if (!ui["task-fields"].disabled) {
      dragDepth += 1;
      ui["drop-zone"].classList.add("is-dragging");
    }
  });
  ui["drop-zone"].addEventListener("dragover", (event) => {
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = ui["task-fields"].disabled ? "none" : "copy";
  });
  ui["drop-zone"].addEventListener("dragleave", () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (!dragDepth) ui["drop-zone"].classList.remove("is-dragging");
  });
  ui["drop-zone"].addEventListener("drop", (event) => {
    event.preventDefault();
    dragDepth = 0;
    ui["drop-zone"].classList.remove("is-dragging");
    if (ui["task-fields"].disabled) return;
    const files = event.dataTransfer?.files;
    if (!files || files.length !== 1) {
      feedback(ui["input-feedback"], "一次只能导入一个 UTF-8 文本文件。", "error", true);
      return;
    }
    loadFile(files[0]);
  });
  // Do not navigate away and expose the raw local file when a drop misses the target.
  document.addEventListener("dragover", (event) => {
    if (event.dataTransfer?.types.includes("Files")) event.preventDefault();
  });
  document.addEventListener("drop", (event) => {
    if (event.dataTransfer?.types.includes("Files")) event.preventDefault();
  });
  ui["source-text"].addEventListener("paste", (event) => {
    const pasted = event.clipboardData?.getData("text");
    if (pasted === undefined) return;
    const input = ui["source-text"];
    const next = input.value.slice(0, input.selectionStart) + pasted + input.value.slice(input.selectionEnd);
    if (next.length > MAX_BYTES || new Blob([next]).size > MAX_BYTES) {
      event.preventDefault();
      inputError(new ApiError("input_too_large"), ui["source-text"]);
    }
  });
  ui["source-text"].addEventListener("input", () => {
    fileGeneration += 1;
    invalidateInput();
    state.fileText = "";
    state.fileName = "";
    ui["source-file"].value = "";
    const value = ui["source-text"].value;
    state.bytes = value.length > MAX_BYTES ? MAX_BYTES + 1 : new Blob([value]).size;
    state.source = value ? "paste" : null;
    if (state.bytes > MAX_BYTES) {
      // Reject, rather than silently truncate, an oversized non-paste input operation.
      ui["source-text"].value = "";
      state.source = null;
      state.bytes = 0;
      inputError(new ApiError("input_too_large"), ui["source-text"]);
    }
    renderSource();
  });
  ui["clear-input"].addEventListener("click", () => {
    if (ui["task-fields"].disabled) return;
    clearRawInput();
    renderControls();
    announce("原始输入及代理密码已从本页清空。");
  });
  ui["export-form"].addEventListener("input", (event) => {
    const target = event.target;
    if (target instanceof HTMLInputElement || target instanceof HTMLSelectElement || target instanceof HTMLTextAreaElement) {
      target.setCustomValidity("");
      target.removeAttribute("aria-invalid");
    }
    if (target !== ui["source-text"]) feedback(ui["form-feedback"]);
  });
  ui["proxy-enabled"].addEventListener("change", renderControls);
  ui["validate-input"].addEventListener("click", validateInput);
  ui["export-form"].addEventListener("submit", startJob);
  ui["stop-job"].addEventListener("click", stopJob);
  ui["download-report"].addEventListener("click", downloadReport);
  ui["run-diagnostics"].addEventListener("click", runDiagnostics);
  ui.reconnect.addEventListener("click", () => {
    if (token && !pollPromise) {
      setConnection("connecting");
      pollState();
    }
  });
  ui["view-active"].addEventListener("click", () => selectJob(state.activeId));
  ui["result-filter"].addEventListener("change", () => {
    state.filter = RESULT_STATUSES.has(ui["result-filter"].value) ? ui["result-filter"].value : "all";
    state.visible = PAGE_SIZE;
    const job = currentJob();
    if (job) {
      renderResults(job);
      const count = job.results.filter((result) => state.filter === "all" || result.status === state.filter).length;
      announce(`筛选结果 ${count} 条。`);
    }
  });
  ui["load-more"].addEventListener("click", () => {
    state.visible += PAGE_SIZE;
    const job = currentJob();
    if (job) {
      renderResults(job);
      announce(`已增加显示范围，最多显示 ${state.visible} 条。`);
    }
  });
  document.addEventListener("visibilitychange", () => {
    window.clearTimeout(pollTimer);
    if (document.hidden) schedulePoll();
    else pollState();
  });
  window.addEventListener("online", () => pollState());
  window.addEventListener("pagehide", () => {
    state.paused = true;
    window.clearTimeout(pollTimer);
  });
  window.addEventListener("pageshow", () => {
    state.paused = false;
    if (token) pollState();
  });
  window.addEventListener("hashchange", () => {
    if (new URLSearchParams(window.location.hash.slice(1)).has("token")) establishSession();
  });

  establishSession();
  renderSource();
  renderControls();
})();
