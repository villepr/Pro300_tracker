(() => {
  "use strict";

  const PAPER_DIMENSIONS_MM = {
    "4X6": [102, 152],
    "5X7": [127, 178],
    "10X15": [100, 150],
    "13X18": [130, 180],
    "A5": [148, 210],
    "A4": [210, 297],
    "LETTER": [216, 279],
    "A3": [297, 420],
    "A3+": [329, 483],
    "13X19": [329, 483],
    "A2": [420, 594],
  };

  const STANDARD_PAPER_SIZES = ["4x6", "A4", "A3", "A3+"];
  const BUILTIN_CANON_PAPERS = new Set([
    "Photo Paper Pro Platinum",
    "Photo Paper Pro Luster",
    "Photo Paper Plus Glossy II",
    "Photo Paper Plus Semi-Gloss",
    "Matte Photo Paper",
    "Pro Premium Matte",
    'Fine Art "Museum Etching"',
    "Plain Paper",
  ]);

  const EVENT_COLUMNS = {
    "": [
      { label: "Date", sort: "timestamp" },
      { label: "Type", sort: "event_type" },
      { label: "Details", sort: "summary" },
      { label: "Cost", sort: "total_cost", num: true },
    ],
    print: [
      { label: "Date", sort: "timestamp" },
      { label: "Job", sort: "summary" },
      { label: "Paper", sort: "paper_type" },
      { label: "Sheets", sort: "sheets", num: true },
      { label: "Paper Cost", sort: "paper_cost", num: true },
    ],
    cartridge_change: [
      {
        label: "Installed Date",
        sort: "timestamp",
        title: "Date this cartridge was installed (includes both active and past tanks)",
      },
      { label: "Tank", sort: "channel" },
      { label: "Details", sort: "summary" },
      { label: "Tank Price", sort: "ink_cost", num: true },
    ],
    maintenance: [
      { label: "Date", sort: "timestamp" },
      { label: "Details", sort: "summary" },
      { label: "Ink Used", sort: "ink_delta_pct", num: true },
      { label: "Est. Ink Value", sort: "ink_cost", num: true },
    ],
  };

  const state = {
    data: null,
    events: [],
    allRangeEvents: [],
    allCartridgeEvents: [],
    lastRangeKey: null,
    datePreset: "12m",
    filter: "",
    sortField: "timestamp",
    sortDir: "desc",
    editingPaperType: null,
    editingPaperRows: [],
    historyChannel: null,
    dismissedIdleKey: null,
    swapSelected: null,
    swapSnapshotKey: null,
  };

  // --- Helpers ---

  function escapeHtml(value) {
    if (value === null || value === undefined) return "";
    return String(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeColor(hex) {
    if (typeof hex === "string" && /^#[0-9a-fA-F]{3,8}$/.test(hex.trim())) {
      return hex.trim();
    }
    return "#71717a";
  }

  function getCurrency() {
    return state.data?.settings?.currency || "€";
  }

  function getActiveLocale() {
    const configured = state.data?.settings?.locale;
    if (configured && configured !== "auto") return configured;
    return navigator.language || "en-GB";
  }

  function getDecimalSeparator() {
    try {
      const parts = new Intl.NumberFormat(getActiveLocale()).formatToParts(1.1);
      const dec = parts.find((p) => p.type === "decimal");
      return dec ? dec.value : ".";
    } catch {
      return ".";
    }
  }

  function formatInputDecimal(value, decimals = 2) {
    if (value === null || value === undefined || value === "" || Number.isNaN(Number(value))) {
      return "";
    }
    const fixed = Number(value).toFixed(decimals);
    const sep = getDecimalSeparator();
    return sep === "." ? fixed : fixed.replace(".", sep);
  }

  function parseLocaleNumber(raw) {
    if (typeof raw === "number") return raw;
    const cleaned = String(raw ?? "")
      .trim()
      .replace(/[\s\u00A0]/g, "")
      .replace(",", ".");
    if (!cleaned) return NaN;
    return Number(cleaned);
  }

  function formatMoney(value) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) {
      return "—";
    }
    try {
      const formatted = new Intl.NumberFormat(getActiveLocale(), {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      }).format(Number(value));
      return `${getCurrency()}${formatted}`;
    } catch {
      return `${getCurrency()}${Number(value).toFixed(2)}`;
    }
  }

  function formatTimestamp(ts) {
    if (!ts) return "Never";
    const parsed = new Date(ts);
    if (Number.isNaN(parsed.getTime())) return String(ts);
    try {
      return new Intl.DateTimeFormat(getActiveLocale(), {
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
      }).format(parsed);
    } catch {
      const yyyy = parsed.getFullYear();
      const mm = String(parsed.getMonth() + 1).padStart(2, "0");
      const dd = String(parsed.getDate()).padStart(2, "0");
      const hh = String(parsed.getHours()).padStart(2, "0");
      const min = String(parsed.getMinutes()).padStart(2, "0");
      return `${yyyy}-${mm}-${dd} ${hh}:${min}`;
    }
  }

  function formatDateOnly(ts) {
    if (!ts) return null;
    const raw = String(ts).trim();
    const parsed = /^\d{4}-\d{2}-\d{2}$/.test(raw)
      ? new Date(`${raw}T12:00:00`)
      : new Date(raw);
    if (Number.isNaN(parsed.getTime())) return null;
    try {
      return new Intl.DateTimeFormat(getActiveLocale(), {
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
      }).format(parsed);
    } catch {
      const yyyy = parsed.getFullYear();
      const mm = String(parsed.getMonth() + 1).padStart(2, "0");
      const dd = String(parsed.getDate()).padStart(2, "0");
      return `${yyyy}-${mm}-${dd}`;
    }
  }

  function todayIso() {
    return isoDateDaysAgo(0);
  }

  function isoDateDaysAgo(daysAgo) {
    const d = new Date();
    d.setDate(d.getDate() - daysAgo);
    const yyyy = d.getFullYear();
    const mm = String(d.getMonth() + 1).padStart(2, "0");
    const dd = String(d.getDate()).padStart(2, "0");
    return `${yyyy}-${mm}-${dd}`;
  }

  function firstDayMonthsAgoIso(monthsAgo) {
    const now = new Date();
    const d = new Date(now.getFullYear(), now.getMonth() - monthsAgo, 1);
    const yyyy = d.getFullYear();
    const mm = String(d.getMonth() + 1).padStart(2, "0");
    return `${yyyy}-${mm}-01`;
  }

  function getActiveDateRange() {
    const preset = state.datePreset || "12m";
    if (preset === "6m") {
      return {
        start_date: firstDayMonthsAgoIso(5),
        end_date: todayIso(),
      };
    }
    if (preset === "12m") {
      return {
        start_date: firstDayMonthsAgoIso(11),
        end_date: todayIso(),
      };
    }
    if (preset === "24m") {
      return {
        start_date: firstDayMonthsAgoIso(23),
        end_date: todayIso(),
      };
    }
    if (preset === "custom") {
      return {
        start_date: document.getElementById("date-from").value || null,
        end_date: document.getElementById("date-to").value || null,
      };
    }
    return { start_date: null, end_date: null };
  }

  function updateExportCsvLink() {
    const link = document.getElementById("export-csv-link");
    const { start_date, end_date } = getActiveDateRange();
    const qs = new URLSearchParams();
    if (start_date) qs.set("start_date", start_date);
    if (end_date) qs.set("end_date", end_date);
    const query = qs.toString();
    link.href = query ? `/api/export/events.csv?${query}` : "/api/export/events.csv";
  }

  function inferDimensions(sizeStr, existingW = null, existingH = null) {
    if (existingW && existingH) return { width_mm: existingW, height_mm: existingH };
    const key = (sizeStr || "").trim().toUpperCase();
    const dims = PAPER_DIMENSIONS_MM[key];
    if (dims) return { width_mm: dims[0], height_mm: dims[1] };
    return { width_mm: existingW ?? 0, height_mm: existingH ?? 0 };
  }

  async function api(url, options = {}) {
    const init = { ...options };
    if (init.body && typeof init.body !== "string") {
      init.body = JSON.stringify(init.body);
      init.headers = { "Content-Type": "application/json", ...(init.headers || {}) };
    }
    const res = await fetch(url, init);
    let payload = null;
    try {
      payload = await res.json();
    } catch {
      payload = null;
    }
    if (!res.ok) {
      const msg = payload?.detail || payload?.error || `Request failed (${res.status})`;
      throw new Error(msg);
    }
    return payload;
  }

  function setLoading(btn, loading) {
    if (!btn) return;
    btn.disabled = loading;
    btn.classList.toggle("is-loading", loading);
  }

  function showToast(message, type = "info") {
    const container = document.getElementById("toast-container");
    const toast = document.createElement("div");
    toast.className = `toast ${type === "error" ? "toast-error" : type === "success" ? "toast-success" : ""}`;

    const text = document.createElement("span");
    text.textContent = message;

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "modal-close";
    closeBtn.setAttribute("aria-label", "Dismiss");
    closeBtn.textContent = "×";
    closeBtn.addEventListener("click", () => toast.remove());

    toast.append(text, closeBtn);
    container.appendChild(toast);

    setTimeout(() => {
      if (toast.isConnected) toast.remove();
    }, 4500);
  }

  // --- Data Loading ---

  async function loadState() {
    state.data = await api("/api/state");
    renderAll();
  }

  async function loadEvents(filter = state.filter, forceRangeReload = false) {
    state.filter = filter;
    const { start_date, end_date } = getActiveDateRange();
    const rangeKey = `${start_date || ""}|${end_date || ""}`;
    updateExportCsvLink();

    const buildQuery = (eventType) => {
      const qs = new URLSearchParams({ limit: "2000" });
      if (eventType) qs.set("event_type", eventType);
      if (start_date) qs.set("start_date", start_date);
      if (end_date) qs.set("end_date", end_date);
      return `/api/events?${qs.toString()}`;
    };

    const needAllFetch = forceRangeReload || state.lastRangeKey !== rangeKey || !filter;
    const needCartHistory = forceRangeReload || !state.allCartridgeEvents.length;

    const requests = [];
    if (needAllFetch && filter) {
      requests.push(
        api(buildQuery("")).then((r) => {
          state.allRangeEvents = Array.isArray(r?.events) ? r.events : [];
          state.lastRangeKey = rangeKey;
        }),
        api(buildQuery(filter)).then((r) => {
          state.events = Array.isArray(r?.events) ? r.events : [];
        })
      );
    } else if (!filter) {
      requests.push(
        api(buildQuery("")).then((r) => {
          state.allRangeEvents = Array.isArray(r?.events) ? r.events : [];
          state.events = state.allRangeEvents;
          state.lastRangeKey = rangeKey;
        })
      );
    } else {
      requests.push(
        api(buildQuery(filter)).then((r) => {
          state.events = Array.isArray(r?.events) ? r.events : [];
        })
      );
    }

    if (needCartHistory) {
      requests.push(
        api("/api/events?event_type=cartridge_change&limit=2000").then((r) => {
          state.allCartridgeEvents = Array.isArray(r?.events) ? r.events : [];
        })
      );
    }

    await Promise.all(requests);
    renderSpendOverview();
    renderEvents();
  }

  async function refreshAll() {
    await Promise.all([loadState(), loadEvents(state.filter, true)]);
  }

  async function loadInfo() {
    try {
      const info = await api("/api/info");
      document.getElementById("info-release-date").textContent = info?.release_date || "—";
      const mem = info?.memory_mb;
      document.getElementById("info-memory").textContent =
        mem !== null && mem !== undefined && !Number.isNaN(Number(mem))
          ? `${Number(mem).toFixed(1)} MB`
          : "—";
      document.getElementById("info-db-path").textContent = info?.db_path || "—";
      document.getElementById("info-ppl-dir").textContent =
        info?.ppl_history_found === false
          ? "Not found (optional)"
          : info?.ppl_history_dir || "—";
      document.getElementById("info-media-dir").textContent =
        info?.media_profiles_found === false
          ? "Not found (optional)"
          : info?.media_profiles_dir || "—";
    } catch {
      // Keep placeholder dashes if info endpoint is temporarily unavailable
    }
  }

  // --- Rendering ---

  function renderAll() {
    if (!state.data) return;
    renderHeader();
    renderIdleAlertBanner();
    renderInkLevels();
    renderSwapPlan();
    renderCostSummary();
    renderEvents();
    renderSettingsForm();
    renderCartridgesTable();
    renderPapersTable();
  }

  function getIdleReminderStatus() {
    const reminder = state.data?.idle_reminder;
    if (reminder && typeof reminder === "object") {
      const rawIdleDays =
        reminder.idle_days ?? reminder.days_since_last_activity ?? reminder.days_since_last_print;
      const idleDays =
        rawIdleDays !== null && rawIdleDays !== undefined && !Number.isNaN(Number(rawIdleDays))
          ? Number(rawIdleDays)
          : null;
      const lastPrintAt = reminder.last_print_at || null;
      const lastActivityAt = reminder.last_activity_at || lastPrintAt;
      const hasPrints =
        reminder.has_prints !== undefined
          ? Boolean(reminder.has_prints)
          : Boolean(lastPrintAt);
      const hasActivity =
        reminder.has_activity !== undefined
          ? Boolean(reminder.has_activity)
          : Boolean(lastActivityAt || hasPrints);
      return {
        enabled: Boolean(reminder.enabled),
        threshold_days: Number(reminder.threshold_days) || 7,
        idle_days: idleDays,
        has_prints: hasPrints,
        has_activity: hasActivity,
        last_print_at: lastPrintAt,
        last_activity_at: lastActivityAt,
        last_activity_type: reminder.last_activity_type || (lastPrintAt ? "print" : null),
        is_due: Boolean(reminder.is_due),
      };
    }

    const settings = state.data?.settings || {};
    const activity = state.data?.activity_summary || {};
    const enabled = Boolean(settings.idle_reminder_enabled);
    const thresholdDays = Number(settings.idle_reminder_days) || 7;
    const rawDays = activity.days_since_last_activity ?? activity.days_since_last_print;
    const idleDays =
      rawDays !== null && rawDays !== undefined && !Number.isNaN(Number(rawDays))
        ? Number(rawDays)
        : null;
    const lastPrintAt = activity.last_print_at || null;
    const lastActivityAt = activity.last_activity_at || lastPrintAt;
    const hasPrints =
      activity.has_prints !== undefined
        ? Boolean(activity.has_prints)
        : Boolean(lastPrintAt);
    const hasActivity =
      activity.has_activity !== undefined
        ? Boolean(activity.has_activity)
        : Boolean(lastActivityAt || hasPrints || idleDays !== null);
    return {
      enabled,
      threshold_days: thresholdDays,
      idle_days: idleDays,
      has_prints: hasPrints,
      has_activity: hasActivity,
      last_print_at: lastPrintAt,
      last_activity_at: lastActivityAt,
      last_activity_type: activity.last_activity_type || (lastPrintAt ? "print" : null),
      is_due: enabled && idleDays !== null && idleDays >= thresholdDays,
    };
  }

  function getIdleDismissKey(status) {
    const idleDays = status.idle_days ?? "";
    const lastActivityAt = status.last_activity_at || status.last_print_at || "";
    const thresholdDays = status.threshold_days ?? "";
    return `${idleDays}|${lastActivityAt}|${thresholdDays}`;
  }

  function renderIdleAlertBanner() {
    const banner = document.getElementById("idle-alert-banner");
    const titleEl = document.getElementById("idle-alert-title");
    const messageEl = document.getElementById("idle-alert-message");
    if (!banner || !titleEl || !messageEl) return;

    const status = getIdleReminderStatus();
    if (!status.enabled || !status.is_due || status.idle_days === null) {
      banner.hidden = true;
      return;
    }

    const dismissKey = getIdleDismissKey(status);
    if (state.dismissedIdleKey === dismissKey) {
      banner.hidden = true;
      return;
    }

    const days = status.idle_days;
    const dayWord = days === 1 ? "day" : "days";
    titleEl.textContent = `Printer idle for ${days} ${dayWord}`;

    const nozzleTip = `(${status.threshold_days}-day reminder). Run a quick Nozzle Check from the printer menu to help prevent heavy cleaning cycles.`;
    if (!status.has_activity) {
      messageEl.textContent = `— No prints or nozzle checks logged since tracking started ${nozzleTip}`;
    } else {
      const formattedDate = formatDateOnly(status.last_activity_at || status.last_print_at);
      if (formattedDate) {
        messageEl.textContent = `— No printhead activity since ${formattedDate} ${nozzleTip}`;
      } else {
        messageEl.textContent = `— No printhead activity in ${days} ${dayWord} ${nozzleTip}`;
      }
    }

    banner.hidden = false;
  }

  function renderHeader() {
    const { settings, latest_snapshot } = state.data;
    const ip = settings?.printer_ip || "Not configured";
    const polledText = latest_snapshot?.timestamp
      ? `Last polled ${formatTimestamp(latest_snapshot.timestamp)}`
      : "Never polled";

    document.getElementById("header-subtitle").textContent = `${ip} · ${polledText}`;
  }

  function formatRelativeDays(days) {
    if (days === null || days === undefined || Number.isNaN(Number(days))) {
      return "None recorded yet";
    }
    const n = Number(days);
    if (n === 0) return "Today";
    if (n === 1) return "1 day ago";
    return `${n} days ago`;
  }

  function renderInkLevels() {
    const rack = document.getElementById("ink-rack");
    const cartridges = state.data.cartridges || [];
    const snapshot = state.data.latest_snapshot;

    if (!cartridges.length) {
      rack.innerHTML = `<div class="empty-cell">No cartridge data available.</div>`;
    } else {
      rack.innerHTML = cartridges
        .map((cart) => {
          const rawLevel = cart.level ?? snapshot?.levels?.[cart.channel];
          const hasLevel = rawLevel !== null && rawLevel !== undefined && !Number.isNaN(Number(rawLevel));
          const level = hasLevel ? Math.max(0, Math.min(100, Number(rawLevel))) : null;
          const isLow = level !== null && level <= 20;
          const fillHeight = level !== null ? level : 0;
          const color = safeColor(cart.color_hex);
          const channel = escapeHtml(cart.channel);
          const name = escapeHtml(cart.name);
          const price = formatMoney(cart.unit_price);
          const lastChanged = cart.last_changed ? escapeHtml(cart.last_changed) : "—";

          return `
            <div class="ink-slot ${isLow ? "is-low" : ""}" role="listitem">
              <span class="ink-channel-badge">${channel}</span>
              <div class="ink-bar-track" aria-label="${name} ${level !== null ? `${level}%` : "unknown"}">
                <div class="ink-bar-fill" style="height: ${fillHeight}%; background-color: ${color};"></div>
              </div>
              <div class="ink-pct num">${level !== null ? `${level}%` : "—"}</div>
              <div class="ink-name">${name}</div>
              <div class="ink-meta num">
                <span class="ink-price">${escapeHtml(price)}</span>
                <span title="Last changed">${lastChanged}</span>
              </div>
            </div>
          `;
        })
        .join("");
    }

    const absorber = snapshot?.absorber_level;
    const absorberValEl = document.getElementById("absorber-value");
    const absorberBarEl = document.getElementById("absorber-bar-fill");
    if (absorber !== null && absorber !== undefined && !Number.isNaN(Number(absorber))) {
      const pct = Math.max(0, Math.min(100, Number(absorber)));
      absorberValEl.textContent = `${pct}% remaining`;
      absorberBarEl.style.width = `${pct}%`;
    } else {
      absorberValEl.textContent = "—";
      absorberBarEl.style.width = "0%";
    }

    const lowCount = cartridges.filter((c) => {
      const lv = c.level ?? snapshot?.levels?.[c.channel];
      return lv !== null && lv !== undefined && Number(lv) <= 20;
    }).length;
    document.getElementById("ink-card-meta").textContent =
      lowCount > 0 ? `${lowCount} tank${lowCount > 1 ? "s" : ""} low (≤ 20%)` : "";

    const activity = state.data?.activity_summary || {};
    const lastPrint = formatRelativeDays(activity.days_since_last_print);
    const lastCleaning = formatRelativeDays(activity.days_since_last_cleaning);
    const hasNozzleCheck =
      activity.days_since_last_nozzle_check !== null &&
      activity.days_since_last_nozzle_check !== undefined;
    const activityParts = [`Last print: ${lastPrint}`];
    if (hasNozzleCheck) {
      activityParts.push(`Last nozzle check: ${formatRelativeDays(activity.days_since_last_nozzle_check)}`);
    }
    activityParts.push(`Last cleaning cycle: ${lastCleaning}`);
    document.getElementById("ink-activity-strip").textContent = activityParts.join(" · ");
  }

  // --- Next Ink Swap Plan ---

  function countSwapWaves(sortedAfterLevels, windowPct) {
    if (!sortedAfterLevels.length) return 0;
    let waves = 0;
    let waveStart = null;
    for (const lvl of sortedAfterLevels) {
      if (waveStart === null || lvl - waveStart > windowPct) {
        waves += 1;
        waveStart = lvl;
      }
    }
    return waves;
  }

  function sameChannelSet(setA, arrOrSetB) {
    const setB = arrOrSetB instanceof Set ? arrOrSetB : new Set(arrOrSetB || []);
    if (setA.size !== setB.size) return false;
    for (const item of setA) {
      if (!setB.has(item)) return false;
    }
    return true;
  }

  function evaluateSwapSelection(advisor, cartridges, selectedSet) {
    const cal = advisor.calibration || {};
    const flushDrop = Number(cal.flush_drop_pct_per_channel ?? 5.0);
    const fixedFlushCost = Number(cal.fixed_flush_cost ?? 0);
    const projected = advisor.projected_levels || {};
    const prices = new Map(
      cartridges.map((c) => [c.channel, Number(c.unit_price || 0)])
    );
    const ordered = cartridges.map((c) => c.channel);

    const forced = ordered.filter((ch) => Number(projected[ch] ?? 0) <= 0);
    const missingForced = forced.filter((ch) => !selectedSet.has(ch));

    const postFlush = {};
    const cascades = [];
    const unselected = [];

    for (const ch of ordered) {
      const proj = Number(projected[ch] ?? 0);
      if (selectedSet.has(ch)) {
        postFlush[ch] = Math.max(0, Math.round(100 - flushDrop));
      } else {
        const after = Math.max(0, Math.round(proj - flushDrop));
        postFlush[ch] = after;
        if (proj <= flushDrop + 1) {
          cascades.push({ channel: ch, before: proj, after });
        }
        unselected.push({ channel: ch, before: proj, after });
      }
    }

    unselected.sort((a, b) => a.after - b.after);
    const lowestRemaining = unselected[0] || null;
    const waveWindow = Math.max(8, flushDrop * 1.6);
    const lowUnselectedAfter = unselected
      .filter((item) => item.after < 25)
      .map((item) => item.after);
    const extraFlushes = countSwapWaves(lowUnselectedAfter, waveWindow);

    let switchCost = 0;
    let forfeitedPct = 0;
    let forfeitedCost = 0;
    const selectedPrices = new Set();
    for (const ch of selectedSet) {
      const p = prices.get(ch) ?? 0;
      const proj = Number(projected[ch] ?? 0);
      switchCost += p;
      forfeitedPct += proj;
      forfeitedCost += (proj / 100) * p;
      selectedPrices.add(p.toFixed(2));
    }

    const totalWaste = fixedFlushCost + forfeitedCost + extraFlushes * fixedFlushCost;
    const rec = advisor.recommended || {};
    const recSet = new Set(rec.selected || []);
    const recWaste = Number(rec.total_waste ?? totalWaste);

    let netVal = 0;
    let netSub = "";
    let tone = "ok";

    if (missingForced.length > 0) {
      netVal = -fixedFlushCost;
      netSub = `Must include empty ${missingForced.join(", ")}`;
      tone = "error";
    } else if (cascades.length > 0) {
      netVal = recWaste - totalWaste;
      netSub = `${cascades.length} tank${cascades.length > 1 ? "s" : ""} will cascade into another flush`;
      tone = "error";
    } else if (sameChannelSet(selectedSet, recSet)) {
      netVal = Number(rec.net_savings ?? 0);
      netSub = rec.baseline_label || "Optimal bundle";
      tone = "ok";
    } else if (extraFlushes > Number(rec.extra_flushes ?? 0)) {
      netVal = recWaste - totalWaste;
      const addedFlushes = extraFlushes - Number(rec.extra_flushes ?? 0);
      netSub = `vs. recommended (${addedFlushes} extra solo flush${addedFlushes > 1 ? "es" : ""})`;
      tone = "warn";
    } else {
      netVal = recWaste - totalWaste;
      netSub = "vs. recommended (discarding healthy ink)";
      tone = "warn";
    }

    return {
      forced,
      missingForced,
      cascades,
      postFlush,
      lowestRemaining,
      extraFlushes,
      count: selectedSet.size,
      orderedSelected: ordered.filter((ch) => selectedSet.has(ch)),
      switchCost,
      uniformPrice: selectedPrices.size === 1 ? Number([...selectedPrices][0]) : null,
      forfeitedPct,
      forfeitedCost,
      totalWaste,
      netVal,
      netSub,
      tone,
      isRecommended: sameChannelSet(selectedSet, recSet),
    };
  }

  function renderSwapPlan() {
    const card = document.getElementById("swap-plan-card");
    if (!card) return;

    const advisor = state.data?.swap_advisor;
    const cartridges = state.data?.cartridges || [];
    if (!advisor || !advisor.available || !cartridges.length) {
      card.hidden = true;
      return;
    }

    card.hidden = false;
    const isNow = advisor.mode === "swap_now";
    const cal = advisor.calibration || {};
    const rec = advisor.recommended || {};
    const recChannels = Array.isArray(rec.selected) ? rec.selected : [];
    const projected = advisor.projected_levels || {};
    const currentLevels = advisor.current_levels || {};
    const flushDrop = Number(cal.flush_drop_pct_per_channel ?? 5.0);
    const fixedFlushCost = Number(cal.fixed_flush_cost ?? 0);

    // Reset What-If selection whenever underlying snapshot levels change
    const snapKey = `${state.data?.latest_snapshot?.id || 0}|${JSON.stringify(currentLevels)}|${recChannels.join(",")}`;
    if (state.swapSnapshotKey !== snapKey || !(state.swapSelected instanceof Set)) {
      state.swapSnapshotKey = snapKey;
      state.swapSelected = new Set(recChannels);
    }

    const evalRes = evaluateSwapSelection(advisor, cartridges, state.swapSelected);

    // Card header & mode state
    card.classList.toggle("is-swap-now", isNow);
    document.getElementById("swap-plan-title").textContent = isNow
      ? "Swap Now — Recommended Bundle"
      : "Next Ink Swap Plan";

    const modePill = document.getElementById("swap-plan-mode-pill");
    modePill.textContent = isNow ? "Action Required" : "Planning Ahead";
    modePill.classList.toggle("is-action", isNow);

    const headlineEl = document.getElementById("swap-plan-headline");
    const triggerList = (advisor.trigger_channels || []).map((ch) => {
      const lv = currentLevels[ch];
      return `${escapeHtml(ch)} (${lv}%)`;
    });
    const recListStr = recChannels.map(escapeHtml).join(", ");
    if (isNow) {
      headlineEl.innerHTML =
        `<strong>${triggerList.join(", ")}</strong> at empty/critical — swap selected tanks in one cover-open session to share a single ~${escapeHtml(formatMoney(fixedFlushCost))} flush.`;
    } else if (advisor.all_healthy) {
      headlineEl.innerHTML =
        `All tanks are healthy (lowest: <strong>${triggerList.join(", ")}</strong>). Recommendations will refine as channels diverge.`;
    } else {
      headlineEl.innerHTML =
        `Projected trigger: <strong>${triggerList.join(", ")}</strong> after ~${Number(advisor.drain_until_trigger || 0)}% drain · Recommended spares to have ready: <strong>${recListStr}</strong>`;
    }

    const resetBtn = document.getElementById("swap-plan-reset-btn");
    resetBtn.hidden = evalRes.isRecommended;

    // 4-tile summary strip
    document.getElementById("swap-metric-count").textContent =
      `${evalRes.count} tank${evalRes.count === 1 ? "" : "s"}`;
    document.getElementById("swap-metric-channels").textContent =
      evalRes.orderedSelected.length ? evalRes.orderedSelected.join(", ") : "None selected";

    document.getElementById("swap-metric-switch-cost").textContent = formatMoney(evalRes.switchCost);
    document.getElementById("swap-metric-switch-sub").textContent =
      evalRes.count === 0
        ? "No tanks selected"
        : evalRes.uniformPrice !== null
          ? `${evalRes.count} × ${formatMoney(evalRes.uniformPrice)} upfront`
          : "Sum of selected tank prices";

    document.getElementById("swap-metric-forfeit-label").textContent = isNow
      ? "Forfeited Ink (discarded)"
      : "Est. Forfeited Ink (at swap)";
    document.getElementById("swap-metric-forfeit").textContent =
      `${isNow ? "" : "~"}${formatMoney(evalRes.forfeitedCost)}`;
    document.getElementById("swap-metric-forfeit-sub").textContent =
      `${evalRes.forfeitedPct}% remaining across old tanks`;

    const savTile = document.getElementById("swap-metric-savings-tile");
    savTile.classList.remove("is-ok", "is-warn", "is-error");
    savTile.classList.add(`is-${evalRes.tone}`);
    const savPrefix = evalRes.netVal > 0 ? "+" : evalRes.netVal < 0 ? "-" : "";
    document.getElementById("swap-metric-savings").textContent =
      `${savPrefix}${formatMoney(Math.abs(evalRes.netVal))}`;
    document.getElementById("swap-metric-savings-sub").textContent = evalRes.netSub;

    // Outcome callout banner
    const banner = document.getElementById("swap-outcome-banner");
    banner.classList.remove("is-ok", "is-warn", "is-error");
    banner.classList.add(`is-${evalRes.tone}`);
    const flushDropLabel = Number.isInteger(flushDrop) ? `${flushDrop}%` : `${flushDrop.toFixed(1)}%`;

    if (evalRes.missingForced.length > 0) {
      banner.innerHTML =
        `<span class="swap-outcome-lead-error">Empty tank excluded:</span> <strong>${escapeHtml(evalRes.missingForced.join(", "))}</strong> reaches 0% and must be swapped to resume printing.`;
    } else if (evalRes.cascades.length > 0) {
      const list = evalRes.cascades
        .map((x) => `<strong>${escapeHtml(x.channel)}</strong> (${x.before}% → ${x.after}%)`)
        .join(", ");
      banner.innerHTML =
        `<span class="swap-outcome-lead-error">Cascade warning:</span> The -${escapeHtml(flushDropLabel)} swap flush will knock ${list} to empty or near-empty, triggering an immediate second <strong>~${escapeHtml(formatMoney(fixedFlushCost))}</strong> flush cycle.`;
    } else if (evalRes.extraFlushes > Number(rec.extra_flushes ?? 0) && evalRes.lowestRemaining) {
      const lowest = evalRes.lowestRemaining;
      const lowestPrice = cartridges.find((c) => c.channel === lowest.channel)?.unit_price ?? 0;
      banner.innerHTML =
        `<span class="swap-outcome-lead-warn">Stranded tank ahead:</span> Skipping <strong>${escapeHtml(lowest.channel)}</strong> saves ${escapeHtml(formatMoney(lowestPrice))} upfront, but leaves it at <strong>~${lowest.after}%</strong> after the flush while the other tanks sit much higher — likely forcing a solo <strong>~${escapeHtml(formatMoney(fixedFlushCost))}</strong> flush later (<strong>-${escapeHtml(formatMoney(Math.abs(evalRes.netVal)))}</strong> net vs. bundling).`;
    } else if (evalRes.isRecommended) {
      const floorPct = evalRes.lowestRemaining ? evalRes.lowestRemaining.after : Math.round(100 - flushDrop);
      if (evalRes.netVal > 0) {
        const flushesSaved = Number(rec.absorber_flushes_saved || 0);
        const absNote = flushesSaved > 0
          ? `, saves <strong>${flushesSaved} absorber flush${flushesSaved > 1 ? "es" : ""}</strong>,`
          : ",";
        banner.innerHTML =
          `<span class="swap-outcome-lead-ok">Optimal bundle:</span> Swapping ${evalRes.count} tank${evalRes.count === 1 ? "" : "s"} forfeits <strong>${isNow ? "" : "~"}${escapeHtml(formatMoney(evalRes.forfeitedCost))}</strong> of remaining ink, delivers <strong>+${escapeHtml(formatMoney(evalRes.netVal))} net savings</strong> (${escapeHtml(rec.baseline_label || "")})${absNote} and resets your lowest tank to <strong>~${floorPct}%</strong>.`;
      } else {
        banner.innerHTML =
          `<span class="swap-outcome-lead-ok">Optimal swap:</span> No additional tanks need bundling right now. Lowest remaining tank after the -${escapeHtml(flushDropLabel)} flush will be <strong>~${floorPct}%</strong>.`;
      }
    } else {
      banner.innerHTML =
        `<span class="swap-outcome-lead-warn">Over-bundling:</span> Your selection includes healthy tank(s) with plenty of ink left. Removing them avoids discarding unnecessary ink (<strong>-${escapeHtml(formatMoney(Math.abs(evalRes.netVal)))}</strong> vs. recommended bundle).`;
    }

    // Dynamic preset buttons
    const presetsEl = document.getElementById("swap-presets");
    const forcedArr = advisor.forced_channels || [];
    const cascadeArr = advisor.cascade_only_channels || [];
    const presetDefs = [
      { id: "forced", label: "Forced only", channels: forcedArr.length ? forcedArr : recChannels.slice(0, 1) },
    ];
    if (
      cascadeArr.length > forcedArr.length &&
      !sameChannelSet(new Set(cascadeArr), recChannels)
    ) {
      const skipped = recChannels.filter((ch) => !cascadeArr.includes(ch));
      const midLabel =
        skipped.length === 1
          ? `Skip ${skipped[0]} (${cascadeArr.length})`
          : `Cascade-safe (${cascadeArr.length})`;
      presetDefs.push({ id: "cascade", label: midLabel, channels: cascadeArr });
    }
    presetDefs.push({
      id: "recommended",
      label: `Recommended (${recChannels.length})`,
      channels: recChannels,
    });

    presetsEl.innerHTML = presetDefs
      .map(
        (p) =>
          `<button type="button" class="btn btn-secondary btn-xs swap-preset-btn" data-channels="${escapeHtml(p.channels.join(","))}">${escapeHtml(p.label)}</button>`
      )
      .join("");

    // What-If tank checkboxes (sorted by projected level ascending)
    const sortedCarts = [...cartridges].sort((a, b) => {
      const pa = Number(projected[a.channel] ?? 100);
      const pb = Number(projected[b.channel] ?? 100);
      return pa - pb;
    });

    const whatIfGrid = document.getElementById("swap-whatif-grid");
    whatIfGrid.innerHTML = sortedCarts
      .map((cart) => {
        const ch = cart.channel;
        const isSel = state.swapSelected.has(ch);
        const proj = Number(projected[ch] ?? 0);
        const forfeit = (proj / 100) * Number(cart.unit_price || 0);
        const color = safeColor(cart.color_hex);
        return `
          <label class="swap-whatif-pill ${isSel ? "is-selected" : ""}">
            <span class="swap-whatif-left">
              <input type="checkbox" class="swap-whatif-cb" data-channel="${escapeHtml(ch)}" ${isSel ? "checked" : ""}>
              <span class="swap-dot" style="background-color: ${color};"></span>
              <span class="swap-whatif-ch">${escapeHtml(ch)}</span>
              <span class="num">${isNow ? "" : "~"}${proj}%</span>
            </span>
            <span class="swap-whatif-cost num">${escapeHtml(formatMoney(forfeit))}</span>
          </label>
        `;
      })
      .join("");

    // After-Swap Tank Levels Preview table
    document.getElementById("swap-preview-title").textContent =
      `After-Swap Tank Levels Preview (Includes -${flushDropLabel} Swap Flush Across All ${cartridges.length} Channels)`;
    document.getElementById("swap-th-at-swap").textContent = isNow ? "Live Now" : "Projected at Swap";
    document.getElementById("swap-post-flush-floor").textContent = evalRes.lowestRemaining
      ? `Lowest tank after flush: ${evalRes.lowestRemaining.channel} (${evalRes.lowestRemaining.after}%)`
      : `All ${cartridges.length} tanks swapped (floor: ${Math.round(100 - flushDrop)}%)`;

    const previewBody = document.getElementById("swap-preview-tbody");
    previewBody.innerHTML = sortedCarts
      .map((cart) => {
        const ch = cart.channel;
        const isSel = state.swapSelected.has(ch);
        const cur = Number(currentLevels[ch] ?? 0);
        const proj = Number(projected[ch] ?? 0);
        const after = Number(evalRes.postFlush[ch] ?? 0);
        const forfeit = isSel ? (proj / 100) * Number(cart.unit_price || 0) : 0;
        const color = safeColor(cart.color_hex);

        let actionHtml = `<span class="swap-action-keep">Keep</span>`;
        if (isSel) {
          actionHtml =
            proj === 0
              ? `<span class="swap-action-empty">Swap (empty)</span>`
              : `<span class="swap-action-swap">Swap (bundle)</span>`;
        } else if (proj <= flushDrop + 1) {
          actionHtml = `<span class="swap-action-empty">Keep → Cascade!</span>`;
        } else if (after < 20) {
          actionHtml = `<span class="swap-action-warn">Keep → Stranded</span>`;
        }

        const afterClass =
          after <= 2 ? "swap-after-danger" : after < 20 ? "swap-after-warn" : "";

        return `
          <tr class="${isSel ? "is-selected-row" : ""}">
            <td>
              <span class="swap-tank-cell">
                <span class="swap-dot" style="background-color: ${color};"></span>
                <span><strong>${escapeHtml(ch)}</strong> <span class="swap-tank-name">${escapeHtml(cart.name)}</span></span>
              </span>
            </td>
            <td class="num-col">${cur}%</td>
            <td class="num-col">${isNow ? "" : "~"}${proj}%</td>
            <td>${actionHtml}</td>
            <td class="num-col ${afterClass}">${after}%</td>
            <td class="num-col">${forfeit > 0 ? escapeHtml(formatMoney(forfeit)) : "—"}</td>
          </tr>
        `;
      })
      .join("");

    // Collapsible Calibration History drawer
    const history = Array.isArray(advisor.history) ? advisor.history : [];
    const sampleCount = Number(cal.sample_count || 0);
    const summaryEl = document.getElementById("swap-calibration-summary-text");
    if (sampleCount > 0) {
      const swapWord = sampleCount === 1 ? "swap" : "swaps";
      const scalingNote = cal.has_single_tank_sample ? "" : " · 1-tank scaling pending";
      summaryEl.textContent =
        `Swap Flush Calibration History (${sampleCount} measured ${swapWord} · ~${flushDropLabel}/ch · ${formatMoney(fixedFlushCost)}/flush${scalingNote})`;
    } else {
      summaryEl.textContent =
        `Swap Flush Calibration History (No measured swaps yet · using ${flushDropLabel}/ch default estimate)`;
    }

    const histWrap = document.getElementById("swap-history-table-wrap");
    const histBody = document.getElementById("swap-history-tbody");
    if (!history.length) {
      histWrap.hidden = true;
    } else {
      histWrap.hidden = false;
      histBody.innerHTML = history
        .map((s) => {
          const dateLabel = formatDateOnly(s.timestamp) || String(s.timestamp || "").slice(0, 10);
          const swappedText = `${s.tanks_swapped_count} (${(s.tanks_swapped || []).join(", ")})`;
          const unchText =
            s.unchanged_count > 0
              ? `-${Number(s.unchanged_avg_pct).toFixed(1)}%/ch (-${s.unchanged_drop_pct}%)`
              : "—";
          const primeText = `-${Number(s.new_prime_avg_pct).toFixed(1)}%/ch (-${s.new_prime_drop_pct}%)`;
          const totalText = `-${s.total_flush_pct}% (${formatMoney(s.total_flush_cost)})${s.is_clean ? "" : " *"}`;
          const forfeitText =
            s.abandoned_pct > 0
              ? `${s.abandoned_pct}% (${formatMoney(s.abandoned_cost)})`
              : "0%";
          let savedHtml = "—";
          if (s.est_saved !== null && s.est_saved !== undefined) {
            const val = Number(s.est_saved);
            const cls = val >= 0 ? "swap-saved-pos" : "swap-saved-neg";
            const sign = val > 0 ? "+" : val < 0 ? "-" : "";
            savedHtml = `<span class="${cls}">${sign}${escapeHtml(formatMoney(Math.abs(val)))}</span>`;
          }
          return `
            <tr>
              <td>${escapeHtml(dateLabel)}</td>
              <td>${escapeHtml(swappedText)}</td>
              <td class="num-col">${escapeHtml(unchText)}</td>
              <td class="num-col">${escapeHtml(primeText)}</td>
              <td class="num-col"><strong>${escapeHtml(totalText)}</strong></td>
              <td class="num-col">${escapeHtml(forfeitText)}</td>
              <td class="num-col">${savedHtml}</td>
            </tr>
          `;
        })
        .join("");
    }

    const tipEl = document.getElementById("swap-calibration-tip");
    const hasUnclean = history.some((s) => !s.is_clean);
    const uncleanNote = hasUnclean
      ? " (* Includes print activity in the same poll window; excluded from flush calibration.)"
      : "";
    tipEl.innerHTML =
      `<strong>Tip for clean calibration:</strong> Replace bundled tanks in a single cover-open session, wait for priming to finish, and click <strong>Poll Printer</strong> before printing.${
        cal.has_single_tank_sample
          ? ""
          : " Once a 1- or 2-tank swap is logged, the model automatically separates fixed per-session flush cost from any per-tank priming cost."
      }${escapeHtml(uncleanNote)}`;
  }

  const DAY_MS = 86400000;
  const MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

  function parseUtcDayMs(dateStr) {
    if (!dateStr || !/^\d{4}-\d{2}-\d{2}/.test(dateStr)) return null;
    const [y, m, d] = dateStr.slice(0, 10).split("-").map(Number);
    return Date.UTC(y, m - 1, d);
  }

  function formatChartMonthLabel(ym, idx, singleYear) {
    const [y, m] = ym.split("-");
    const name = MONTH_NAMES[Number(m) - 1] || m;
    if (singleYear) return name;
    if (idx === 0 || m === "01") return `${name} ${y.slice(2)}`;
    return name;
  }

  function formatTooltipMonth(ym) {
    const [y, m] = ym.split("-");
    const name = MONTH_NAMES[Number(m) - 1] || m;
    return `${name} ${y}`;
  }

  function expandMonthRange(startYm, endYm) {
    const [sy, sm] = startYm.split("-").map(Number);
    const [ey, em] = endYm.split("-").map(Number);
    if (!sy || !sm || !ey || !em) return [];
    const list = [];
    let y = sy;
    let m = sm;
    let guard = 0;
    while ((y < ey || (y === ey && m <= em)) && guard < 240) {
      list.push(`${y}-${String(m).padStart(2, "0")}`);
      m += 1;
      if (m > 12) {
        m = 1;
        y += 1;
      }
      guard += 1;
    }
    return list;
  }

  function computeProratedInkByMonth(allCartridgeEvents, cartridges, monthsList) {
    const inkByMonth = new Map(monthsList.map((m) => [m, 0]));
    if (!monthsList.length || !Array.isArray(allCartridgeEvents) || !allCartridgeEvents.length) {
      return inkByMonth;
    }

    const monthBounds = monthsList.map((ym) => {
      const [y, m] = ym.split("-").map(Number);
      return {
        ym,
        startMs: Date.UTC(y, m - 1, 1),
        endExclMs: Date.UTC(y, m, 1),
      };
    });

    const cartridgeByChannel = new Map((cartridges || []).map((c) => [c.channel, c]));
    const byChannel = new Map();

    for (const ev of allCartridgeEvents) {
      const ch = ev.channel;
      const dateStr = ev.timestamp ? String(ev.timestamp).slice(0, 10) : "";
      if (!ch || !/^\d{4}-\d{2}-\d{2}$/.test(dateStr)) continue;
      if (!byChannel.has(ch)) byChannel.set(ch, []);
      byChannel.get(ch).push({
        id: Number(ev.id || 0),
        dateStr,
        cost: Number(ev.ink_cost || 0),
      });
    }

    const todayMs = parseUtcDayMs(todayIso());
    const todayExclMs = todayMs + DAY_MS;

    function distribute(cost, startMs, endExclMs, fallbackDateStr) {
      if (cost <= 0 || startMs === null || endExclMs === null) return;
      const totalDays = Math.round((endExclMs - startMs) / DAY_MS);
      if (totalDays <= 0) {
        const ym = fallbackDateStr.slice(0, 7);
        if (inkByMonth.has(ym)) {
          inkByMonth.set(ym, inkByMonth.get(ym) + cost);
        }
        return;
      }
      for (const mb of monthBounds) {
        const overlapStart = Math.max(startMs, mb.startMs);
        const overlapEnd = Math.min(endExclMs, mb.endExclMs);
        if (overlapEnd > overlapStart) {
          const overlapDays = Math.round((overlapEnd - overlapStart) / DAY_MS);
          inkByMonth.set(mb.ym, inkByMonth.get(mb.ym) + cost * (overlapDays / totalDays));
        }
      }
    }

    for (const [channel, swaps] of byChannel.entries()) {
      swaps.sort((a, b) => a.dateStr.localeCompare(b.dateStr) || a.id - b.id);
      for (let i = 0; i < swaps.length; i += 1) {
        const cur = swaps[i];
        const startMs = parseUtcDayMs(cur.dateStr);
        if (i < swaps.length - 1) {
          const next = swaps[i + 1];
          const endExclMs = parseUtcDayMs(next.dateStr);
          distribute(cur.cost, startMs, endExclMs, cur.dateStr);
        } else {
          const cart = cartridgeByChannel.get(channel);
          const rawLevel = cart?.level;
          const hasLevel =
            rawLevel !== null && rawLevel !== undefined && !Number.isNaN(Number(rawLevel));
          const consumedFraction = hasLevel
            ? Math.max(0, Math.min(100, 100 - Number(rawLevel))) / 100
            : 1;
          const consumedCost = cur.cost * consumedFraction;
          distribute(consumedCost, startMs, todayExclMs, cur.dateStr);
        }
      }
    }

    return inkByMonth;
  }

  function renderMonthlyChart() {
    const wrap = document.getElementById("monthly-chart-wrap");
    const chartEl = document.getElementById("monthly-chart");
    const estLegend = document.getElementById("legend-est-paper");
    const events = state.allRangeEvents || [];

    const datedPaperByMonth = new Map();
    let estimatedPaperTotal = 0;
    let earliestPaperMonth = "";
    let latestPaperMonth = "";

    for (const ev of events) {
      if (ev.event_type !== "print") continue;
      const ym = ev.timestamp ? String(ev.timestamp).slice(0, 7) : "";
      const validYm = /^\d{4}-\d{2}$/.test(ym);
      const cost = Number(ev.paper_cost || 0);
      if (validYm) {
        datedPaperByMonth.set(ym, (datedPaperByMonth.get(ym) || 0) + cost);
        if (!earliestPaperMonth || ym < earliestPaperMonth) earliestPaperMonth = ym;
        if (!latestPaperMonth || ym > latestPaperMonth) latestPaperMonth = ym;
      }
    }

    const currentYm = todayIso().slice(0, 7);
    const { start_date, end_date } = getActiveDateRange();

    let minMonth = currentYm;
    let maxMonth = currentYm;

    if (
      state.datePreset === "6m" ||
      state.datePreset === "12m" ||
      state.datePreset === "24m" ||
      (state.datePreset === "custom" && (start_date || end_date))
    ) {
      const startYm = start_date && /^\d{4}-\d{2}/.test(start_date) ? start_date.slice(0, 7) : (earliestPaperMonth || currentYm);
      const endYm = end_date && /^\d{4}-\d{2}/.test(end_date) ? end_date.slice(0, 7) : (latestPaperMonth || currentYm);
      minMonth = startYm;
      maxMonth = endYm >= startYm ? endYm : startYm;
    } else {
      let earliestCartMonth = "";
      for (const ev of state.allCartridgeEvents || []) {
        const ym = ev.timestamp ? String(ev.timestamp).slice(0, 7) : "";
        if (/^\d{4}-\d{2}$/.test(ym) && (!earliestCartMonth || ym < earliestCartMonth)) {
          earliestCartMonth = ym;
        }
      }
      const candidatesMin = [earliestPaperMonth, earliestCartMonth].filter(Boolean).sort();
      minMonth = candidatesMin.length ? candidatesMin[0] : currentYm;
      maxMonth = latestPaperMonth && latestPaperMonth > currentYm ? latestPaperMonth : currentYm;
    }

    let months = expandMonthRange(minMonth, maxMonth);
    if (!months.length) months = [currentYm];
    if (months.length > 24) {
      months = months.slice(-24);
    }

    const inkByMonth = computeProratedInkByMonth(
      state.allCartridgeEvents,
      state.data?.cartridges,
      months
    );

    estLegend.hidden = true;
    const bars = months.map((m) => {
      const ink = inkByMonth.get(m) || 0;
      const paper = datedPaperByMonth.get(m) || 0;
      const estPaper = 0;
      const total = ink + paper;
      return { month: m, ink, paper, estPaper, total };
    });

    const proratedInkTotal = bars.reduce((s, b) => s + b.ink, 0);
    const maxTotal = Math.max(...bars.map((b) => b.total), 0);
    if (maxTotal <= 0) {
      wrap.hidden = true;
      chartEl.innerHTML = "";
      return { proratedInkTotal: 0 };
    }

    const singleYear = new Set(months.map((m) => m.slice(0, 4))).size === 1;
    const maxBarPx = 90;

    chartEl.innerHTML = bars
      .map((b, idx) => {
        const inkPx = b.ink > 0 ? Math.max(2, Math.round((b.ink / maxTotal) * maxBarPx)) : 0;
        const paperPx = b.paper > 0 ? Math.max(2, Math.round((b.paper / maxTotal) * maxBarPx)) : 0;
        const estPx = b.estPaper > 0 ? Math.max(2, Math.round((b.estPaper / maxTotal) * maxBarPx)) : 0;

        const monthLabelFull = formatTooltipMonth(b.month);
        const tooltip = b.estPaper > 0
          ? `${monthLabelFull} · Ink (prorated): ${formatMoney(b.ink)} · Paper: ${formatMoney(b.paper)} (+${formatMoney(b.estPaper)} est.) · Total: ${formatMoney(b.total)}`
          : `${monthLabelFull} · Ink (prorated): ${formatMoney(b.ink)} · Paper: ${formatMoney(b.paper)} · Total: ${formatMoney(b.total)}`;

        return `
          <div class="month-col" title="${escapeHtml(tooltip)}">
            <div class="month-bar-area">
              <div class="month-bar-stack">
                ${inkPx > 0 ? `<div class="bar-seg bar-seg-ink" style="height: ${inkPx}px;"></div>` : ""}
                ${paperPx > 0 ? `<div class="bar-seg bar-seg-paper" style="height: ${paperPx}px;"></div>` : ""}
                ${estPx > 0 ? `<div class="bar-seg bar-seg-est" style="height: ${estPx}px;"></div>` : ""}
              </div>
            </div>
            <span class="month-label num">${escapeHtml(formatChartMonthLabel(b.month, idx, singleYear))}</span>
          </div>
        `;
      })
      .join("");

    wrap.hidden = false;
    return { proratedInkTotal };
  }

  function renderSpendOverview() {
    const events = state.allRangeEvents || [];
    let exactInkSpend = 0;
    let paperSpend = 0;
    let printsCount = 0;

    for (const ev of events) {
      if (ev.event_type === "cartridge_change") {
        exactInkSpend += Number(ev.ink_cost || 0);
      } else if (ev.event_type === "print") {
        paperSpend += Number(ev.paper_cost || 0);
        printsCount += Number(ev.sheets || ev.pages_delta || 1);
      }
    }

    const chartSummary = renderMonthlyChart();
    const isAllTime = state.datePreset === "all";
    const inkSpend = isAllTime ? exactInkSpend : chartSummary.proratedInkTotal;

    const inkMetricEl = document.getElementById("spend-ink-metric");
    inkMetricEl.title = isAllTime
      ? "Cumulative spend on cartridge replacements"
      : "Prorated ink cost across active tank lifespans in this period";

    const totalSpend = inkSpend + paperSpend;
    const avgPerPrint = printsCount > 0 ? formatMoney(totalSpend / printsCount) : "—";

    document.getElementById("spend-total").textContent = formatMoney(totalSpend);
    document.getElementById("spend-ink").textContent = formatMoney(inkSpend);
    document.getElementById("spend-paper").textContent = formatMoney(paperSpend);
    document.getElementById("spend-prints").textContent = String(printsCount);
    document.getElementById("spend-avg-print").textContent = avgPerPrint;
    document.getElementById("cost-summary-line").textContent =
      `Ink: ${formatMoney(inkSpend)} · Paper: ${formatMoney(paperSpend)} · Total: ${formatMoney(totalSpend)}`;

    const rawSince = state.data?.settings?.tracking_started_at;
    const since = rawSince ? String(rawSince).slice(0, 10) : todayIso();
    document.getElementById("spend-data-note").textContent =
      isAllTime
        ? `Live tracking since ${since} · All Time includes historical baseline entries`
        : `Live tracking since ${since} · Showing recorded activity for the selected period`;
  }

  function renderCostSummary() {
    renderSpendOverview();
  }

  function getSortedEvents() {
    const list = [...state.events];
    const { sortField, sortDir } = state;
    const dir = sortDir === "asc" ? 1 : -1;

    list.sort((a, b) => {
      let va = a[sortField];
      let vb = b[sortField];

      if (sortField === "ink_cost" || sortField === "paper_cost" || sortField === "total_cost" || sortField === "ink_delta_pct") {
        va = Number(va ?? 0);
        vb = Number(vb ?? 0);
        return (va - vb) * dir;
      }
      if (sortField === "sheets") {
        va = Number(a.sheets || a.pages_delta || 0);
        vb = Number(b.sheets || b.pages_delta || 0);
        return (va - vb) * dir;
      }
      if (sortField === "timestamp") {
        const ta = new Date(va || 0).getTime();
        const tb = new Date(vb || 0).getTime();
        return (ta - tb) * dir;
      }
      va = String(va ?? "").toLowerCase();
      vb = String(vb ?? "").toLowerCase();
      return va.localeCompare(vb) * dir;
    });
    return list;
  }

  function formatEventTypeLabel(eventType) {
    if (eventType === "print") return "Print";
    if (eventType === "print_sync") return "Print Sync";
    if (eventType === "cartridge_change") return "Cartridge";
    if (eventType === "maintenance") return "Cleaning Cycle";
    return eventType || "Event";
  }

  function renderPaperOptionsHtml(selectedId = null) {
    const papers = state.data?.papers || [];
    return papers
      .map((p) => {
        const label = `${escapeHtml(p.paper_type)} — ${escapeHtml(p.paper_size)} (${escapeHtml(formatMoney(p.price_per_sheet))})`;
        const selected = selectedId !== null && Number(selectedId) === Number(p.id) ? "selected" : "";
        return `<option value="${Number(p.id)}" ${selected}>${label}</option>`;
      })
      .join("");
  }

  function formatSizeBreakdown(bySizeMap) {
    if (!bySizeMap || !bySizeMap.size) return "";
    const stdRank = new Map(STANDARD_PAPER_SIZES.map((s, i) => [s.toLowerCase(), i]));
    const entries = Array.from(bySizeMap.entries()).sort((a, b) => {
      const ra = stdRank.has(a[0].toLowerCase()) ? stdRank.get(a[0].toLowerCase()) : 99;
      const rb = stdRank.has(b[0].toLowerCase()) ? stdRank.get(b[0].toLowerCase()) : 99;
      if (ra !== rb) return ra - rb;
      return a[0].localeCompare(b[0]);
    });
    return entries.map(([size, qty]) => `${qty} ${escapeHtml(size)}`).join(" · ");
  }

  function isNozzleCheckEvent(ev) {
    return Boolean(ev?.details?.nozzle_check);
  }

  function renderAllSummary(thead, tbody) {
    thead.innerHTML = `
      <tr>
        <th>Item</th>
        <th class="num-col">Count</th>
        <th class="num-col">Total Cost</th>
      </tr>
    `;

    const events = state.events || [];
    if (!events.length) {
      tbody.innerHTML = `<tr><td colspan="3" class="empty-cell">No activity logged yet.</td></tr>`;
      return;
    }

    const rowsHtml = [];
    const cartridges = state.data?.cartridges || [];
    const cartridgesByChannel = new Map(cartridges.map((c) => [c.channel, c]));

    // Group 1: Ink Cartridges (by color)
    const cartEvents = events.filter((ev) => ev.event_type === "cartridge_change");
    if (cartEvents.length) {
      const aggByChannel = new Map();
      for (const ev of cartEvents) {
        const ch = ev.channel || "Unknown";
        if (!aggByChannel.has(ch)) {
          aggByChannel.set(ch, { count: 0, totalCost: 0, lastDate: "" });
        }
        const agg = aggByChannel.get(ch);
        agg.count += 1;
        agg.totalCost += Number(ev.ink_cost || 0);
        const dateStr = ev.timestamp ? String(ev.timestamp).slice(0, 10) : "";
        if (dateStr && (!agg.lastDate || dateStr > agg.lastDate)) {
          agg.lastDate = dateStr;
        }
      }

      const orderedChannels = [
        ...cartridges.map((c) => c.channel).filter((ch) => aggByChannel.has(ch)),
        ...Array.from(aggByChannel.keys()).filter((ch) => !cartridgesByChannel.has(ch)),
      ];

      const totalTanks = cartEvents.length;
      const totalCartCost = cartEvents.reduce((s, ev) => s + Number(ev.ink_cost || 0), 0);

      rowsHtml.push(`
        <tr class="summary-group-row">
          <td>Cartridges by Color</td>
          <td class="num-col num">${totalTanks} tank${totalTanks === 1 ? "" : "s"}</td>
          <td class="num-col num">${escapeHtml(formatMoney(totalCartCost))}</td>
        </tr>
      `);

      for (const ch of orderedChannels) {
        const agg = aggByChannel.get(ch);
        const cart = cartridgesByChannel.get(ch);
        const color = safeColor(cart?.color_hex);
        const label = cart ? `${escapeHtml(ch)} — ${escapeHtml(cart.name)}` : escapeHtml(ch);
        const sub = agg.lastDate
          ? `<span class="details-sub num">Last changed ${escapeHtml(agg.lastDate)}</span>`
          : "";
        rowsHtml.push(`
          <tr>
            <td>
              <span class="channel-pill">
                <span class="channel-swatch" style="background-color: ${color};"></span>
                ${label}
              </span>
              ${sub}
            </td>
            <td class="num-col num">${agg.count} tank${agg.count === 1 ? "" : "s"}</td>
            <td class="num-col num"><strong>${escapeHtml(formatMoney(agg.totalCost))}</strong></td>
          </tr>
        `);
      }
    }

    // Group 2: Papers (by paper type)
    const printEvents = events.filter((ev) => ev.event_type === "print");
    if (printEvents.length) {
      const UNASSIGNED_KEY = "__unassigned__";
      const paperAgg = new Map();
      let totalPrintSheets = 0;
      let totalPaperCost = 0;

      for (const ev of printEvents) {
        const key = ev.paper_type ? ev.paper_type : UNASSIGNED_KEY;
        const sheets = Number(ev.sheets || ev.pages_delta || 1);
        const cost = Number(ev.paper_cost || 0);
        totalPrintSheets += sheets;
        totalPaperCost += cost;

        if (!paperAgg.has(key)) {
          paperAgg.set(key, {
            paperType: ev.paper_type || "Unassigned paper",
            isUnassigned: !ev.paper_type,
            sheets: 0,
            totalCost: 0,
            bySize: new Map(),
          });
        }
        const agg = paperAgg.get(key);
        agg.sheets += sheets;
        agg.totalCost += cost;
        if (ev.paper_size) {
          agg.bySize.set(ev.paper_size, (agg.bySize.get(ev.paper_size) || 0) + sheets);
        }
      }

      const catalogOrder = getGroupedPapers(state.data?.papers || []).map((g) => g.paper_type);
      const orderedKeys = [
        ...catalogOrder.filter((k) => paperAgg.has(k)),
        ...Array.from(paperAgg.keys()).filter((k) => k !== UNASSIGNED_KEY && !catalogOrder.includes(k)),
        ...(paperAgg.has(UNASSIGNED_KEY) ? [UNASSIGNED_KEY] : []),
      ];

      rowsHtml.push(`
        <tr class="summary-group-row">
          <td>Papers by Type</td>
          <td class="num-col num">${totalPrintSheets} sheet${totalPrintSheets === 1 ? "" : "s"}</td>
          <td class="num-col num">${escapeHtml(formatMoney(totalPaperCost))}</td>
        </tr>
      `);

      for (const key of orderedKeys) {
        const agg = paperAgg.get(key);
        const sizeText = formatSizeBreakdown(agg.bySize);
        const sub = sizeText ? `<span class="details-sub num">${sizeText}</span>` : "";
        const itemLabel = agg.isUnassigned
          ? `<span class="muted-cost">Unassigned paper</span>`
          : `<span>${escapeHtml(agg.paperType)}</span>`;
        rowsHtml.push(`
          <tr>
            <td>${itemLabel}${sub}</td>
            <td class="num-col num">${agg.sheets} sheet${agg.sheets === 1 ? "" : "s"}</td>
            <td class="num-col num"><strong>${escapeHtml(formatMoney(agg.totalCost))}</strong></td>
          </tr>
        `);
      }
    }

    // Group 3: Cleaning Cycles & Nozzle Checks (only if maintenance events exist)
    const maintEvents = events.filter((ev) => ev.event_type === "maintenance");
    const cleaningEvents = maintEvents.filter((ev) => !isNozzleCheckEvent(ev));
    const nozzleEvents = maintEvents.filter((ev) => isNozzleCheckEvent(ev));

    if (cleaningEvents.length) {
      const maintCount = cleaningEvents.length;
      const maintInkPct = cleaningEvents.reduce(
        (s, ev) => s + Math.abs(Number(ev.ink_delta_pct || 0)),
        0
      );
      const maintCost = cleaningEvents.reduce(
        (s, ev) => s + Number(ev.total_cost ?? ev.ink_cost ?? 0),
        0
      );
      const countText = maintInkPct > 0
        ? `${maintCount} cycle${maintCount === 1 ? "" : "s"} · -${maintInkPct}% ink`
        : `${maintCount} cycle${maintCount === 1 ? "" : "s"}`;

      rowsHtml.push(`
        <tr class="summary-maint-row">
          <td>Cleaning Cycles</td>
          <td class="num-col num">${escapeHtml(countText)}</td>
          <td class="num-col num"><span class="muted-cost">est. ${escapeHtml(formatMoney(maintCost))}</span></td>
        </tr>
      `);
    }

    if (nozzleEvents.length) {
      const nozzleCount = nozzleEvents.length;
      rowsHtml.push(`
        <tr class="summary-maint-row">
          <td>Nozzle Checks</td>
          <td class="num-col num">${nozzleCount} check${nozzleCount === 1 ? "" : "s"}</td>
          <td class="num-col num"><span class="muted-cost">—</span></td>
        </tr>
      `);
    }

    tbody.innerHTML = rowsHtml.length
      ? rowsHtml.join("")
      : `<tr><td colspan="3" class="empty-cell">No activity logged yet.</td></tr>`;
  }

  function renderPrintsCounterBanner() {
    const banner = document.getElementById("prints-counter-banner");
    const snapshot = state.data?.latest_snapshot;
    const pages = snapshot?.page_count;

    if (state.filter !== "print" || pages === null || pages === undefined) {
      banner.hidden = true;
      banner.textContent = "";
      return;
    }

    const counters = snapshot?.counters;
    banner.textContent =
      counters?.large_pages != null && counters?.small_pages != null
        ? `Printer counter: ${pages} pages (${counters.large_pages} Large · ${counters.small_pages} Small)`
        : `Printer counter: ${pages} pages`;
    banner.hidden = false;
  }

  function renderEvents() {
    const thead = document.getElementById("events-thead");
    const tbody = document.getElementById("events-tbody");
    const activeFilter = state.filter || "";

    renderPrintsCounterBanner();

    if (!activeFilter) {
      renderAllSummary(thead, tbody);
      return;
    }

    const columns = EVENT_COLUMNS[activeFilter] || EVENT_COLUMNS.print;
    const events = getSortedEvents();

    thead.innerHTML = `
      <tr>
        ${columns
          .map((col) => {
            const classes = ["is-sortable"];
            if (col.num) classes.push("num-col");
            if (col.sort === state.sortField) {
              classes.push(state.sortDir === "asc" ? "is-sorted-asc" : "is-sorted-desc");
            }
            const titleAttr = col.title ? ` title="${escapeHtml(col.title)}"` : "";
            return `<th data-sort="${escapeHtml(col.sort)}" class="${classes.join(" ")}"${titleAttr}>${escapeHtml(col.label)} <span class="sort-ind"></span></th>`;
          })
          .join("")}
      </tr>
    `;

    if (!events.length) {
      tbody.innerHTML = `<tr><td colspan="${columns.length}" class="empty-cell">No activity logged yet.</td></tr>`;
      return;
    }

    const paperOptions = renderPaperOptionsHtml();
    const cartridgesByChannel = new Map(
      (state.data?.cartridges || []).map((c) => [c.channel, c])
    );

    tbody.innerHTML = events
      .map((ev) => {
        const dateCell = `<td class="num" style="white-space: nowrap;">${escapeHtml(formatTimestamp(ev.timestamp))}</td>`;
        const deleteBtnHtml = `<button type="button" class="btn btn-ghost btn-xs delete-event-btn" data-event-id="${Number(ev.id)}" data-event-label="print entry" title="Delete print entry" aria-label="Delete print entry">&times;</button>`;

        if (activeFilter === "print") {
          const notesLine = ev.notes
            ? `<span class="details-sub">${escapeHtml(ev.notes)}</span>`
            : "";
          let paperCell = "—";
          if (!ev.paper_type) {
            paperCell = `
              <select class="inline-paper-select" data-event-id="${Number(ev.id)}" aria-label="Assign paper">
                <option value="">Assign paper…</option>
                ${paperOptions}
              </select>
            `;
          } else {
            const sizePart = ev.paper_size ? ` — ${escapeHtml(ev.paper_size)}` : "";
            paperCell = `${escapeHtml(ev.paper_type)}${sizePart}`;
          }
          const sheetsVal = ev.sheets || ev.pages_delta || "—";
          return `
            <tr>
              ${dateCell}
              <td><span>${escapeHtml(ev.summary || "—")}</span>${notesLine}</td>
              <td>${paperCell}</td>
              <td class="num-col num">${escapeHtml(sheetsVal)}</td>
              <td class="num-col num"><span class="total-cell-wrap"><strong>${escapeHtml(formatMoney(ev.paper_cost))}</strong>${deleteBtnHtml}</span></td>
            </tr>
          `;
        }

        if (activeFilter === "cartridge_change") {
          const ch = ev.channel || "—";
          const cart = cartridgesByChannel.get(ch);
          const color = safeColor(cart?.color_hex);
          const tankHtml = cart
            ? `<span class="channel-pill"><span class="channel-swatch" style="background-color: ${color};"></span>${escapeHtml(ch)}</span><span class="tank-name-sub">${escapeHtml(cart.name)}</span>`
            : escapeHtml(ch);
          const notesLine = ev.notes && ev.notes !== ev.summary
            ? `<span class="details-sub">${escapeHtml(ev.notes)}</span>`
            : "";
          const installedDateCell = `<td class="num" style="white-space: nowrap;" title="Date this cartridge was installed (includes both active and past tanks)">${escapeHtml(formatTimestamp(ev.timestamp))}</td>`;
          return `
            <tr>
              ${installedDateCell}
              <td>${tankHtml}</td>
              <td><span>${escapeHtml(ev.summary || "—")}</span>${notesLine}</td>
              <td class="num-col num"><strong>${escapeHtml(formatMoney(ev.ink_cost))}</strong></td>
            </tr>
          `;
        }

        if (activeFilter === "maintenance") {
          const notesLine = ev.notes && ev.notes !== ev.summary
            ? `<span class="details-sub">${escapeHtml(ev.notes)}</span>`
            : "";
          if (isNozzleCheckEvent(ev)) {
            const nozzleDeleteBtnHtml = `<button type="button" class="btn btn-ghost btn-xs delete-event-btn" data-event-id="${Number(ev.id)}" data-event-label="Nozzle Check entry" title="Delete Nozzle Check entry" aria-label="Delete Nozzle Check entry">&times;</button>`;
            return `
              <tr>
                ${dateCell}
                <td><span>${escapeHtml(ev.summary || "—")}</span>${notesLine}</td>
                <td class="num-col num">—</td>
                <td class="num-col num"><span class="total-cell-wrap"><span class="muted-cost">—</span>${nozzleDeleteBtnHtml}</span></td>
              </tr>
            `;
          }
          const inkPct = ev.ink_delta_pct !== null && ev.ink_delta_pct !== undefined
            ? `-${Math.abs(Number(ev.ink_delta_pct))}%`
            : "—";
          return `
            <tr>
              ${dateCell}
              <td><span>${escapeHtml(ev.summary || "—")}</span>${notesLine}</td>
              <td class="num-col num">${escapeHtml(inkPct)}</td>
              <td class="num-col num"><span class="muted-cost">${escapeHtml(formatMoney(ev.ink_cost))}</span></td>
            </tr>
          `;
        }

        return "";
      })
      .join("");
  }

  function syncReminderDaysInputState() {
    const enabled = document.getElementById("setting-reminder-enabled").checked;
    document.getElementById("setting-reminder-days").disabled = !enabled;
    document.getElementById("reminder-days-wrap").classList.toggle("is-disabled", !enabled);
  }

  function renderSettingsForm() {
    const settings = state.data?.settings || {};
    document.getElementById("setting-ip").value = settings.printer_ip || "";
    document.getElementById("setting-currency").value = settings.currency || "€";
    const localeEl = document.getElementById("setting-locale");
    if (localeEl) {
      localeEl.value = settings.locale || "auto";
    }
    document.getElementById("setting-default-price").value =
      settings.default_ink_price !== null && settings.default_ink_price !== undefined
        ? formatInputDecimal(settings.default_ink_price)
        : formatInputDecimal(20);
    document.getElementById("setting-reminder-enabled").checked = Boolean(
      settings.idle_reminder_enabled
    );
    const reminderDays =
      settings.idle_reminder_days !== null &&
      settings.idle_reminder_days !== undefined &&
      !Number.isNaN(Number(settings.idle_reminder_days))
        ? Number(settings.idle_reminder_days)
        : 7;
    document.getElementById("setting-reminder-days").value = String(reminderDays);
    syncReminderDaysInputState();
  }

  function renderCartridgesTable() {
    const tbody = document.getElementById("cartridges-tbody");
    const cartridges = state.data?.cartridges || [];
    if (!cartridges.length) {
      tbody.innerHTML = `<tr><td colspan="5" class="empty-cell">No cartridges configured.</td></tr>`;
      return;
    }

    tbody.innerHTML = cartridges
      .map((cart) => {
        const ch = escapeHtml(cart.channel);
        const color = safeColor(cart.color_hex);
        const price = cart.unit_price !== null && cart.unit_price !== undefined
          ? formatInputDecimal(cart.unit_price)
          : formatInputDecimal(0);
        const lastChanged = escapeHtml(cart.last_changed || "");
        return `
          <tr data-channel="${ch}">
            <td>
              <span class="channel-pill">
                <span class="channel-swatch" style="background-color: ${color};"></span>
                ${ch}
              </span>
            </td>
            <td>${escapeHtml(cart.name)}</td>
            <td>
              <input
                type="text"
                inputmode="decimal"
                class="table-input num-input cart-price-input"
                value="${escapeHtml(price)}"
                aria-label="${ch} unit price"
              >
            </td>
            <td>
              <input
                type="date"
                class="table-input cart-date-input num"
                value="${lastChanged}"
                aria-label="${ch} last changed date"
              >
            </td>
            <td class="actions-col">
              <button type="button" class="btn btn-secondary btn-xs history-btn" data-channel="${ch}">History</button>
            </td>
          </tr>
        `;
      })
      .join("");
  }

  function getOrderedPaperSizes(papers) {
    const seen = new Map();
    for (const p of papers) {
      const sz = (p.paper_size || "").trim();
      if (!sz) continue;
      const key = sz.toLowerCase();
      if (!seen.has(key)) seen.set(key, sz);
    }
    if (!seen.size) return [...STANDARD_PAPER_SIZES];

    const ordered = [];
    for (const std of STANDARD_PAPER_SIZES) {
      const key = std.toLowerCase();
      if (seen.has(key)) {
        ordered.push(seen.get(key));
        seen.delete(key);
      }
    }
    const extras = Array.from(seen.values()).sort((a, b) => a.localeCompare(b));
    return [...ordered, ...extras];
  }

  function getGroupedPapers(papers) {
    const groupsMap = new Map();
    let orderIdx = 0;
    for (const p of papers) {
      const type = p.paper_type || "Unnamed Paper";
      if (!groupsMap.has(type)) {
        groupsMap.set(type, {
          paper_type: type,
          paper_class: p.paper_class || "matte_fine_art",
          usageSheets: 0,
          orderIdx: orderIdx++,
          rows: [],
          bySize: new Map(),
        });
      }
      const group = groupsMap.get(type);
      group.usageSheets = Math.max(group.usageSheets, Number(p.usage_sheets || 0));
      group.rows.push(p);
      const szKey = (p.paper_size || "").trim().toLowerCase();
      if (szKey) group.bySize.set(szKey, p);
    }

    const groups = Array.from(groupsMap.values());
    groups.sort((a, b) => {
      if (a.paper_type === "Custom Paper (Default)") return -1;
      if (b.paper_type === "Custom Paper (Default)") return 1;

      const aUsed = a.usageSheets > 0;
      const bUsed = b.usageSheets > 0;
      if (aUsed && !bUsed) return -1;
      if (!aUsed && bUsed) return 1;
      if (aUsed && bUsed && a.usageSheets !== b.usageSheets) {
        return b.usageSheets - a.usageSheets;
      }

      const aBuiltin = BUILTIN_CANON_PAPERS.has(a.paper_type);
      const bBuiltin = BUILTIN_CANON_PAPERS.has(b.paper_type);
      if (!aBuiltin && bBuiltin) return -1;
      if (aBuiltin && !bBuiltin) return 1;

      return a.orderIdx - b.orderIdx;
    });

    return groups;
  }

  function renderPapersTable() {
    const thead = document.getElementById("papers-thead");
    const tbody = document.getElementById("papers-tbody");
    const papers = state.data?.papers || [];
    const sizes = getOrderedPaperSizes(papers);
    const groups = getGroupedPapers(papers);

    thead.innerHTML = `
      <tr>
        <th>Paper</th>
        ${sizes.map((sz) => `<th class="num-col">${escapeHtml(sz)}</th>`).join("")}
        <th class="actions-col"></th>
      </tr>
    `;

    if (!groups.length) {
      tbody.innerHTML = `<tr><td colspan="${sizes.length + 2}" class="empty-cell">No paper stocks configured yet.</td></tr>`;
      return;
    }

    tbody.innerHTML = groups
      .map((group) => {
        const sizeCells = sizes
          .map((sz) => {
            const match = group.bySize.get(sz.toLowerCase());
            if (!match) {
              return `<td class="num-col"><span class="muted-dash">—</span></td>`;
            }
            return `<td class="num-col num">${escapeHtml(formatMoney(match.price_per_sheet))}</td>`;
          })
          .join("");

        const usageSub = group.usageSheets > 0
          ? `<span class="details-sub num">${group.usageSheets} sheet${group.usageSheets === 1 ? "" : "s"} printed</span>`
          : "";

        return `
          <tr>
            <td class="paper-name-cell">
              <span>${escapeHtml(group.paper_type)}</span>
              ${usageSub}
            </td>
            ${sizeCells}
            <td class="actions-col">
              <button
                type="button"
                class="btn btn-secondary btn-xs edit-paper-btn"
                data-paper-type="${escapeHtml(group.paper_type)}"
              >Edit</button>
            </td>
          </tr>
        `;
      })
      .join("");
  }

  function appendPaperSizeRow({
    id = "",
    paper_size = "",
    price_per_sheet = "",
    width_mm = "",
    height_mm = "",
  } = {}) {
    const list = document.getElementById("paper-modal-sizes");
    const row = document.createElement("div");
    row.className = "paper-size-row";
    row.dataset.paperId = id ? String(id) : "";
    row.dataset.originalSize = paper_size || "";
    row.dataset.widthMm = width_mm ? String(width_mm) : "";
    row.dataset.heightMm = height_mm ? String(height_mm) : "";

    const priceVal =
      price_per_sheet !== "" && price_per_sheet !== null && price_per_sheet !== undefined
        ? formatInputDecimal(price_per_sheet)
        : "";

    row.innerHTML = `
      <input
        type="text"
        class="paper-modal-size-input"
        list="paper-size-options"
        placeholder="Size (e.g. A4, A3+)"
        value="${escapeHtml(paper_size)}"
        aria-label="Paper size"
        required
      >
      <input
        type="text"
        inputmode="decimal"
        class="paper-modal-price-input num-input"
        placeholder="${escapeHtml(formatInputDecimal(0))}"
        value="${escapeHtml(priceVal)}"
        aria-label="Price per sheet"
        required
      >
      <button
        type="button"
        class="btn btn-danger-ghost btn-xs paper-modal-remove-size"
        aria-label="Remove size"
        title="Remove size"
      >&times;</button>
    `;
    list.appendChild(row);
    return row;
  }

  function openPaperModal(paperType = null) {
    const allPapers = state.data?.papers || [];
    const matchingRows = paperType
      ? allPapers.filter((p) => p.paper_type === paperType)
      : [];

    state.editingPaperType = paperType;
    state.editingPaperRows = matchingRows;

    const isEdit = Boolean(paperType && matchingRows.length);
    document.getElementById("paper-modal-title").textContent = isEdit ? "Edit Paper" : "Add Paper";
    document.getElementById("paper-modal-type").value = isEdit ? paperType : "";

    const classSelect = document.getElementById("paper-modal-class");
    Array.from(classSelect.options).forEach((opt) => {
      if (opt.dataset.custom === "true") opt.remove();
    });
    const paperClass = isEdit ? (matchingRows[0].paper_class || "matte_fine_art") : "matte_fine_art";
    if (!Array.from(classSelect.options).some((opt) => opt.value === paperClass)) {
      const extra = document.createElement("option");
      extra.value = paperClass;
      extra.textContent = paperClass;
      extra.dataset.custom = "true";
      classSelect.appendChild(extra);
    }
    classSelect.value = paperClass;

    document.getElementById("paper-modal-delete-btn").hidden = !isEdit;

    const sizesContainer = document.getElementById("paper-modal-sizes");
    sizesContainer.innerHTML = "";

    if (isEdit) {
      const stdRank = new Map(STANDARD_PAPER_SIZES.map((s, i) => [s.toLowerCase(), i]));
      const sortedRows = [...matchingRows].sort((a, b) => {
        const ra = stdRank.has((a.paper_size || "").toLowerCase())
          ? stdRank.get(a.paper_size.toLowerCase())
          : 99;
        const rb = stdRank.has((b.paper_size || "").toLowerCase())
          ? stdRank.get(b.paper_size.toLowerCase())
          : 99;
        if (ra !== rb) return ra - rb;
        return (a.paper_size || "").localeCompare(b.paper_size || "");
      });
      sortedRows.forEach((r) => appendPaperSizeRow(r));
    } else {
      appendPaperSizeRow({ paper_size: "A4" });
    }

    openModal("paper-modal");
    document.getElementById("paper-modal-type").focus();
  }

  function handleAddPaperSizeRow() {
    const used = new Set(
      Array.from(document.querySelectorAll("#paper-modal-sizes .paper-modal-size-input"))
        .map((inp) => inp.value.trim().toLowerCase())
        .filter(Boolean)
    );
    const nextSize = STANDARD_PAPER_SIZES.find((s) => !used.has(s.toLowerCase())) || "";
    const row = appendPaperSizeRow({ paper_size: nextSize });
    const focusTarget = nextSize
      ? row.querySelector(".paper-modal-price-input")
      : row.querySelector(".paper-modal-size-input");
    focusTarget.focus();
  }

  async function handleSavePaperModal(e) {
    e.preventDefault();
    const paperType = document.getElementById("paper-modal-type").value.trim();
    const paperClass = document.getElementById("paper-modal-class").value;
    const rowEls = Array.from(document.querySelectorAll("#paper-modal-sizes .paper-size-row"));

    if (!paperType) {
      showToast("Please enter a paper name.", "error");
      return;
    }
    if (!rowEls.length) {
      showToast("Please add at least one size and price.", "error");
      return;
    }

    const parsedRows = [];
    const seenSizes = new Set();
    for (const el of rowEls) {
      const size = el.querySelector(".paper-modal-size-input").value.trim();
      const priceRaw = el.querySelector(".paper-modal-price-input").value;
      const price = parseLocaleNumber(priceRaw);
      if (!size || priceRaw === "" || Number.isNaN(price) || price < 0) {
        showToast("Each size row requires a valid size and non-negative price.", "error");
        return;
      }
      const sizeKey = size.toLowerCase();
      if (seenSizes.has(sizeKey)) {
        showToast(`Duplicate size "${size}" for this paper.`, "error");
        return;
      }
      seenSizes.add(sizeKey);

      const existingId = el.dataset.paperId ? Number(el.dataset.paperId) : null;
      const sameSize = existingId && el.dataset.originalSize.trim().toLowerCase() === sizeKey;
      const dims = sameSize
        ? inferDimensions(size, Number(el.dataset.widthMm) || null, Number(el.dataset.heightMm) || null)
        : inferDimensions(size);

      parsedRows.push({
        id: existingId,
        paper_type: paperType,
        paper_size: size,
        paper_class: paperClass,
        price_per_sheet: price,
        width_mm: dims.width_mm,
        height_mm: dims.height_mm,
      });
    }

    const keptIds = new Set(parsedRows.filter((r) => r.id).map((r) => r.id));
    const deletedRows = state.editingPaperRows.filter((r) => !keptIds.has(Number(r.id)));

    const saveBtn = document.getElementById("paper-modal-save-btn");
    setLoading(saveBtn, true);
    try {
      for (const row of parsedRows) {
        const body = {
          paper_type: row.paper_type,
          paper_size: row.paper_size,
          paper_class: row.paper_class,
          price_per_sheet: row.price_per_sheet,
          width_mm: row.width_mm,
          height_mm: row.height_mm,
        };
        if (row.id) {
          await api(`/api/papers/${row.id}`, { method: "PUT", body });
        } else {
          await api("/api/papers", { method: "POST", body });
        }
      }
      for (const del of deletedRows) {
        await api(`/api/papers/${del.id}`, { method: "DELETE" });
      }
      await refreshAll();
      closeAllModals();
      showToast(`Saved ${paperType}.`, "success");
    } catch (err) {
      showToast(err.message || "Failed to save paper.", "error");
    } finally {
      setLoading(saveBtn, false);
    }
  }

  async function handleDeletePaperModal() {
    if (!state.editingPaperType || !state.editingPaperRows.length) return;
    if (!window.confirm(`Delete "${state.editingPaperType}" and all its sizes?`)) {
      return;
    }
    const delBtn = document.getElementById("paper-modal-delete-btn");
    setLoading(delBtn, true);
    try {
      for (const row of state.editingPaperRows) {
        await api(`/api/papers/${row.id}`, { method: "DELETE" });
      }
      const deletedName = state.editingPaperType;
      await refreshAll();
      closeAllModals();
      showToast(`Deleted ${deletedName}.`, "success");
    } catch (err) {
      showToast(err.message || "Failed to delete paper.", "error");
    } finally {
      setLoading(delBtn, false);
    }
  }

  async function loadCartridgeHistory(channel) {
    const tbody = document.getElementById("cartridge-history-tbody");
    const subtitle = document.getElementById("cartridge-history-subtitle");
    tbody.innerHTML = `<tr><td colspan="4" class="empty-cell">Loading history…</td></tr>`;
    subtitle.textContent = "";

    const qs = new URLSearchParams({
      event_type: "cartridge_change",
      channel,
      limit: "200",
    });
    const res = await api(`/api/events?${qs.toString()}`);
    const list = Array.isArray(res?.events) ? res.events : [];
    const totalSpent = list.reduce((sum, ev) => sum + Number(ev.ink_cost || 0), 0);
    subtitle.textContent =
      `${list.length} logged change${list.length === 1 ? "" : "s"} · Total spent: ${formatMoney(totalSpent)}`;

    if (!list.length) {
      tbody.innerHTML = `<tr><td colspan="4" class="empty-cell">No replacement history logged for ${escapeHtml(channel)} yet.</td></tr>`;
      return;
    }

    tbody.innerHTML = list
      .map((ev) => {
        const id = Number(ev.id);
        const dateVal = ev.timestamp ? String(ev.timestamp).slice(0, 10) : "";
        const priceVal = ev.ink_cost !== null && ev.ink_cost !== undefined
          ? Number(ev.ink_cost).toFixed(2)
          : "0.00";
        const noteVal = ev.notes || "";
        return `
          <tr data-event-id="${id}">
            <td>
              <input
                type="date"
                class="table-input history-date-input num"
                value="${escapeHtml(dateVal)}"
                aria-label="Change date"
              >
            </td>
            <td>
              <input
                type="number"
                class="table-input num-input history-price-input"
                step="0.01"
                min="0"
                value="${escapeHtml(priceVal)}"
                aria-label="Price paid"
              >
            </td>
            <td>
              <input
                type="text"
                class="table-input history-note-input"
                value="${escapeHtml(noteVal)}"
                placeholder="e.g. 10-pack @ €185"
                aria-label="Note"
              >
            </td>
            <td class="actions-col">
              <button type="button" class="btn btn-secondary btn-xs history-save-btn">Save</button>
              <button type="button" class="btn btn-danger-ghost btn-xs history-delete-btn" aria-label="Delete entry" title="Delete entry">&times;</button>
            </td>
          </tr>
        `;
      })
      .join("");
  }

  async function openCartridgeHistoryModal(channel) {
    const cart = (state.data?.cartridges || []).find((c) => c.channel === channel);
    state.historyChannel = channel;
    document.getElementById("cartridge-history-title").textContent = cart
      ? `${cart.channel} — ${cart.name} History`
      : `${channel} History`;
    openModal("cartridge-history-modal");
    try {
      await loadCartridgeHistory(channel);
    } catch (err) {
      document.getElementById("cartridge-history-tbody").innerHTML =
        `<tr><td colspan="4" class="empty-cell">Failed to load history.</td></tr>`;
      showToast(err.message || "Failed to load cartridge history.", "error");
    }
  }

  // --- Modals ---

  function openModal(id) {
    const el = document.getElementById(id);
    if (el) el.hidden = false;
  }

  function closeAllModals() {
    document.querySelectorAll(".modal-backdrop").forEach((el) => {
      el.hidden = true;
    });
  }

  function openLogPrintModal() {
    const select = document.getElementById("print-paper");
    select.innerHTML = `<option value="">No paper assigned</option>${renderPaperOptionsHtml()}`;
    document.getElementById("print-summary").value = "";
    document.getElementById("print-date").value = todayIso();
    document.getElementById("print-sheets").value = "1";
    document.getElementById("print-notes").value = "";
    openModal("log-print-modal");
    document.getElementById("print-summary").focus();
  }

  function openSwapModal(channel) {
    const cart = (state.data?.cartridges || []).find((c) => c.channel === channel);
    if (!cart) return;
    document.getElementById("swap-channel").value = cart.channel;
    document.getElementById("swap-desc").textContent =
      `Log replacement for ${cart.channel} (${cart.name}).`;
    document.getElementById("swap-date").value = todayIso();
    document.getElementById("swap-price").value = formatInputDecimal(cart.unit_price ?? 0);
    document.getElementById("swap-pack-price").value = "";
    document.getElementById("swap-pack-count").value = "10";
    const noteEl = document.getElementById("swap-note");
    noteEl.value = "";
    noteEl.dataset.autoFilled = "false";
    openModal("swap-modal");
  }

  function updateSwapMultipackCalc() {
    const packPrice = parseLocaleNumber(document.getElementById("swap-pack-price").value);
    const packCount = Number(document.getElementById("swap-pack-count").value);
    const noteEl = document.getElementById("swap-note");

    if (packPrice > 0 && packCount >= 1) {
      document.getElementById("swap-price").value = formatInputDecimal(packPrice / packCount);
      if (!noteEl.value || noteEl.dataset.autoFilled === "true") {
        noteEl.value = `Multipack: ${getCurrency()}${packPrice} / ${packCount}`;
        noteEl.dataset.autoFilled = "true";
      }
    } else if (noteEl.dataset.autoFilled === "true") {
      noteEl.value = "";
      noteEl.dataset.autoFilled = "false";
    }
  }

  function updateSettingsMultipackCalc() {
    const packTotal = parseLocaleNumber(document.getElementById("setting-pack-total").value);
    const packSize = Number(document.getElementById("setting-pack-size").value);
    if (packTotal > 0 && packSize >= 1) {
      document.getElementById("setting-default-price").value = formatInputDecimal(packTotal / packSize);
    }
  }

  // --- Actions & Event Listeners ---

  function switchTab(tabName) {
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      const active = btn.dataset.tab === tabName;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    document.getElementById("tab-spend").hidden = tabName !== "spend";
    document.getElementById("tab-ink").hidden = tabName !== "ink";
    document.getElementById("tab-settings").hidden = tabName !== "settings";
    document.getElementById("tab-info").hidden = tabName !== "info";
    if (tabName === "info") {
      loadInfo();
    }
  }

  async function handlePollPrinter() {
    const btn = document.getElementById("poll-btn");
    setLoading(btn, true);
    try {
      const res = await api("/api/poll", { method: "POST" });
      if (!res?.ok) {
        showToast(res?.error || "Printer appears sleeping or unreachable.", "error");
        return;
      }
      if (res.state) {
        state.data = res.state;
        renderAll();
      } else {
        await loadState();
      }
      await loadEvents(state.filter, true);
      const pages = res.snapshot?.page_count;
      const newCount = Array.isArray(res.new_events) ? res.new_events.length : 0;
      const pageLabel = pages !== null && pages !== undefined ? `${pages} pages` : "snapshot saved";
      showToast(`Polled printer (${pageLabel}, ${newCount} new event${newCount === 1 ? "" : "s"}).`, "success");
    } catch (err) {
      showToast(err.message || "Unable to reach printer.", "error");
    } finally {
      setLoading(btn, false);
    }
  }

  async function handleDiscover() {
    const btn = document.getElementById("discover-btn");
    setLoading(btn, true);
    try {
      const res = await api("/api/discover", { method: "POST" });
      if (res?.found && res.ip) {
        document.getElementById("setting-ip").value = res.ip;
        const model = res.model ? ` (${res.model})` : "";
        showToast(`Discovered printer at ${res.ip}${model}. Click Save Settings to apply.`, "success");
      } else {
        showToast(res?.error || "No Canon PRO-300 found on the local network.", "error");
      }
    } catch (err) {
      showToast(err.message || "Auto-discover failed.", "error");
    } finally {
      setLoading(btn, false);
    }
  }

  async function saveSettings(applyDefaultToAll) {
    const payload = {
      printer_ip: document.getElementById("setting-ip").value.trim(),
      currency: document.getElementById("setting-currency").value.trim() || "€",
      locale: document.getElementById("setting-locale")?.value || "auto",
      default_ink_price: parseLocaleNumber(document.getElementById("setting-default-price").value) || 0,
      apply_default_to_all: Boolean(applyDefaultToAll),
      idle_reminder_enabled: Boolean(document.getElementById("setting-reminder-enabled").checked),
      idle_reminder_days: parseInt(document.getElementById("setting-reminder-days").value, 10) || 7,
    };
    const btn = document.getElementById(applyDefaultToAll ? "apply-default-price-btn" : "save-settings-btn");
    setLoading(btn, true);
    try {
      await api("/api/settings", { method: "PUT", body: payload });
      await loadState();
      showToast(
        applyDefaultToAll
          ? "Default tank price applied to all 10 cartridges."
          : "Printer settings saved.",
        "success"
      );
    } catch (err) {
      showToast(err.message || "Failed to save settings.", "error");
    } finally {
      setLoading(btn, false);
    }
  }

  async function handleSaveCartridges() {
    const btn = document.getElementById("save-cartridges-btn");
    const rows = Array.from(document.querySelectorAll("#cartridges-tbody tr[data-channel]"));
    const cartridges = rows.map((row) => ({
      channel: row.dataset.channel,
      unit_price: parseLocaleNumber(row.querySelector(".cart-price-input").value) || 0,
      last_changed: row.querySelector(".cart-date-input").value || null,
    }));

    const defaultPriceEl = document.getElementById("setting-default-price");
    const defaultInkPrice = parseLocaleNumber(defaultPriceEl.value) || 0;
    const prevDefault = Number(state.data?.settings?.default_ink_price ?? 0);

    setLoading(btn, true);
    try {
      await api("/api/cartridges", { method: "PUT", body: { cartridges } });
      if (!Number.isNaN(defaultInkPrice) && defaultInkPrice !== prevDefault) {
        await api("/api/settings", {
          method: "PUT",
          body: {
            printer_ip: state.data?.settings?.printer_ip ?? document.getElementById("setting-ip").value.trim(),
            currency: state.data?.settings?.currency ?? (document.getElementById("setting-currency").value.trim() || "€"),
            default_ink_price: defaultInkPrice,
            apply_default_to_all: false,
            idle_reminder_enabled: Boolean(state.data?.settings?.idle_reminder_enabled),
            idle_reminder_days: parseInt(state.data?.settings?.idle_reminder_days, 10) || 7,
          },
        });
      }
      await refreshAll();
      showToast("Cartridge prices & dates updated.", "success");
    } catch (err) {
      showToast(err.message || "Failed to save cartridge settings.", "error");
    } finally {
      setLoading(btn, false);
    }
  }

  async function handleSyncPapers() {
    const btn = document.getElementById("sync-papers-btn");
    setLoading(btn, true);
    try {
      const res = await api("/api/papers/sync", { method: "POST" });
      await refreshAll();
      const added = Number(res?.added ?? res?.added_count ?? res?.new_count ?? 0);
      const checked = Number(res?.checked ?? res?.total_profiles ?? res?.total ?? res?.profiles_checked ?? 0);
      if (res?.message) {
        showToast(res.message, "success");
      } else if (added > 0) {
        showToast(`Added ${added} new paper profile${added === 1 ? "" : "s"} from your PRO-300.`, "success");
      } else if (checked > 0) {
        showToast(`Paper list is up to date (${checked} profiles checked).`, "success");
      } else {
        showToast("Paper list is up to date.", "success");
      }
    } catch (err) {
      showToast(err.message || "Failed to sync paper profiles.", "error");
    } finally {
      setLoading(btn, false);
    }
  }

  async function handleTestNotification() {
    const btn = document.getElementById("test-notification-btn");
    setLoading(btn, true);
    try {
      const res = await api("/api/notifications/test", { method: "POST" });
      if (res?.ok) {
        showToast("Test notification sent — check Windows Notification Center.", "success");
      } else {
        showToast(res?.error || "Could not send test notification.", "error");
      }
    } catch (err) {
      showToast(err.message || "Could not send test notification.", "error");
    } finally {
      setLoading(btn, false);
    }
  }

  async function handleLogNozzleCheck(triggerBtn) {
    setLoading(triggerBtn, true);
    try {
      const res = await api("/api/events/nozzle-check", {
        method: "POST",
        body: {},
      });
      state.dismissedIdleKey = null;
      if (res?.state) {
        state.data = res.state;
        renderAll();
        await loadEvents(state.filter, true);
      } else {
        await refreshAll();
      }
      showToast("Nozzle Check logged — idle timer reset.", "success");
    } catch (err) {
      showToast(err.message || "Failed to log Nozzle Check.", "error");
    } finally {
      setLoading(triggerBtn, false);
    }
  }

  function bindEvents() {
    // Tabs
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    // Idle alert banner
    const idleNozzleBtn = document.getElementById("idle-alert-nozzle-btn");
    idleNozzleBtn.addEventListener("click", () => handleLogNozzleCheck(idleNozzleBtn));
    document.getElementById("idle-alert-settings-btn").addEventListener("click", () => {
      switchTab("settings");
      const reminderInput = document.getElementById("setting-reminder-enabled");
      if (reminderInput) {
        reminderInput.scrollIntoView({ behavior: "smooth", block: "center" });
        reminderInput.focus({ preventScroll: true });
      }
    });
    document.getElementById("idle-alert-dismiss-btn").addEventListener("click", () => {
      state.dismissedIdleKey = getIdleDismissKey(getIdleReminderStatus());
      document.getElementById("idle-alert-banner").hidden = true;
    });

    // Poll
    document.getElementById("poll-btn").addEventListener("click", handlePollPrinter);

    // Date range controls
    document.getElementById("date-range-preset").addEventListener("change", (e) => {
      const preset = e.target.value || "all";
      state.datePreset = preset;
      const customWrap = document.getElementById("custom-date-inputs");
      customWrap.hidden = preset !== "custom";
      if (preset === "custom") {
        const fromEl = document.getElementById("date-from");
        const toEl = document.getElementById("date-to");
        if (!fromEl.value && !toEl.value) {
          fromEl.value = isoDateDaysAgo(29);
          toEl.value = todayIso();
        }
      }
      loadEvents(state.filter, true);
    });

    const handleCustomDateChange = () => {
      if (state.datePreset === "custom") {
        loadEvents(state.filter, true);
      }
    };
    document.getElementById("date-from").addEventListener("change", handleCustomDateChange);
    document.getElementById("date-to").addEventListener("change", handleCustomDateChange);

    // Event filters
    document.getElementById("event-filters").addEventListener("click", (e) => {
      const pill = e.target.closest(".pill");
      if (!pill) return;
      document.querySelectorAll("#event-filters .pill").forEach((p) => p.classList.remove("is-active"));
      pill.classList.add("is-active");
      const nextFilter = pill.dataset.filter || "";
      const validSorts = (EVENT_COLUMNS[nextFilter] || EVENT_COLUMNS[""]).map((c) => c.sort);
      if (!validSorts.includes(state.sortField)) {
        state.sortField = "timestamp";
        state.sortDir = "desc";
      }
      loadEvents(nextFilter);
    });

    // Sortable table headers
    document.getElementById("events-thead").addEventListener("click", (e) => {
      const th = e.target.closest("th.is-sortable");
      if (!th) return;
      const field = th.dataset.sort;
      if (state.sortField === field) {
        state.sortDir = state.sortDir === "asc" ? "desc" : "asc";
      } else {
        state.sortField = field;
        state.sortDir = field === "timestamp" ? "desc" : "asc";
      }
      renderEvents();
    });

    // Inline paper assignment & print deletion in activity table
    const eventsTbody = document.getElementById("events-tbody");
    eventsTbody.addEventListener("change", async (e) => {
      const select = e.target.closest(".inline-paper-select");
      if (!select || !select.value) return;
      const eventId = select.dataset.eventId;
      const paperId = Number(select.value);
      select.disabled = true;
      try {
        await api(`/api/events/${eventId}`, {
          method: "PATCH",
          body: { paper_id: paperId },
        });
        await refreshAll();
        showToast("Paper assigned to print job.", "success");
      } catch (err) {
        select.disabled = false;
        showToast(err.message || "Failed to assign paper.", "error");
      }
    });

    eventsTbody.addEventListener("click", async (e) => {
      const delBtn = e.target.closest(".delete-event-btn");
      if (!delBtn) return;
      const entryLabel = delBtn.dataset.eventLabel || "entry";
      if (!window.confirm(`Delete this ${entryLabel}?`)) return;
      const eventId = delBtn.dataset.eventId;
      delBtn.disabled = true;
      try {
        await api(`/api/events/${eventId}`, { method: "DELETE" });
        await refreshAll();
        showToast(`Deleted ${entryLabel}.`, "success");
      } catch (err) {
        delBtn.disabled = false;
        showToast(err.message || `Failed to delete ${entryLabel}.`, "error");
      }
    });

    // Log Print Modal & 1-click Nozzle Check
    document.getElementById("open-log-print-btn").addEventListener("click", openLogPrintModal);
    const logNozzleBtn = document.getElementById("log-nozzle-check-btn");
    logNozzleBtn.addEventListener("click", () => handleLogNozzleCheck(logNozzleBtn));
    document.getElementById("log-print-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const summary = document.getElementById("print-summary").value.trim();
      const paperVal = document.getElementById("print-paper").value;
      const date = document.getElementById("print-date").value || null;
      const sheets = Number(document.getElementById("print-sheets").value || 1);
      const notes = document.getElementById("print-notes").value.trim();
      try {
        await api("/api/events/manual-print", {
          method: "POST",
          body: {
            summary,
            paper_id: paperVal ? Number(paperVal) : null,
            date,
            sheets,
            notes,
          },
        });
        closeAllModals();
        await refreshAll();
        showToast("Print job logged.", "success");
      } catch (err) {
        showToast(err.message || "Failed to log print job.", "error");
      }
    });

    // Cartridge Swap Modal + Multipack Calculator
    document.getElementById("swap-pack-price").addEventListener("input", updateSwapMultipackCalc);
    document.getElementById("swap-pack-count").addEventListener("input", updateSwapMultipackCalc);
    document.getElementById("swap-note").addEventListener("input", (e) => {
      e.target.dataset.autoFilled = "false";
    });

    document.getElementById("swap-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const channel = document.getElementById("swap-channel").value;
      const date = document.getElementById("swap-date").value;
      const unit_price = parseLocaleNumber(document.getElementById("swap-price").value) || 0;
      const note = document.getElementById("swap-note").value.trim();
      const body = { channel, date, unit_price };
      if (note) body.note = note;
      try {
        await api("/api/events/cartridge-change", {
          method: "POST",
          body,
        });
        closeAllModals();
        await refreshAll();
        showToast(`Recorded ${channel} cartridge swap.`, "success");
      } catch (err) {
        showToast(err.message || "Failed to record cartridge swap.", "error");
      }
    });

    // Swap Plan interactive What-If controls
    document.getElementById("swap-plan-reset-btn").addEventListener("click", () => {
      const rec = state.data?.swap_advisor?.recommended?.selected || [];
      state.swapSelected = new Set(rec);
      renderSwapPlan();
    });
    document.getElementById("swap-presets").addEventListener("click", (e) => {
      const btn = e.target.closest(".swap-preset-btn");
      if (!btn) return;
      const list = (btn.dataset.channels || "").split(",").filter(Boolean);
      state.swapSelected = new Set(list);
      renderSwapPlan();
    });
    document.getElementById("swap-whatif-grid").addEventListener("change", (e) => {
      const cb = e.target.closest(".swap-whatif-cb");
      if (!cb || !(state.swapSelected instanceof Set)) return;
      const ch = cb.dataset.channel;
      if (!ch) return;
      if (cb.checked) state.swapSelected.add(ch);
      else state.swapSelected.delete(ch);
      renderSwapPlan();
    });

    // Modal close buttons / backdrop / Escape
    document.querySelectorAll("[data-close-modal]").forEach((el) => {
      el.addEventListener("click", closeAllModals);
    });
    document.querySelectorAll(".modal-backdrop").forEach((backdrop) => {
      backdrop.addEventListener("click", (e) => {
        if (e.target === backdrop) closeAllModals();
      });
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closeAllModals();
    });

    // Settings tab
    document.getElementById("setting-reminder-enabled").addEventListener("change", syncReminderDaysInputState);
    document.getElementById("test-notification-btn").addEventListener("click", handleTestNotification);
    document.getElementById("setting-pack-total").addEventListener("input", updateSettingsMultipackCalc);
    document.getElementById("setting-pack-size").addEventListener("input", updateSettingsMultipackCalc);
    document.getElementById("discover-btn").addEventListener("click", handleDiscover);
    document.getElementById("apply-default-price-btn").addEventListener("click", () => saveSettings(true));
    document.getElementById("settings-form").addEventListener("submit", (e) => {
      e.preventDefault();
      saveSettings(false);
    });
    document.getElementById("save-cartridges-btn").addEventListener("click", handleSaveCartridges);

    // Cartridge history modal
    document.getElementById("cartridges-tbody").addEventListener("click", (e) => {
      const btn = e.target.closest(".history-btn");
      if (btn) openCartridgeHistoryModal(btn.dataset.channel);
    });

    document.getElementById("cartridge-history-tbody").addEventListener("click", async (e) => {
      const row = e.target.closest("tr[data-event-id]");
      if (!row) return;
      const eventId = row.dataset.eventId;

      if (e.target.closest(".history-save-btn")) {
        const saveBtn = e.target.closest(".history-save-btn");
        const date = row.querySelector(".history-date-input").value;
        const ink_cost = Number(row.querySelector(".history-price-input").value);
        const notes = row.querySelector(".history-note-input").value.trim();

        if (!date || Number.isNaN(ink_cost) || ink_cost < 0) {
          showToast("Please enter a valid date and price.", "error");
          return;
        }
        saveBtn.disabled = true;
        try {
          await api(`/api/events/${eventId}`, {
            method: "PATCH",
            body: {
              date,
              ink_cost,
              notes,
              update_active_tank_price: true,
            },
          });
          await Promise.all([
            loadCartridgeHistory(state.historyChannel),
            refreshAll(),
          ]);
          showToast("Updated cartridge change entry.", "success");
        } catch (err) {
          saveBtn.disabled = false;
          showToast(err.message || "Failed to update history entry.", "error");
        }
      } else if (e.target.closest(".history-delete-btn")) {
        if (!window.confirm("Delete this cartridge change entry?")) return;
        const delBtn = e.target.closest(".history-delete-btn");
        delBtn.disabled = true;
        try {
          await api(`/api/events/${eventId}`, { method: "DELETE" });
          await Promise.all([
            loadCartridgeHistory(state.historyChannel),
            refreshAll(),
          ]);
          showToast("Deleted cartridge change entry.", "success");
        } catch (err) {
          delBtn.disabled = false;
          showToast(err.message || "Failed to delete history entry.", "error");
        }
      }
    });

    document.getElementById("history-add-change-btn").addEventListener("click", () => {
      const ch = state.historyChannel;
      closeAllModals();
      if (ch) openSwapModal(ch);
    });

    // Paper Prices matrix, sync & modal
    document.getElementById("sync-papers-btn").addEventListener("click", handleSyncPapers);
    document.getElementById("papers-tbody").addEventListener("click", (e) => {
      const btn = e.target.closest(".edit-paper-btn");
      if (btn) openPaperModal(btn.dataset.paperType);
    });
    document.getElementById("paper-modal-add-size-btn").addEventListener("click", handleAddPaperSizeRow);
    document.getElementById("paper-modal-sizes").addEventListener("click", (e) => {
      const removeBtn = e.target.closest(".paper-modal-remove-size");
      if (removeBtn) {
        removeBtn.closest(".paper-size-row")?.remove();
      }
    });
    document.getElementById("paper-modal-form").addEventListener("submit", handleSavePaperModal);
    document.getElementById("paper-modal-delete-btn").addEventListener("click", handleDeletePaperModal);
  }

  // --- Init ---

  async function init() {
    bindEvents();
    try {
      await Promise.all([refreshAll(), loadInfo()]);
    } catch (err) {
      showToast(err.message || "Failed to load tracker data.", "error");
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
