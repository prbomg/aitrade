window._uiLockUntil = 0;
document.addEventListener("mousedown", function(e) {
  if (e.target.closest("select, input, button[data-action], [data-toggle-strategy], [data-strategy-detail], .drawer-panel")) {
    window._uiLockUntil = Date.now() + 2500;
  }
}, true);
document.addEventListener("focusin", function(e) {
  if (e.target && (e.target.tagName === "SELECT" || e.target.tagName === "INPUT")) {
    window._uiLockUntil = Date.now() + 5000;
  }
}, true);

const API_BASE = "";
window._priceMap = {};
window._allLogs = [];
window._logFilter = "ALL";
window._soundEnabled = true;
window._prevAPlusCount = 0;
window._prevPosCount = 0;
window._confirmTimers = {};
window._toastTimer = null;
window._mainScrollY = 0;
window._analyticsPeriod = "all";
window._activeWorkspace = "ws-analytics";
window._strategyCatalog = {};
window._mlSampleCounts = {};
window._knownStrategies = [
  "T1_DONCHIAN_TSMOM", "T3_KELTNER_TREND_4H", "B1_SQUEEZE_BREAKOUT", "MR1_EXTREME_FLUSH",
  "R1_ALT_BTC_RESIDUAL_MR", "F1_FUNDING_RESET_FADE", "S2_LIQUIDITY_SWEEP_RECLAIM",
  "B6_EMA_PULLBACK_TREND", "B4_ORB_SESSION_BREAKOUT", "T2_RS_BTC_BREAKOUT", "B7_FUNDING_SQUEEZE_MOMENTUM",
  "C3_ENSEMBLE_VOTE_2OF3", "C2_MTF_COMBO_BREAKOUT", "B5_OI_TREND_EXPANSION",
  "S1_TREND_RETEST", "B2_DONCHIAN_INTRADAY"
];
window._activeStrategySet = new Set([
  "T1_DONCHIAN_TSMOM", "T3_KELTNER_TREND_4H", "B1_SQUEEZE_BREAKOUT", "MR1_EXTREME_FLUSH",
  "R1_ALT_BTC_RESIDUAL_MR", "F1_FUNDING_RESET_FADE", "S2_LIQUIDITY_SWEEP_RECLAIM",
  "B6_EMA_PULLBACK_TREND", "B4_ORB_SESSION_BREAKOUT", "T2_RS_BTC_BREAKOUT", "B7_FUNDING_SQUEEZE_MOMENTUM",
  "C3_ENSEMBLE_VOTE_2OF3", "C2_MTF_COMBO_BREAKOUT", "B5_OI_TREND_EXPANSION",
  "S1_TREND_RETEST"
]);
window._checkpointMs = 0;

function fmtPrice(v) {
  const n = Number(v);
  if (!isFinite(n) || n <= 0) return "—";
  if (n >= 1000) return n.toFixed(2);
  if (n >= 10) return n.toFixed(3);
  if (n >= 1) return n.toFixed(4);
  if (n >= 0.01) return n.toFixed(5);
  return n.toFixed(6);
}

function showToast(msg, isErr) {
  const el = document.getElementById("toast");
  if (!el) return;
  if (window._toastTimer) clearTimeout(window._toastTimer);
  el.style.background = isErr ? "#dc2626" : "#0284c7";
  el.textContent = msg;
  el.style.display = "block";
  window._toastTimer = setTimeout(function() { el.style.display = "none"; window._toastTimer = null; }, 4000);
}

// Единый переиспользуемый AudioContext с активацией по клику (без предупреждений Chrome)
window._audioCtx = null;
window._audioUnlocked = false;
function updateSoundBtn() {
  const el = document.getElementById("btn-sound-toggle");
  if (!el) return;
  if (!window._soundEnabled) { el.textContent = "🔕 Звук: ВЫКЛ"; }
  else if (!window._audioUnlocked) { el.textContent = "🔇 Звук (клик)"; el.title = "Нажмите для активации звука в браузере"; }
  else { el.textContent = "🔔 Звук: ВКЛ"; el.title = "Звуковые оповещения активны"; }
}
function unlockAudioContext() {
  try {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return false;
    if (!window._audioCtx) window._audioCtx = new Ctx();
    if (window._audioCtx.state === "suspended") window._audioCtx.resume().catch(function(){});
    window._audioUnlocked = true;
    updateSoundBtn();
    return true;
  } catch (e) { return false; }
}
function playAlertTone(freq, durationMs) {
  if (!window._soundEnabled || !window._audioUnlocked || !window._audioCtx) return;
  try {
    const ctx = window._audioCtx;
    if (ctx.state === "suspended") return;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.value = freq || 880;
    gain.gain.setValueAtTime(0.08, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + (durationMs || 180) / 1000);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + (durationMs || 180) / 1000);
  } catch (e) {}
}

// Двухшаговое подтверждение опасных действий (Double-Tap Confirm без alert)
function requireDoubleTap(btnEl, key, confirmLabel, actionFn) {
  if (window._confirmTimers[key]) {
    clearTimeout(window._confirmTimers[key].timer);
    btnEl.textContent = window._confirmTimers[key].origText;
    btnEl.classList.remove("btn-armed");
    delete window._confirmTimers[key];
    actionFn();
    return;
  }
  const origText = btnEl.textContent;
  btnEl.textContent = confirmLabel;
  btnEl.classList.add("btn-armed");
  const timer = setTimeout(function() {
    btnEl.textContent = origText;
    btnEl.classList.remove("btn-armed");
    delete window._confirmTimers[key];
  }, 3500);
  window._confirmTimers[key] = {timer: timer, origText: origText};
}

window.addEventListener("unhandledrejection", function(event) { console.error(event.reason); });
function redirectToLogin() {
  const next = encodeURIComponent(window.location.pathname + window.location.search + window.location.hash);
  window.location.replace("/login?next=" + next);
}
async function apiPost(path, data) {
  try {
    const r = await fetch(API_BASE + path, {
      method: "POST",
      credentials: "same-origin",
      headers: {"Content-Type": "application/json", "X-Requested-With": "KAIROS"},
      body: JSON.stringify(data || {})
    });
    if (r.status === 401) {
      redirectToLogin();
      throw new Error("Требуется авторизация");
    }
    const result = await r.json();
    if (!r.ok || result.ok === false) throw new Error(result.retMsg || result.error || "Ошибка выполнения запроса");
    return result;
  } catch (e) {
    showToast("Ошибка связи с сервером: " + e.message, true);
    throw e;
  }
}

// Аккордеон для выдвижных панелей
function toggleDrawer(targetId) {
  const ids = ["drawer-env", "drawer-manual", "drawer-settings", "drawer-logs"];
  const target = document.getElementById(targetId);
  if (!target) return;
  const willOpen = !target.classList.contains("open");
  ids.forEach(function(id) {
    const el = document.getElementById(id);
    if (el) el.classList.remove("open");
  });
  if (willOpen) {
    target.classList.add("open");
    if (targetId === "drawer-manual") updateManualCalculator();
    if (window.scrollY > 140) target.scrollIntoView({behavior: "smooth", block: "nearest"});
  }
}

document.getElementById("btn-toggle-env").addEventListener("click", function(){ toggleDrawer("drawer-env"); });
document.getElementById("btn-close-env").addEventListener("click", function(){ document.getElementById("drawer-env").classList.remove("open"); });
document.getElementById("btn-switch-mainnet").disabled = true;
document.getElementById("btn-switch-mainnet").textContent = "Mainnet отключён до валидации";
document.getElementById("btn-save-env-keys").addEventListener("click", async function(){
  const accEl = document.getElementById("env-key-account");
  const accVal = accEl ? accEl.value : "shared";
  const targetMode = document.getElementById("env-key-target").value;
  const apiKey = document.getElementById("env-api-key").value.trim();
  const apiSecret = document.getElementById("env-api-secret").value.trim();
  if (!apiKey && !apiSecret) { showToast("Введите API Key или API Secret", true); return; }
  const isSub = accVal === "booster" || accVal === "autotrade";
  const payload = isSub
    ? {action:"save_subaccount_keys",account:accVal,target_mode:targetMode,api_key:apiKey,api_secret:apiSecret}
    : {action:"save_keys",target_mode:targetMode,api_key:apiKey,api_secret:apiSecret};
  const r = await apiPost("/api/env_control", payload);
  document.getElementById("env-api-secret").value="";document.getElementById("env-api-key").value="";
  const okMsg = isSub ? ("Ключи субаккаунта " + accVal.toUpperCase() + " сохранены") : "Ключи сохранены";
  showToast(r.ok ? (okMsg + (r.masked_key ? (" (" + r.masked_key + ")") : "")) : r.retMsg,!r.ok);
  refreshState(true);
});
document.getElementById("btn-run-checklist").addEventListener("click", async function(){const accEl=document.getElementById("env-key-account");const r=await apiPost("/api/env_control",{action:"run_checklist",target_mode:document.getElementById("env-key-target").value,account:accEl?accEl.value:"shared"});showToast(r.retMsg || "Проверка завершена",!r.ok);refreshState(true);});
document.getElementById("btn-switch-demo").addEventListener("click", async function(){const r=await apiPost("/api/env_control",{action:"switch_mode",target_mode:"demo"});showToast(r.retMsg || "Demo",!r.ok);refreshState();});

const btnToggleManual = document.getElementById("btn-toggle-manual");
if (btnToggleManual) btnToggleManual.addEventListener("click", function() { toggleDrawer("drawer-manual"); });
const btnCloseManual = document.getElementById("btn-close-manual");
if (btnCloseManual) btnCloseManual.addEventListener("click", function() { document.getElementById("drawer-manual").classList.remove("open"); });
document.getElementById("btn-toggle-drawer").addEventListener("click", function() { toggleDrawer("drawer-settings"); });
document.getElementById("btn-close-drawer").addEventListener("click", function() { document.getElementById("drawer-settings").classList.remove("open"); });
document.getElementById("btn-toggle-logs").addEventListener("click", function() { toggleDrawer("drawer-logs"); });
const btnCloseLogs = document.getElementById("btn-close-logs");
if (btnCloseLogs) btnCloseLogs.addEventListener("click", function() { document.getElementById("drawer-logs").classList.remove("open"); });

const btnOpenSgFromCfg = document.getElementById("btn-open-sg-from-cfg");
if (btnOpenSgFromCfg) btnOpenSgFromCfg.addEventListener("click", function() { toggleDrawer("drawer-settings"); });
const btnOpenEnvFromCfg = document.getElementById("btn-open-env-from-cfg");
if (btnOpenEnvFromCfg) btnOpenEnvFromCfg.addEventListener("click", function() { toggleDrawer("drawer-env"); });

document.getElementById("btn-sound-toggle").addEventListener("click", function() {
  if (window._soundEnabled && !window._audioUnlocked) {
    unlockAudioContext();
    playAlertTone(740, 140);
    showToast("🔔 Звуковые оповещения активированы");
    return;
  }
  window._soundEnabled = !window._soundEnabled;
  if (window._soundEnabled) {
    unlockAudioContext();
    playAlertTone(740, 140);
  }
  updateSoundBtn();
});
updateSoundBtn();

// Фильтрация логов с сохранением позиции скролла
document.getElementById("log-filter-bar").addEventListener("click", function(e) {
  const chip = e.target.closest(".log-chip");
  if (!chip) return;
  document.querySelectorAll(".log-chip").forEach(function(c) { c.classList.remove("active"); });
  chip.classList.add("active");
  window._logFilter = chip.getAttribute("data-filter") || "ALL";
  renderLogs();
});

function renderLogs() {
  const box = document.getElementById("log-box");
  if (!box) return;
  const prevTop = box.scrollTop;
  const flt = window._logFilter || "ALL";
  const filtered = (window._allLogs || []).filter(function(line) {
    if (flt === "TRADE") return line.indexOf("Открыт") !== -1 || line.indexOf("Вход") !== -1 || line.indexOf("Booster") !== -1 || line.indexOf("Закрыт") !== -1;
    if (flt === "GUARD") return line.indexOf("Smart Guard") !== -1 || line.indexOf("Безубыток") !== -1 || line.indexOf("Ratchet") !== -1 || line.indexOf("TP1") !== -1 || line.indexOf("Trailing") !== -1;
    if (flt === "ALERT") return line.indexOf("🛑") !== -1 || line.indexOf("🚨") !== -1 || line.indexOf("ВКЛЮЧЕН") !== -1 || line.indexOf("ВЫКЛЮЧЕН") !== -1 || line.indexOf("Ошибка") !== -1;
    return true;
  });
  const html = filtered.length === 0
    ? "<div style=color:var(--muted)>Нет записей по выбранному фильтру.</div>"
    : filtered.map(function(l) { return "<div>" + escapeHtml(l) + "</div>"; }).join("");
  if (box.innerHTML !== html) {
    box.innerHTML = html;
    box.scrollTop = prevTop;
  }
}

function updateManualCalculator() {
  const symEl = document.getElementById("manual-symbol");
  const typeEl = document.getElementById("manual-type");
  if (!symEl || !typeEl) return;
  const sym = symEl.value || "BTCUSDT";
  const mType = typeEl.value;
  const limEl = document.getElementById("manual-limit-price");
  if (limEl) limEl.disabled = mType !== "Limit";
  const qty = Number((document.getElementById("manual-qty") || {}).value || 0.02);
  const tpPct = Number((document.getElementById("manual-tp-pct") || {}).value || 1.6) / 100.0;
  const slPct = Number((document.getElementById("manual-sl-pct") || {}).value || 0.8) / 100.0;
  const lev = Math.max(1, Number((document.getElementById("cfg-leverage") || {}).value || 3));
  const px = mType === "Limit" ? Number(limEl ? limEl.value : 0) : Number(window._priceMap[sym] || 0);
  const pxEl = document.getElementById("calc-px");
  if (pxEl) pxEl.textContent = px > 0 ? ("$" + fmtPrice(px)) : "—";
  const effNotional = px > 0 ? px * qty : 0;
  const nEl = document.getElementById("calc-notional");
  if (nEl) nEl.textContent = "$" + effNotional.toFixed(2);
  const mEl = document.getElementById("calc-margin");
  if (mEl) mEl.textContent = "$" + (effNotional / lev).toFixed(2);
  const rkEl = document.getElementById("calc-risk");
  if (rkEl) rkEl.textContent = "-$" + (effNotional * (slPct + 0.0054)).toFixed(2);
  const rwEl = document.getElementById("calc-reward");
  if (rwEl) rwEl.textContent = "+$" + (effNotional * tpPct).toFixed(2);
}

// Переключение между 4 горизонтальными рабочими пространствами
function activateTab(tabId) {
  const aliases = {
    "tab-signals": "ws-analytics",
    "tab-ml": "ws-analytics",
    "tab-positions": "ws-execution",
    "tab-booster": "ws-execution",
    "tab-history": "ws-execution",
    "tab-screener": "ws-market",
    "tab-ws": "ws-market",
    "tab-xnews": "ws-market"
  };
  const resolved = aliases[tabId] || tabId || "ws-analytics";
  window._activeWorkspace = resolved;
  document.querySelectorAll(".tab-content").forEach(function(el) { el.classList.remove("active"); });
  document.querySelectorAll(".tab-btn").forEach(function(el) { el.classList.remove("active"); });
  const target = document.getElementById(resolved);
  if (target) target.classList.add("active");
  const btn = document.querySelector(".tab-btn[data-tab=\"" + resolved + "\"]");
  if (btn) btn.classList.add("active");
}

document.getElementById("tabs-bar").addEventListener("click", function(e) {
  const btn = e.target.closest(".tab-btn");
  if (!btn) return;
  const tabId = btn.getAttribute("data-tab");
  if (tabId) activateTab(tabId);
});

const btnOpenPosTab = document.getElementById("btn-open-pos-tab");
if (btnOpenPosTab) {
  btnOpenPosTab.addEventListener("click", function() {
    activateTab("ws-execution");
    const pEl = document.getElementById("positions-tbody");
    if (pEl) pEl.scrollIntoView({behavior: "smooth", block: "center"});
  });
}

// Переключатель среза периода аналитики (За всё время / С релиза / 7д / 24ч / С метки)
function setAnalyticsPeriod(periodKey) {
  const norm = periodKey || "all";
  if (norm === "checkpoint" && !(Number(window._checkpointMs || 0) > 0)) {
    showToast("📍 Сначала поставьте контрольную метку кнопкой «📍 Поставить метку сейчас»", true);
    return;
  }
  window._analyticsPeriod = norm;
  document.querySelectorAll("#period-filter-bar .period-chip").forEach(function(c) {
    c.classList.toggle("active", c.getAttribute("data-period") === norm);
  });
  const sdPSel = document.getElementById("sd-period-select");
  if (sdPSel && sdPSel.value !== norm) sdPSel.value = norm;
  refreshState(true);
  if (window._activeStrategyDetail) fetchStrategyDetail(window._activeStrategyDetail);
}

const pFilterBar = document.getElementById("period-filter-bar");
if (pFilterBar) {
  pFilterBar.addEventListener("click", function(e) {
    const chip = e.target.closest(".period-chip");
    if (!chip) return;
    const p = chip.getAttribute("data-period") || "all";
    setAnalyticsPeriod(p);
  });
}
const sdPeriodSel = document.getElementById("sd-period-select");
if (sdPeriodSel) {
  sdPeriodSel.addEventListener("change", function() {
    setAnalyticsPeriod(this.value || "all");
  });
}
const btnSetCp = document.getElementById("btn-set-checkpoint");
if (btnSetCp) {
  btnSetCp.addEventListener("click", async function() {
    const r = await apiPost("/api/strategy_control", {mode: "set_checkpoint"});
    window._checkpointMs = Date.now();
    showToast("📍 " + (r.retMsg || "Контрольная метка аналитики установлена"));
    setAnalyticsPeriod("checkpoint");
  });
}
const btnClrCp = document.getElementById("btn-clear-checkpoint");
if (btnClrCp) {
  btnClrCp.addEventListener("click", async function() {
    await apiPost("/api/strategy_control", {mode: "clear_checkpoint"});
    window._checkpointMs = 0;
    showToast("📍 Контрольная метка сброшена");
    setAnalyticsPeriod("all");
  });
}

// Переключатель режима Demo Lab прямо из UI
const btnTogDemoLab = document.getElementById("btn-toggle-demo-lab");
if (btnTogDemoLab) {
  btnTogDemoLab.addEventListener("click", async function() {
    const r = await apiPost("/api/strategy_control", {mode: "toggle_demo_lab"});
    showToast("🧪 " + (r.retMsg || "Режим Demo Lab переключён"));
    await refreshState(true);
  });
}

// Управление автопилотами
async function sendStrategyControl(mode) {
  const iv = Number(document.getElementById("autopilot-interval").value || 300);
  const cMaxPos = Number(document.getElementById("core-max-pos").value || 4);
  const cMinProb = Number(document.getElementById("core-min-prob").value || 58);
  const res = await apiPost("/api/strategy_control", {
    mode: mode,
    interval_sec: iv,
    core_max_positions: cMaxPos,
    core_min_prob_pct: cMinProb
  });
  await refreshState(true);
  return res;
}

["core-min-prob", "core-max-pos"].forEach(function(id) {
  const el = document.getElementById(id);
  if (el) {
    el.addEventListener("change", async function() {
      await sendStrategyControl("update_params");
      showToast("💾 Параметры Автотрейдинга Core сохранены");
    });
  }
});

document.getElementById("btn-toggle-booster").addEventListener("click", async function() {
  const r = await sendStrategyControl("toggle_booster");
  playAlertTone(r.booster_enabled ? 880 : 440, 160);
  if (r.retMsg && r.entry_paused) {
    showToast("⚠️ " + r.retMsg, true);
  } else {
    showToast(r.booster_enabled ? "🚀 Автопилот РАЗГОНА ВКЛЮЧЕН!" : "⏸ Автопилот Разгона выключен.");
  }
});

document.getElementById("btn-toggle-core").addEventListener("click", async function() {
  const r = await sendStrategyControl("toggle_core");
  playAlertTone(r.core_enabled ? 880 : 440, 160);
  if (r.retMsg && r.entry_paused) {
    showToast("⚠️ " + r.retMsg, true);
  } else {
    showToast(r.core_enabled ? "🎯 Автотрейдинг CORE ВКЛЮЧЕН!" : "⏸ Автотрейдинг Core выключен.");
  }
});

document.getElementById("btn-enable-both").addEventListener("click", async function() {
  const r = await sendStrategyControl("enable_both");
  playAlertTone(960, 200);
  if (r && r.retMsg && r.entry_paused) {
    showToast("⚠️ " + r.retMsg, true);
  } else {
    showToast("⚡ ОБА автопилота (Разгон + Core) ВКЛЮЧЕНЫ!");
  }
});

document.getElementById("btn-stop-all").addEventListener("click", async function() {
  await sendStrategyControl("stop_all");
  showToast("⏸ ВСЕ автопилоты остановлены.");
});

document.getElementById("btn-stop-all-top").addEventListener("click", async function() {
  if (this.disabled) return;
  await sendStrategyControl("stop_all");
  showToast("⏸ ВСЕ автопилоты остановлены.");
});

// Опасные кнопки с защитой Double-Tap Confirm
document.getElementById("btn-emergency-stop").addEventListener("click", function() {
  const btn = this;
  requireDoubleTap(btn, "emg_stop", "⚠️ ТОЧНО ОСТАНОВИТЬ И ЗАКРЫТЬ ВСЁ? (Нажмите ещё раз)", async function() {
    showToast("🚨 Выполняется аварийная остановка и закрытие всех позиций...", true);
    try {
      const r = await sendStrategyControl("emergency_stop");
      showToast("🚨 " + (r.retMsg || "Аварийный стоп выполнен"), r.status !== "CONFIRMED");
    } catch (e) {
      await refreshState(true);
    }
  });
});

document.getElementById("btn-reset-booster").addEventListener("click", function() {
  const btn = this;
  requireDoubleTap(btn, "rst_booster", "⚠️ Сбросить на $1,000 + снять все лимиты? (Нажмите ещё раз)", async function() {
    await apiPost("/api/booster_config", {reset: true, start_equity: 1000.0, target_equity: 10000.0});
    await refreshState(true);
    showToast("🚀 Разгон перезапущен с $1,000.00! Все стоп-краны и кулдауны очищены.");
  });
});

const btnUnlockLim = document.getElementById("btn-unlock-limits");
if (btnUnlockLim) {
  btnUnlockLim.addEventListener("click", async function() {
    await apiPost("/api/booster_config", {unlock_limits: true});
    await refreshState(true);
    showToast("🔓 Дневной стоп-кран и 60м кулдауны сняты!");
  });
}

const btnTrainMode = document.getElementById("btn-training-mode");
if (btnTrainMode) {
  btnTrainMode.addEventListener("click", async function() {
    const nextState = !window._boosterTrainingMode;
    await apiPost("/api/booster_config", {training_mode: nextState});
    await refreshState(true);
    showToast(nextState ? "🧪 Режим обучения ВКЛЮЧЕН (торговля 24/7 без стоп-крана дня)" : "🛡 Включён стандартный защитный режим");
  });
}

const btnRefXnews = document.getElementById("btn-refresh-xnews");
if (btnRefXnews) {
  btnRefXnews.addEventListener("click", async function() {
    showToast("🐦 Обновление ленты X (Twitter) и новостей...");
    await apiPost("/api/x_news", {});
    await refreshState(true);
    showToast("✅ Радар X/News обновлён");
  });
}
const btnTogXnews = document.getElementById("btn-toggle-xnews");
if (btnTogXnews) {
  btnTogXnews.addEventListener("click", async function() {
    const nextEn = !(window._xNewsEnabled !== false);
    await apiPost("/api/x_news", {enabled: nextEn});
    await refreshState(true);
    showToast(nextEn ? "🐦 Фильтр X/News ВКЛЮЧЕН" : "⏸ Фильтр X/News ВЫКЛЮЧЕН");
  });
}
const btnRunMlCal = document.getElementById("btn-run-ml-cal");
if (btnRunMlCal) {
  btnRunMlCal.addEventListener("click", async function() {
    showToast("🧠 Пересчёт весов стратегий по Closed PnL...");
    await apiPost("/api/ml_calibrate", {});
    await refreshState(true);
    showToast("✅ Калибровка ML завершена");
  });
}
const btnTogMlCal = document.getElementById("btn-toggle-ml-cal");
if (btnTogMlCal) {
  btnTogMlCal.addEventListener("click", async function() {
    const nextEn = !(window._mlCalEnabled !== false);
    await apiPost("/api/ml_calibrate", {enabled: nextEn});
    await refreshState(true);
    showToast(nextEn ? "🧠 Автокалибровка ML ВКЛЮЧЕНА" : "⏸ Автокалибровка ML ВЫКЛЮЧЕНА");
  });
}

function bindCloseAllBtn(btnId, key) {
  const el = document.getElementById(btnId);
  if (!el) return;
  el.addEventListener("click", function() {
    requireDoubleTap(el, key, "⚠️ Подтвердите закрытие ВСЕХ позиций!", async function() {
      showToast("🚨 Закрываем все позиции по рынку...");
      await apiPost("/api/close_all_positions", {});
      await refreshState(true);
      showToast("✅ Все открытые позиции закрыты.");
    });
  });
}
bindCloseAllBtn("btn-close-all", "cls_all_1");
bindCloseAllBtn("btn-close-all-sticky", "cls_all_2");

document.getElementById("btn-cancel-all").addEventListener("click", function() {
  const btn = this;
  requireDoubleTap(btn, "cnl_all", "⚠️ Отменить все ордера? (Нажмите ещё раз)", async function() {
    await apiPost("/api/cancel_all_orders", {});
    await refreshState(true);
    showToast("Запрос отмены отправлен. Проверьте список активных заявок.");
  });
});

document.getElementById("autopilot-interval").addEventListener("change", async function() {
  await sendStrategyControl("update_params");
  showToast("⏱ Интервал сканирования сохранён");
});

document.getElementById("btn-once-booster").addEventListener("click", async function() {
  showToast("🚀 Скан торговых пар + разовый вход Разгона...");
  await apiPost("/api/scan", {trade_booster: true, trade_core: false});
  await refreshState(true);
  showToast("Скан принят в очередь. Ожидайте результат выполнения.");
});

document.getElementById("btn-once-core").addEventListener("click", async function() {
  showToast("🎯 Скан торговых пар + разовый вход Core...");
  await apiPost("/api/scan", {trade_booster: false, trade_core: true});
  await refreshState(true);
  showToast("Скан принят в очередь. Ожидайте результат выполнения.");
});

document.getElementById("btn-scan-only").addEventListener("click", async function() {
  showToast("🔍 Обновляем скан торговых пар и OI Squeeze...");
  await apiPost("/api/scan", {trade_booster: false, trade_core: false});
  await refreshState(true);
  showToast("Скан поставлен в очередь. Таблицы обновятся после выполнения.");
});

document.getElementById("btn-refresh").addEventListener("click", function() {
  refreshState(true);
  if (window._activeStrategyDetail) fetchStrategyDetail(window._activeStrategyDetail);
  showToast("🔄 Данные обновлены");
});

document.getElementById("btn-save-sg").addEventListener("click", async function() {
  await apiPost("/api/smart_guard", {
    enabled: document.getElementById("sg-enabled").value === "1",
    split_tp_enabled: document.getElementById("sg-split").value === "1",
    breakeven_trigger_pct: Number(document.getElementById("sg-be-pct").value || 0.55),
    trailing_step_pct: Number(document.getElementById("sg-trail-pct").value || 0.40),
    max_leverage: Number(document.getElementById("cfg-leverage").value || 3),
    core_max_positions: Number(document.getElementById("core-max-pos").value || 4),
    core_min_prob_pct: Number(document.getElementById("core-min-prob").value || 58),
    btc_guard_enabled: document.getElementById("rg-enabled").value === "1",
    max_same_sector: Number(document.getElementById("rg-max-sector").value || 1),
    max_same_direction_total: Number(document.getElementById("rg-max-dir").value || 2),
    time_stop_enabled: document.getElementById("ts-enabled").value === "1",
    time_stop_minutes: Number(document.getElementById("ts-minutes").value || 45),
    limit_chaser_enabled: document.getElementById("lc-mode").value !== "off",
    limit_chaser_strict: document.getElementById("lc-mode").value === "strict",
    sound_alerts_enabled: window._soundEnabled
  });
  window._prefsHydrated = false;
  await refreshState(true);
  showToast("💾 Параметры защиты сохранены на сервер!");
});

// Обработчик действий только для сопровождения УЖЕ ОТКРЫТЫХ позиций и отмены ордеров (без ручного открытия Лонг/Шорт)
document.body.addEventListener("click", async function(e) {
  const btn = e.target.closest("button[data-action]");
  if (!btn || btn.disabled) return;
  const act = btn.getAttribute("data-action");
  const sym = btn.getAttribute("data-symbol") || "BTCUSDT";
  const side = btn.getAttribute("data-side") || "Buy";
  const size = btn.getAttribute("data-size") || "0.02";
  const avg = Number(btn.getAttribute("data-avg") || 0);
  const mark = Number(btn.getAttribute("data-mark") || avg);
  const tp = Number(btn.getAttribute("data-tp") || 0);
  const sl = Number(btn.getAttribute("data-sl") || 0);
  const idx = Number(btn.getAttribute("data-idx") || 0);
  const oid = btn.getAttribute("data-oid") || "";
  const acc = btn.getAttribute("data-account") || "autotrade";

  showToast("Выполняется " + act + " для " + sym + "...");
  let res = {ok: false};
  if (act === "split_tp") {
    res = await apiPost("/api/pos_split_tp", {symbol: sym, side: side, size: Number(size), avg_price: avg, take_profit: tp, stop_loss: sl, position_idx: idx, account: acc});
  } else if (act === "close_half") {
    res = await apiPost("/api/pos_close_half", {symbol: sym, side: side, size: size, position_idx: idx, account: acc});
  } else if (act === "breakeven") {
    res = await apiPost("/api/pos_breakeven", {symbol: sym, side: side, avg_price: avg, position_idx: idx, account: acc});
  } else if (act === "trailing") {
    res = await apiPost("/api/pos_trailing", {symbol: sym, mark_price: mark, position_idx: idx, account: acc});
  } else if (act === "close_full") {
    res = await apiPost("/api/close_position", {symbol: sym, side: side, size: size, position_idx: idx, account: acc});
  } else if (act === "cancel_ord") {
    res = await apiPost("/api/cancel_order", {symbol: sym, order_id: oid, account: acc});
  } else {
    return;
  }
  await refreshState(true);
  showToast(res.ok ? ((res.status === "PENDING" ? "⏳ Ожидается подтверждение: " : "✅ Выполнено: ") + sym + (res.retMsg ? " — " + res.retMsg : "")) : ("⚠️ " + (res.retMsg || "Отказ Bybit")), !res.ok);
});

// Отрисовка SVG-графика кривой капитала разгона ($1k -> $10k)
function renderEquitySvg(curvePoints, floorUsd, hwmUsd, liveEq) {
  const svg = document.getElementById("booster-svg-chart");
  if (!svg) return;
  const basePts = (curvePoints && curvePoints.length >= 1) ? curvePoints.slice() : [1000];
  const realizedLast = Number(basePts[basePts.length - 1] || 1000);
  const liveVal = liveEq != null ? Number(liveEq) : realizedLast;
  if (Math.abs(liveVal - realizedLast) > 0.005 || basePts.length < 2) {
    basePts.push(liveVal);
  }
  const minVal = Math.min.apply(null, basePts.concat([floorUsd || 920])) * 0.992;
  const maxVal = Math.max.apply(null, basePts.concat([hwmUsd || 1000, (floorUsd || 920) * 1.08])) * 1.008;
  const span = Math.max(1, maxVal - minVal);
  const W = 420, H = 96;
  const toY = function(v) { return Math.round(H - 12 - ((v - minVal) / span) * (H - 24)); };
  const stepX = (W - 20) / Math.max(1, basePts.length - 1);
  const polyPts = basePts.map(function(v, idx) { return Math.round(10 + idx * stepX) + "," + toY(v); }).join(" ");
  const floorY = toY(floorUsd || 920);
  const hwmY = toY(hwmUsd || 1000);
  const lblEl = document.getElementById("chart-min-max-lbl");
  if (lblEl) lblEl.textContent = "Дно: $" + Number(floorUsd || 920).toFixed(0) + " | Реализ.: $" + realizedLast.toFixed(2) + " | Live: $" + liveVal.toFixed(2);
  svg.innerHTML =
    "<line x1=10 y1=" + floorY + " x2=410 y2=" + floorY + " stroke=#ef4444 stroke-dasharray=4,4 stroke-width=1.2 vector-effect=non-scaling-stroke />" +
    "<line x1=10 y1=" + hwmY + " x2=410 y2=" + hwmY + " stroke=#10b981 stroke-dasharray=3,3 stroke-width=1 vector-effect=non-scaling-stroke />" +
    "<polyline fill=none stroke=#38bdf8 stroke-width=2.2 vector-effect=non-scaling-stroke points=\"" + polyPts + "\" />";
}

// Миниатюрный SVG Sparkline для строки стратегии в матрице
function renderMiniSparklineSvg(points) {
  const pts = (points && points.length >= 2) ? points : [1000, 1000];
  const minV = Math.min.apply(null, pts.concat([1000]));
  const maxV = Math.max.apply(null, pts.concat([1000]));
  const span = Math.max(0.5, maxV - minV);
  const W = 86, H = 24;
  const toY = function(v) { return Math.round(H - 3 - ((v - minV) / span) * (H - 6)); };
  const stepX = (W - 6) / Math.max(1, pts.length - 1);
  const poly = pts.map(function(v, i) { return Math.round(3 + i * stepX) + "," + toY(v); }).join(" ");
  const baseY = toY(1000);
  const lastV = Number(pts[pts.length - 1] || 1000);
  const clr = lastV > 1000.01 ? "#34d399" : (lastV < 999.99 ? "#f87171" : "#64748b");
  return "<svg width=\"86\" height=\"24\" viewBox=\"0 0 86 24\" style=\"vertical-align:middle\">" +
    "<line x1=\"2\" y1=\"" + baseY + "\" x2=\"84\" y2=\"" + baseY + "\" stroke=\"#334155\" stroke-dasharray=\"2,2\" stroke-width=\"1\" />" +
    "<polyline fill=\"none\" stroke=\"" + clr + "\" stroke-width=\"1.8\" points=\"" + poly + "\" /></svg>";
}

// Сравнительный SVG-график портфеля: Real Demo vs Shadow Aggregate
function renderPortfolioCompareSvg(demoCurve, shadowCurve) {
  const svg = document.getElementById("portfolio-compare-svg");
  const lbl = document.getElementById("portfolio-compare-lbl");
  if (!svg) return;
  const dPts = (demoCurve && demoCurve.length >= 2) ? demoCurve : [1000, 1000];
  const sPts = (shadowCurve && shadowCurve.length >= 2) ? shadowCurve : [1000, 1000];
  const allVals = dPts.concat(sPts, [1000]);
  const minV = Math.min.apply(null, allVals) * 0.995;
  const maxV = Math.max.apply(null, allVals) * 1.005;
  const span = Math.max(1, maxV - minV);
  const W = 540, H = 155;
  const toY = function(v) { return Math.round(H - 16 - ((v - minV) / span) * (H - 32)); };
  const buildPoly = function(arr) {
    const step = (W - 24) / Math.max(1, arr.length - 1);
    return arr.map(function(v, i) { return Math.round(12 + i * step) + "," + toY(v); }).join(" ");
  };
  const baseY = toY(1000);
  const dLast = Number(dPts[dPts.length - 1] || 1000) - 1000;
  const sLast = Number(sPts[sPts.length - 1] || 1000) - 1000;
  if (lbl) {
    lbl.textContent = "Demo Net: " + (dLast >= 0 ? "+$" : "-$") + Math.abs(dLast).toFixed(2) +
      " · Shadow Net: " + (sLast >= 0 ? "+$" : "-$") + Math.abs(sLast).toFixed(2);
  }
  svg.innerHTML =
    "<line x1=\"12\" y1=\"" + baseY + "\" x2=\"528\" y2=\"" + baseY + "\" stroke=\"#475569\" stroke-dasharray=\"4,4\" stroke-width=\"1\" vector-effect=\"non-scaling-stroke\" />" +
    "<polyline fill=\"none\" stroke=\"#a78bfa\" stroke-width=\"2\" opacity=\"0.88\" vector-effect=\"non-scaling-stroke\" points=\"" + buildPoly(sPts) + "\" />" +
    "<polyline fill=\"none\" stroke=\"#38bdf8\" stroke-width=\"2.6\" vector-effect=\"non-scaling-stroke\" points=\"" + buildPoly(dPts) + "\" />" +
    "<text x=\"14\" y=\"14\" fill=\"#94a3b8\" font-size=\"10.5\">$" + maxV.toFixed(0) + "</text>" +
    "<text x=\"14\" y=\"" + (H - 5) + "\" fill=\"#94a3b8\" font-size=\"10.5\">$" + minV.toFixed(0) + "</text>";
}

function buildPositionsRows(posList) {
  const sysKeys = ["S1_TREND_RETEST", "S2_LIQUIDITY_SWEEP_RECLAIM", "MR1_EXTREME_FLUSH", "R1_ALT_BTC_RESIDUAL_MR", "F1_FUNDING_RESET_FADE", "S3_VWAP_RANGE", "B1_SQUEEZE_BREAKOUT", "B2_DONCHIAN_INTRADAY", "B3_VWAP_MOMENTUM_IMPULSE", "B4_ORB_SESSION_BREAKOUT", "B5_OI_TREND_EXPANSION", "B6_EMA_PULLBACK_TREND", "B7_FUNDING_SQUEEZE_MOMENTUM", "T1_DONCHIAN_TSMOM", "T2_RS_BTC_BREAKOUT", "T3_KELTNER_TREND_4H", "C2_MTF_COMBO_BREAKOUT", "C3_ENSEMBLE_VOTE_2OF3"];
  const swingKeys = ["T1_DONCHIAN_TSMOM", "T3_KELTNER_TREND_4H"];
  const fastBoosterKeys = ["B1_SQUEEZE_BREAKOUT", "B4_ORB_SESSION_BREAKOUT", "B5_OI_TREND_EXPANSION", "B6_EMA_PULLBACK_TREND", "B7_FUNDING_SQUEEZE_MOMENTUM", "S1_TREND_RETEST", "R1_ALT_BTC_RESIDUAL_MR", "F1_FUNDING_RESET_FADE"];
  return posList.map(function(p) {
    const u = Number(p.unrealisedPnl || 0);
    const pIdx = Number(p.positionIdx || 0);
    const srcTag = p.source_tag || "🎯 Системный";
    const rawStrat = String(p.strategy_id || "");
    const cleanStrat = rawStrat.indexOf(":") !== -1 ? rawStrat.split(":")[1] : rawStrat;
    const isSys = sysKeys.some(function(k) { return rawStrat.indexOf(k) !== -1; });
    const isSwing = swingKeys.some(function(k) { return rawStrat.indexOf(k) !== -1; });
    const isFastB = fastBoosterKeys.some(function(k) { return rawStrat.indexOf(k) !== -1; });
    const srcCls = srcTag.indexOf("Booster") !== -1 ? "badge-purple" : (srcTag.indexOf("Ручной") !== -1 ? "badge-amber" : "badge-blue");
    const stratSub = (cleanStrat && cleanStrat !== "UNATTRIBUTED" && cleanStrat !== "MANUAL") ? ("<div style=font-size:10.5px;margin-top:2px>" + stratLinkHtml(cleanStrat) + "</div>") : "";
    const ratchetLbl = isSwing ? "🛡 Ratchet +2.0R" : (isFastB ? "🛡 Ratchet +1.35R" : "🛡 Ratchet +1.45R");
    const tp1B = isSys ? ("<span class=\"badge badge-blue\">" + ratchetLbl + "</span>") : (p.tp1_order_price ? ("<span class=\"badge badge-green\">" + p.tp1_order_qty + " @ " + fmtPrice(p.tp1_order_price) + "</span>") : "<span class=\"badge badge-amber\">Внешняя</span>");
    const stB = (p.is_breakeven ? "<span class=\"badge badge-green\">🛡 БУ+</span> " : "") + (p.has_trailing ? ("<span class=\"badge badge-blue\">📈 Trail " + p.trailingStop + "</span>") : "<span class=\"badge badge-amber\">Под защитой SL</span>");
    const tsLim = (window._rgCfg && window._rgCfg.time_stop_minutes) ? window._rgCfg.time_stop_minutes : 45;
    const ageNum = Number(p.age_min || 0);
    const ageFmt = ageNum >= 60 ? (Math.floor(ageNum / 60) + "ч " + Math.round(ageNum % 60) + "м") : (ageNum.toFixed(0) + "м");
    const secLbl = p.sector ? (" <span style=color:var(--muted);font-size:10px>[" + escapeHtml(p.sector) + "]</span>") : "";
    const timerBadge = p.is_breakeven ? ("<span class=\"badge badge-green\">" + ageFmt + " (в БУ)</span>") : (isSys ? ("<span class=\"badge badge-blue\">⏱ " + ageFmt + "</span>") : ("<span class=\"badge badge-blue\">⏱ " + ageNum.toFixed(0) + " / " + tsLim + "м</span>"));
    const sideLbl = p.side === "Buy" ? "LONG" : "SHORT";
    const eSym = escapeHtml(p.symbol);
    const eSide = escapeHtml(p.side);
    const eSize = escapeHtml(p.size);
    const eAcc = escapeHtml(p.account || "autotrade");
    return "<tr><td><b>" + eSym + "</b> <span style=color:var(--muted)>(" + escapeHtml(p.leverage) + "x)</span></td><td><span class=\"badge " + srcCls + "\">" + escapeHtml(srcTag) + "</span>" + secLbl + stratSub + "</td><td class=" + (p.side === "Buy" ? "pos-green" : "pos-red") + ">" + sideLbl + "</td><td><b>" + eSize + "</b></td><td>" + fmtPrice(p.avgPrice) + "</td><td>" + fmtPrice(p.markPrice) + "</td><td class=" + (u >= 0 ? "pos-green" : "pos-red") + ">" + (u >= 0 ? "+" : "") + u.toFixed(2) + "$</td><td>" + timerBadge + "</td><td>" + tp1B + "</td><td>" + (p.takeProfit ? fmtPrice(p.takeProfit) : "—") + "</td><td>" + (p.stopLoss ? fmtPrice(p.stopLoss) : "—") + "</td><td>" + stB + "</td><td><div class=\"pos-actions-grid\">" +
      "<button type=\"button\" class=\"btn-purple btn-xs\" data-action=\"split_tp\" data-account=\"" + eAcc + "\" data-symbol=\"" + eSym + "\" data-side=\"" + eSide + "\" data-size=\"" + eSize + "\" data-avg=\"" + escapeHtml(p.avgPrice) + "\" data-tp=\"" + escapeHtml(p.takeProfit || 0) + "\" data-sl=\"" + escapeHtml(p.stopLoss || 0) + "\" data-idx=\"" + pIdx + "\" title=\"Выставить лимитный TP1 на 50%\">TP1 50%</button>" +
      "<button type=\"button\" class=\"btn-success btn-xs\" data-action=\"breakeven\" data-account=\"" + eAcc + "\" data-symbol=\"" + eSym + "\" data-side=\"" + eSide + "\" data-avg=\"" + escapeHtml(p.avgPrice) + "\" data-idx=\"" + pIdx + "\" title=\"Перенести SL в безубыток\">В БУ</button>" +
      "<button type=\"button\" class=\"btn-primary btn-xs\" data-action=\"trailing\" data-account=\"" + eAcc + "\" data-symbol=\"" + eSym + "\" data-mark=\"" + escapeHtml(p.markPrice) + "\" data-idx=\"" + pIdx + "\" title=\"Включить трейлинг-стоп\">Trail</button>" +
      "<button type=\"button\" class=\"btn-warning btn-xs\" data-action=\"close_half\" data-account=\"" + eAcc + "\" data-symbol=\"" + eSym + "\" data-side=\"" + eSide + "\" data-size=\"" + eSize + "\" data-idx=\"" + pIdx + "\" title=\"Закрыть 50% по рынку\">✂️ 50%</button>" +
      "<button type=\"button\" class=\"btn-danger btn-xs\" data-action=\"close_full\" data-account=\"" + eAcc + "\" data-symbol=\"" + eSym + "\" data-side=\"" + eSide + "\" data-size=\"" + eSize + "\" data-idx=\"" + pIdx + "\" title=\"Закрыть позицию полностью\">✖ Закр.</button></div></td></tr>";
  }).join("");
}

let refreshInFlight = false;
async function refreshState(force) {
  if (refreshInFlight) return;
  if (!force && (Date.now() < window._uiLockUntil || Object.keys(window._confirmTimers).length > 0)) return;
  refreshInFlight = true;
  const controller = new AbortController();
  const timer = setTimeout(function(){controller.abort();}, 10000);
  try {
    const pParam = (window._analyticsPeriod && window._analyticsPeriod !== "all") ? ("?period=" + encodeURIComponent(window._analyticsPeriod)) : "";
    const r = await fetch(API_BASE + "/api/state" + pParam, {signal:controller.signal, credentials:"same-origin"});
    if (r.status === 401) { redirectToLogin(); return; }
    if (!r.ok) throw new Error("HTTP " + r.status);
    const st = await r.json();
    renderState(st);
    const h = st.health || {}, scan = h.scan || {};
    const stale = h.snapshot_age_sec == null || h.snapshot_age_sec > 30 || h.snapshot_error;
    let message = stale ? "Данные устарели: " + (h.snapshot_error || "нет свежего снимка") : "Demo · данные обновлены";
    if (scan.last_error) message += " · Ошибка скана: " + scan.last_error;
    else if (scan.running) message += " · идёт скан";
    if (!h.autopilot_alive) message += " · поток автопилота остановлен";
    if (h.entry_paused) message += " · входы на паузе" + (h.entry_pause_reason ? " (" + h.entry_pause_reason + ")" : "");
    if ((st.booster || {}).circuit_breaker_tripped) message += " · лимит риска достигнут";
    document.getElementById("runtime-status").textContent = message;
    if (!h.autopilot_alive || scan.last_error) document.getElementById("master-status-badge").textContent = "⚠️ Ошибка автопилота";
  } catch (e) {
    document.getElementById("runtime-status").textContent = "Нет связи с сервисом: " + e.message;
  } finally {clearTimeout(timer);refreshInFlight=false;}
}

function escapeHtml(value) { return String(value == null ? "" : value).replace(/[&<>"']/g, function(c) { return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]; }); }
function stratLinkHtml(stratId, label) {
  const sid = String(stratId || "").trim();
  const txt = label != null ? String(label) : sid;
  if (!sid || sid === "UNATTRIBUTED" || sid === "LEGACY" || sid === "MANUAL") return escapeHtml(txt);
  return "<button type=\"button\" class=\"strat-link\" data-strategy-detail=\"" + escapeHtml(sid) + "\" title=\"Открыть полный паспорт и статистику стратегии " + escapeHtml(sid) + "\">" + escapeHtml(txt) + "</button>";
}

function syncStrategyDropdown(extraKeys) {
  const sel = document.getElementById("sd-strategy-select");
  if (!sel) return;
  const set = new Set(window._knownStrategies);
  (extraKeys || []).forEach(function(k) {
    const clean = String(k || "").trim();
    if (clean && clean !== "UNATTRIBUTED" && clean !== "LEGACY" && clean !== "MANUAL") set.add(clean);
  });
  const list = Array.from(set);
  const sig = list.join("|");
  if (sel.getAttribute("data-sig") !== sig) {
    const cur = window._activeStrategyDetail || sel.value;
    sel.innerHTML = "<option value=\"\">Переключить стратегию…</option>" + list.map(function(s) {
      return "<option value=\"" + escapeHtml(s) + "\">" + escapeHtml(s) + "</option>";
    }).join("");
    sel.setAttribute("data-sig", sig);
    if (cur) sel.value = cur;
  } else if (window._activeStrategyDetail && document.activeElement !== sel) {
    sel.value = window._activeStrategyDetail;
  }
}

// Автоматический генератор 4 карточек выводов по портфелю
function renderAutoInsights(st, unifiedRows) {
  const rows = unifiedRows || [];
  const lsm = st.live_strategy_metrics || {};
  const shLab = st.shadow_lab || {};
  const mlc = st.ml_calibration || {};
  const lc = st.limit_chaser || {};
  const mlSamples = st.ml_sample_counts || {};
  const bySamples = mlSamples.by_strategy || {};

  // 1. Лидеры с подтверждённым перевесом
  const leaders = rows.filter(function(r) {
    if (r.dm_trades >= 4 && r.dm_pnl > 0 && (r.dm_pf == null || r.dm_pf >= 1.15)) return true;
    if (r.dm_trades < 4 && r.sh_closed >= 8 && r.sh_pnl > 0 && (r.sh_pf == null || r.sh_pf >= 1.15)) return true;
    return false;
  }).sort(function(a, b) { return (b.dm_pnl + b.sh_pnl * 0.4) - (a.dm_pnl + a.sh_pnl * 0.4); });

  const lTitle = document.getElementById("ins-leaders-title");
  const lBody = document.getElementById("ins-leaders-body");
  if (lTitle && lBody) {
    if (leaders.length > 0) {
      const sumDemo = leaders.reduce(function(acc, x) { return acc + x.dm_pnl; }, 0);
      lTitle.textContent = leaders.length + " лидера дают " + (sumDemo >= 0 ? "+$" : "-$") + Math.abs(sumDemo).toFixed(2) + " в Demo";
      lBody.innerHTML = leaders.slice(0, 3).map(function(x) {
        const pfUsed = x.dm_trades >= 4 ? x.dm_pf : x.sh_pf;
        const pnlUsed = x.dm_trades >= 4 ? x.dm_pnl : x.sh_pnl;
        const srcTag = x.dm_trades >= 4 ? "Demo" : "Shadow";
        return "• " + stratLinkHtml(x.strategy_id) + ": <b>" + (pnlUsed >= 0 ? "+$" : "-$") + Math.abs(pnlUsed).toFixed(0) + "</b> (" + srcTag + " PF " + (pfUsed == null ? "—" : Number(pfUsed).toFixed(2)) + ")";
      }).join("<br>");
    } else {
      lTitle.textContent = "Идёт накопление сделок в срезе";
      lBody.textContent = "Пока ни одна стратегия не набрала ≥4 сделок с PF ≥ 1.15 на выбранном периоде.";
    }
  }

  // 2. Убыточные активные стратегии / кандидаты на паузу
  const activeWeak = rows.filter(function(r) {
    if (!r.is_active) return false;
    if (r.dm_trades >= 6 && r.dm_pnl < -15 && (r.dm_pf != null && r.dm_pf < 0.85)) return true;
    if (r.dm_trades < 4 && r.sh_closed >= 15 && r.sh_pnl < -35 && (r.sh_pf != null && r.sh_pf < 0.80)) return true;
    return false;
  }).sort(function(a, b) { return a.dm_pnl - b.dm_pnl; });

  const wTitle = document.getElementById("ins-losers-title");
  const wBody = document.getElementById("ins-losers-body");
  if (wTitle && wBody) {
    if (activeWeak.length > 0) {
      wTitle.textContent = "Внимание: " + activeWeak.length + " активных страт. в просадке";
      wBody.innerHTML = activeWeak.slice(0, 3).map(function(x) {
        const metricTxt = x.dm_trades >= 6
          ? ("Demo " + x.dm_pnl.toFixed(0) + "$, PF " + Number(x.dm_pf || 0).toFixed(2))
          : ("Shadow " + x.sh_pnl.toFixed(0) + "$, PF " + Number(x.sh_pf || 0).toFixed(2));
        return "• " + stratLinkHtml(x.strategy_id) + " (" + metricTxt + ") — рассмотрите «⏸ Пауза»";
      }).join("<br>");
    } else {
      const pausedCnt = rows.filter(function(r) { return r.is_paused; }).length;
      wTitle.textContent = "Активный портфель очищен от аутсайдеров";
      wBody.textContent = "Среди включённых стратегий нет провалов с PF < 0.85." + (pausedCnt > 0 ? (" Остановлено вручную: " + pausedCnt + " страт.") : " Слабые архивные гипотезы изолированы.");
    }
  }

  // 3. Выборка ML и лучшая сессия UTC
  const sessTotals = {ASIA: {t: 0, w: 0, lbl: "Азия (00–08 UTC)"}, EUROPE: {t: 0, w: 0, lbl: "Европа (08–13 UTC)"}, US_OVERLAP: {t: 0, w: 0, lbl: "США (13–21 UTC)"}};
  (mlc.strategy_list || []).forEach(function(sr) {
    const sm = sr.sessions || {};
    ["ASIA", "EUROPE", "US_OVERLAP"].forEach(function(sk) {
      if (sm[sk]) {
        sessTotals[sk].t += Number(sm[sk].trades || 0);
        sessTotals[sk].w += Math.round(Number(sm[sk].trades || 0) * (Number(sm[sk].win_rate_pct || 0) / 100.0));
      }
    });
  });
  let bestSessTxt = "Сессионная статистика копится";
  let bestWr = -1;
  ["ASIA", "EUROPE", "US_OVERLAP"].forEach(function(sk) {
    const stObj = sessTotals[sk];
    if (stObj.t >= 3) {
      const wr = (stObj.w / stObj.t) * 100.0;
      if (wr > bestWr) {
        bestWr = wr;
        bestSessTxt = "Лучшее окно: " + stObj.lbl + " (WR " + wr.toFixed(0) + "%, " + stObj.t + " сд.)";
      }
    }
  });
  const mTitle = document.getElementById("ins-ml-title");
  const mBody = document.getElementById("ins-ml-body");
  if (mTitle && mBody) {
    const totSmp = Number(mlSamples.total_samples || 0);
    const mr1N = Number(bySamples.MR1_EXTREME_FLUSH || 0);
    const s2N = Number(bySamples.S2_LIQUIDITY_SWEEP_RECLAIM || 0);
    const calOn = mlc.enabled !== false;
    mTitle.textContent = "База ML: " + totSmp + " сэмплов · Калибратор " + (calOn ? "ВКЛ" : "ВЫКЛ");
    mBody.innerHTML = escapeHtml(bestSessTxt) + "<br>Новые v60: <b>MR1</b> (" + mr1N + "/20) · <b>S2</b> (" + s2N + "/20 сэмплов до полного ML).";
  }

  // 4. Качество исполнения и защита Asymmetric Ratchet
  const dmExits = lsm.exit_breakdown || {};
  const shExits = shLab.exit_breakdown || {};
  const savedBe = Number(dmExits.RATCHET_BE || 0) + Number(shExits.RATCHET_BE || 0);
  const slips = rows.filter(function(r) { return r.dm_slip != null && r.dm_trades > 0; });
  let avgSlip = null;
  if (slips.length > 0) {
    const wSum = slips.reduce(function(a, x) { return a + Number(x.dm_slip) * x.dm_trades; }, 0);
    const tSum = slips.reduce(function(a, x) { return a + x.dm_trades; }, 0);
    if (tSum > 0) avgSlip = wSum / tSum;
  }
  const eTitle = document.getElementById("ins-exec-title");
  const eBody = document.getElementById("ins-exec-body");
  if (eTitle && eBody) {
    const makerStr = lc.maker_rate_pct == null ? "0%" : (lc.maker_rate_pct + "%");
    eTitle.textContent = "Слиппедж: " + (avgSlip == null ? "—" : (avgSlip.toFixed(1) + " bps")) + " · Maker: " + makerStr;
    eBody.innerHTML = "Сделок защищено в плюс через <b>Ratchet BE (+0.2R)</b>: <b>" + savedBe + "</b>.<br>" +
      (avgSlip != null && avgSlip <= 5 ? "Исполнение отличное: издержки входа минимальны." : "Активен R:R Drift Guard (≤0.30%) против погони за ушедшей ценой.");
  }
}

// Портфельная аналитика: выходы + топ монет + сравнительная кривая
function renderPortfolioAnalytics(st) {
  const lsm = st.live_strategy_metrics || {};
  const shLab = st.shadow_lab || {};
  renderPortfolioCompareSvg(lsm.portfolio_curve, shLab.aggregate_curve);

  const exBox = document.getElementById("portfolio-exits-box");
  if (exBox) {
    exBox.innerHTML = "<div style=\"display:flex;flex-direction:column;gap:8px\">" +
      formatExitBarHtml("💰 Real Demo (новые стратегии)", lsm.exit_breakdown) +
      formatExitBarHtml("🧪 Live Shadow (полигон)", shLab.exit_breakdown) +
      "</div>";
  }

  const coinsBox = document.getElementById("portfolio-coins-box");
  if (coinsBox) {
    const dmCoins = lsm.coin_breakdown || [];
    const shCoins = shLab.coin_breakdown || [];
    const srcCoins = dmCoins.length >= 2 ? dmCoins : shCoins;
    const srcLbl = dmCoins.length >= 2 ? "Real Demo" : "Live Shadow";
    if (srcCoins.length === 0) {
      coinsBox.innerHTML = "<span style=color:var(--muted);font-size:11.5px>Статистика по монетам появится после закрытия сделок в выбранном периоде.</span>";
    } else {
      const topBest = srcCoins.filter(function(c) { return c.net_pnl_usd > 0; }).slice(0, 4);
      const topWorst = srcCoins.filter(function(c) { return c.net_pnl_usd < 0; }).slice(-4).reverse();
      const fmtCoinChip = function(c, isGood) {
        const sym = String(c.symbol || "").replace("USDT", "");
        const cls = isGood ? "badge-green" : "badge-red";
        return "<span class=\"badge " + cls + "\" style=\"margin-right:4px;margin-bottom:4px\">" +
          escapeHtml(sym) + " " + (c.net_pnl_usd >= 0 ? "+$" : "-$") + Math.abs(Number(c.net_pnl_usd || 0)).toFixed(1) +
          " (" + Number(c.win_rate_pct || 0).toFixed(0) + "% · " + c.trades + " сд.)</span>";
      };
      coinsBox.innerHTML =
        "<div style=\"font-size:11px;color:var(--muted);margin-bottom:4px\">Разрез по монетам (<b>" + srcLbl + "</b>):</div>" +
        "<div style=\"margin-bottom:4px\"><b style=\"font-size:11px;color:#34d399\">Лучшие:</b> " + (topBest.length ? topBest.map(function(c){return fmtCoinChip(c, true);}).join("") : "<span style=color:var(--muted);font-size:11px>нет</span>") + "</div>" +
        "<div><b style=\"font-size:11px;color:#f87171\">Слабые:</b> " + (topWorst.length ? topWorst.map(function(c){return fmtCoinChip(c, false);}).join("") : "<span style=color:var(--muted);font-size:11px>нет</span>") + "</div>";
    }
  }
}

function renderState(st) {
  window._strategyCatalog = st.strategy_catalog || window._strategyCatalog || {};
  window._mlSampleCounts = st.ml_sample_counts || window._mlSampleCounts || {};

  // Индикация среза периода аналитики
  const aMeta = st.analytics_meta || {};
  const cpMs = Number(aMeta.checkpoint_ms || 0);
  window._checkpointMs = cpMs;
  const cpLbl = aMeta.checkpoint_label || "";
  if (aMeta.checkpoint_unset && window._analyticsPeriod === "checkpoint") {
    window._analyticsPeriod = "all";
  }
  const effPeriod = aMeta.period || window._analyticsPeriod || "all";
  document.querySelectorAll("#period-filter-bar .period-chip").forEach(function(c) {
    c.classList.toggle("active", c.getAttribute("data-period") === effPeriod);
  });
  const sdPSelSync = document.getElementById("sd-period-select");
  if (sdPSelSync && document.activeElement !== sdPSelSync && sdPSelSync.value !== effPeriod) {
    sdPSelSync.value = effPeriod;
  }
  const clrCpBtn = document.getElementById("btn-clear-checkpoint");
  if (clrCpBtn) clrCpBtn.style.display = cpMs > 0 ? "inline-block" : "none";
  const cpChip = document.getElementById("chip-period-checkpoint");
  if (cpChip) cpChip.textContent = cpMs > 0 ? ("📌 С метки (" + (cpLbl || "активна") + ")") : "📌 С моей метки";
  const pLblEl = document.getElementById("period-active-lbl");
  if (pLblEl) {
    if (effPeriod === "all" || !aMeta.since_ms) pLblEl.textContent = "Срез: вся накопленная база сделок";
    else {
      const dtSince = new Date(Number(aMeta.since_ms)).toLocaleString("ru-RU", {day:"2-digit", month:"2-digit", hour:"2-digit", minute:"2-digit"});
      pLblEl.textContent = "Срез с " + dtSince + " (" + effPeriod.toUpperCase() + ")";
    }
  }

  document.getElementById("scan-time-label").textContent = "Скан: " + (st.last_scan_ts || "—");
  const envSt = st.env_status || {};
  const isMain = Boolean(envSt.is_mainnet);
  const connB = document.getElementById("conn-badge");
  if (connB) {
    connB.className = isMain ? "badge badge-red btn-armed" : "badge badge-green";
    connB.textContent = isMain ? "💰 REAL MAINNET" : "🧪 Bybit Demo";
  }
  const envModeB = document.getElementById("env-active-mode-badge");
  if (envModeB) {
    envModeB.className = isMain ? "badge badge-red" : "badge badge-green";
    envModeB.textContent = isMain ? "Активен: 💰 REAL MAINNET (api.bybit.com)" : "Активен: 🧪 BYBIT DEMO (api-demo.bybit.com)";
  }
  if (document.getElementById("env-demo-masked")) {
    document.getElementById("env-demo-masked").textContent = envSt.demo_key_masked || "—";
    document.getElementById("env-main-masked").textContent = envSt.mainnet_key_masked || "Не задан";
    const subMap = envSt.subaccounts || {};
    const fmtSub = function(info) {
      if (!info) return "—";
      return info.isolated ? ("Изолирован (" + (info.key_masked || "—") + ")") : ("Общий (" + (info.key_masked || "Не задан") + ")");
    };
    const subBEl = document.getElementById("env-sub-booster-masked");
    if (subBEl) subBEl.textContent = fmtSub(subMap.booster);
    const subAEl = document.getElementById("env-sub-autotrade-masked");
    if (subAEl) subAEl.textContent = fmtSub(subMap.autotrade);
    const chk = envSt.last_checklist || {};
    const chkScope = (chk.account && chk.account !== "shared")
      ? (String(chk.account).toUpperCase() + "/" + String(chk.mode || "mainnet").toUpperCase())
      : String(chk.mode || "mainnet").toUpperCase();
    document.getElementById("env-chk-time").textContent = "Проверка: " + (chk.checked_at || "—") + " [" + chkScope + "]";
    const sumEl = document.getElementById("env-chk-summary");
    sumEl.textContent = chk.summary || "Чек-лист ещё не запускался";
    sumEl.style.color = chk.passed ? "#34d399" : "#fbbf24";
    const cListEl = document.getElementById("env-chk-list");
    cListEl.innerHTML = (chk.checks || []).map(function(c) {
      const ic = c.ok ? "✅" : "❌";
      const clr = c.ok ? "#e2e8f0" : "#f87171";
      return "<div style=\"padding:4px 7px;background:#111827;border-radius:5px;border-left:3px solid " + (c.ok ? "#10b981" : "#ef4444") + "\">" +
        "<div style=\"font-weight:600;color:" + clr + "\">" + ic + " " + escapeHtml(c.title) + "</div>" +
        "<div style=\"color:var(--muted);font-size:10.5px\">" + escapeHtml(c.detail) + "</div></div>";
    }).join("");
  }

  const hasSnapshot = Boolean(st.account) && (st.health ? st.health.snapshot_age_sec != null : true);
  const acct = st.account || {};
  const posList = st.positions || [];
  const ordList = st.open_orders || [];
  const oc = st.order_counts || {positions: posList.length, entry: 0, protective: ordList.length};
  const effLim = st.effective_limits || {};
  const ps = st.pnl_summary || null;

  if (!hasSnapshot) {
    document.getElementById("kpi-usdt").textContent = "Загрузка…";
    document.getElementById("kpi-equity").textContent = "UTA Эквити: —";
    document.getElementById("kpi-pos-orders").textContent = "Загрузка…";
    const uEl = document.getElementById("kpi-upnl");
    uEl.textContent = "Загрузка…";
    uEl.className = "kpi-mini-val";
    const riskSub = document.getElementById("kpi-risk-sub");
    if (riskSub) riskSub.textContent = "Риск портфеля: —";
    const rEl = document.getElementById("kpi-rpnl");
    rEl.textContent = "Загрузка…";
    rEl.className = "kpi-mini-val";
    document.getElementById("kpi-winrate").textContent = "Новых: — · Legacy: —";
  } else {
    document.getElementById("kpi-usdt").textContent = "$" + Number(acct.usdt_balance || 0).toLocaleString("en-US", {minimumFractionDigits: 2});
    document.getElementById("kpi-equity").textContent = "UTA Эквити: $" + Number(acct.total_equity || 0).toLocaleString("en-US", {minimumFractionDigits: 2});
    document.getElementById("kpi-pos-orders").textContent = oc.positions + " поз. · " + oc.entry + " вход. · " + oc.protective + " защ.";

    const upnl = Number(acct.unrealised_pnl || 0);
    const uEl = document.getElementById("kpi-upnl");
    uEl.textContent = (upnl >= 0 ? "+$" : "-$") + Math.abs(upnl).toFixed(2);
    uEl.className = "kpi-mini-val " + (upnl >= 0 ? "pos-green" : "pos-red");
    const riskSub = document.getElementById("kpi-risk-sub");
    if (riskSub && effLim.portfolio_risk_cap_usd != null) {
      const inc = Boolean(effLim.portfolio_risk_incomplete);
      const exCnt = Number(effLim.portfolio_risk_excluded_count || 0);
      riskSub.style.color = inc ? "#fbbf24" : "";
      riskSub.textContent = (inc ? "Учт. риск: $" : "Риск: $") + Number(effLim.portfolio_risk_used_usd || 0).toFixed(0) + " / $" + Number(effLim.portfolio_risk_cap_usd || 0).toFixed(0) + (inc ? (" (неполн., без SL/цены: " + exCnt + ")") : (" · своб. слотов: " + (effLim.portfolio_slots_left ?? "—")));
    }

    const newPnl = ps ? Number(ps.new_strategies_pnl_usd || 0) : Number(st.realized_pnl_recent || 0);
    const rEl = document.getElementById("kpi-rpnl");
    rEl.textContent = (newPnl >= 0 ? "+$" : "-$") + Math.abs(newPnl).toFixed(2);
    rEl.className = "kpi-mini-val " + (newPnl >= 0 ? "pos-green" : "pos-red");
    if (ps) {
      const legP = Number(ps.legacy_pnl_usd || 0);
      document.getElementById("kpi-winrate").textContent = "Новых: " + (ps.new_strategies_positions || 0) + " (WR " + (ps.new_strategies_win_rate_pct || 0) + "%) · Legacy: " + (legP >= 0 ? "+$" : "-$") + Math.abs(legP).toFixed(2);
    } else {
      document.getElementById("kpi-winrate").textContent = "Win Rate: " + (st.live_win_rate_pct || 0) + "% (" + (st.closed_trades_count || 0) + " сд.)";
    }
  }

  const ws = st.ws || {};
  (ws.metrics || []).forEach(function(m) {
    if (m.mid_price > 0) window._priceMap[m.symbol] = m.mid_price;
  });
  const sc = st.scan || {};
  (sc.screener_top || []).forEach(function(r) {
    if (r.last_price > 0 && !window._priceMap[r.symbol]) window._priceMap[r.symbol] = r.last_price;
  });
  updateManualCalculator();

  const task = st.manual_task || {};
  if (task.id && window._taskShown !== task.id && (task.status === "completed" || task.status === "failed")) {
    window._taskShown = task.id;
    showToast(task.status === "failed" ? "Ошибка сканирования: " + task.error : "Сканирование завершено. Результаты обновлены.", task.status === "failed");
  }

  // Deposit Booster ($1k -> $10k)
  const b = st.booster || {};
  window._boosterTrainingMode = Boolean(b.training_unlimited_mode);
  const trBtn = document.getElementById("btn-training-mode");
  if (trBtn) {
    trBtn.textContent = window._boosterTrainingMode
      ? "🧪 Режим обучения (Без лимита): ВКЛ"
      : "🛡 Режим обучения (Без лимита): ВЫКЛ";
    trBtn.className = window._boosterTrainingMode ? "btn-warning btn-sm" : "btn-purple btn-sm";
  }
  const bLive = Number(b.live_equity || 1000);
  const bVault = Number(b.vault_usd || 0);
  const subAcc = (envSt.subaccounts || {});
  const bAcct = st.booster_account || null;
  const isoLbl = (subAcc.booster && subAcc.booster.isolated) ? ("Изолирован" + (bAcct ? (" · $" + Number(bAcct.usdt_balance || 0).toFixed(0)) : "")) : "Общий Demo";
  const bEqEl = document.getElementById("kpi-booster-eq");
  if (!hasSnapshot) {
    bEqEl.textContent = "Загрузка…";
    bEqEl.className = "kpi-mini-val";
    document.getElementById("kpi-booster-floor").textContent = "Порог снижения риска: —";
  } else {
    bEqEl.textContent = "$" + bLive.toLocaleString("en-US", {minimumFractionDigits: 2}) + (bVault > 0 ? (" + $" + bVault.toFixed(0) + " сейф") : "");
    bEqEl.className = "kpi-mini-val pos-green";
    document.getElementById("kpi-booster-floor").textContent = "Порог: $" + Number(b.floor_usd || 920).toFixed(2) + " · " + isoLbl;
  }
  document.getElementById("booster-phase-title").textContent = "🚀 " + (b.phase_name || "Фаза 1") + " — Live: $" + bLive.toFixed(2) + " | Сейф: $" + bVault.toFixed(2) + " → $10,000";
  document.getElementById("booster-progress-bar").style.width = Math.max(2, Number(b.progress_pct || 0)) + "%";
  document.getElementById("booster-progress-text").textContent = "Прогресс: $" + (bLive + bVault).toFixed(2) + " из $10,000 (" + (b.progress_pct || 0) + "% · " + (b.growth_multiple || 1) + "x · Сейф: $" + bVault.toFixed(2) + ", след. шаг: $" + Number(b.next_ratchet_equity || 1500).toFixed(0) + ")";
  document.getElementById("b-hwm").textContent = "$" + Number(b.high_water_mark || 1000).toFixed(2);
  document.getElementById("b-floor-status").textContent = b.near_floor_protection ? "⚠️ Демпфер DD активен ($" + b.floor_usd + ")" : ("Порог снижения риска: $" + Number(b.floor_usd || 920).toFixed(2));
  document.getElementById("b-risk-usd").textContent = "$" + Number(b.effective_risk_usd ?? 0).toFixed(2) + " (" + (b.effective_risk_pct ?? 0) + "%)";
  document.getElementById("b-house-bonus").textContent = "🔐 Сейф-храповик: $" + bVault.toFixed(2) + " (DD: " + Number(b.dd_from_hwm_pct || 0).toFixed(1) + "%)";
  const dPnl = Number(b.realized_today_usd || 0);
  const dEl = document.getElementById("b-daily-pnl");
  dEl.textContent = (dPnl >= 0 ? "+$" : "-$") + Math.abs(dPnl).toFixed(2);
  dEl.className = "kpi-mini-val " + (dPnl >= 0 ? "pos-green" : "pos-red");
  document.getElementById("b-daily-limit").textContent = "Стоп-кран дня: -$" + Number(b.daily_loss_limit_usd || 30).toFixed(2);
  const cbB = document.getElementById("booster-cb-badge");
  cbB.className = b.circuit_breaker_tripped ? "badge badge-red" : "badge badge-green";
  cbB.textContent = b.circuit_breaker_tripped ? "🛑 Дневной стоп-кран СРАБОТАЛ" : "🛡 Дневной стоп-кран: В НОРМЕ";

  const wfaVal = st.wfa_validation || {};
  const wfaBody = document.getElementById("wfa-validation-tbody");
  const stCfg = st.settings || {};
  const demoLabOn = Boolean(stCfg.demo_lab_enabled);
  const demoLabList = stCfg.demo_lab_strategies || [];
  if (wfaBody) {
    const wfaUpd = document.getElementById("wfa-val-updated");
    if (wfaUpd) wfaUpd.textContent = "Обновлено: " + (wfaVal.updated_at ? String(wfaVal.updated_at).slice(0, 19).replace("T", " ") + " UTC" : "—");
    const stratMap = wfaVal.strategies || {};
    const keys = Object.keys(stratMap).slice();
    if (demoLabOn) {
      demoLabList.forEach(function(ds) { if (keys.indexOf(ds) === -1) keys.push(ds); });
    }
    syncStrategyDropdown(keys);
    wfaBody.innerHTML = keys.length === 0
      ? "<tr><td colspan=7 style=color:var(--muted)>Артефакт wfa_validation.json не найден (fail-closed: новые входы закрыты)</td></tr>"
      : keys.map(function(k) {
          const e = stratMap[k] || {};
          const ok = Boolean(e.wfe_passed);
          const inDemoLab = demoLabOn && demoLabList.indexOf(k) !== -1;
          const badgeCls = ok ? "badge-green" : (inDemoLab ? "badge-purple" : "badge-red");
          const badgeTxt = ok ? "✅ PASSED (В БОЮ)" : (inDemoLab ? "🧪 DEMO LAB (В БОЮ)" : "⛔ BLOCKED");
          const hasOos = e.oos_trades != null;
          const r1 = Number(e.oos_avg_r || 0);
          const r2 = Number(e.oos_2x_avg_r || 0);
          return "<tr><td>" + stratLinkHtml(k) + "</td><td><span class=\"badge " + badgeCls + "\">" + badgeTxt + "</span></td><td>" + (hasOos ? e.oos_trades : "<span style=color:var(--muted)>Live-тест</span>") + "</td><td><b>" + (e.oos_pf == null ? "—" : Number(e.oos_pf).toFixed(2)) + "</b></td><td class=" + (hasOos ? (r1 > 0 ? "pos-green" : "pos-red") : "") + ">" + (hasOos ? ((r1 >= 0 ? "+" : "") + r1.toFixed(3) + "R") : "—") + "</td><td class=" + (hasOos ? (r2 > 0 ? "pos-green" : "pos-red") : "") + ">" + (hasOos ? ((r2 >= 0 ? "+" : "") + r2.toFixed(3) + "R") : "—") + "</td><td>" + (e.wfe == null ? "—" : Number(e.wfe).toFixed(2)) + "</td></tr>";
        }).join("");
  }

  // Воронка стратегий 24ч
  const fnl = st.strategy_funnel_24h || {};
  const fMap = fnl.strategies || {};
  const fnlBody = document.getElementById("strategy-funnel-tbody");
  if (fnlBody) {
    const fnlUpd = document.getElementById("funnel-24h-updated");
    if (fnlUpd) fnlUpd.textContent = "Окно 24ч · обновлено: " + (fnl.updated_at || "—");
    const fKeys = Object.keys(fMap);
    fnlBody.innerHTML = fKeys.length === 0
      ? "<tr><td colspan=8 style=color:var(--muted)>Ожидание первого скана...</td></tr>"
      : fKeys.map(function(k) {
          const r = fMap[k] || {};
          return "<tr><td>" + stratLinkHtml(k) + "</td><td>" + (r.scans_eligible ?? 0) + " / " + (r.scans_total ?? 0) + "</td><td>" + (r.candidates ?? 0) + "</td><td>" + (r.blocked_wfa_ml ?? 0) + "</td><td>" + (r.blocked_guard_exchange ?? 0) + "</td><td>" + (r.submitted ?? 0) + "</td><td><b>" + (r.filled_24h ?? 0) + "</b></td><td class=\"wrap-cell\" style=color:var(--muted)>" + escapeHtml(r.last_idle_reason || "—") + "</td></tr>";
        }).join("");
  }

  // Раздельный учёт Demo
  const lsm = st.live_strategy_metrics || {};
  const smMap = lsm.strategies || {};
  const lsmBody = document.getElementById("live-strat-metrics-tbody");
  const leg = lsm.legacy_isolated || {};
  const legLbl = document.getElementById("legacy-isolated-lbl");
  if (legLbl) legLbl.textContent = "Legacy изолировано: " + (leg.trades ?? 0) + " сд. (" + (Number(leg.net_pnl_usd || 0) >= 0 ? "+" : "") + Number(leg.net_pnl_usd || 0).toFixed(2) + " USDT)";
  if (lsmBody) {
    const smKeys = Object.keys(smMap);
    lsmBody.innerHTML = smKeys.length === 0
      ? "<tr><td colspan=8 style=color:var(--muted)>Нет данных раздельного учёта</td></tr>"
      : smKeys.map(function(k) {
          const m = smMap[k] || {};
          const np = Number(m.net_pnl_usd || 0);
          return "<tr><td>" + stratLinkHtml(k) + "<div style=font-size:10.5px;color:var(--muted)>" + escapeHtml(m.horizon_label || "") + "</div></td><td>" + (m.trades ?? 0) + " (" + (m.open_trades ?? 0) + " откр.)</td><td class=" + (np >= 0 ? "pos-green" : "pos-red") + ">" + (np >= 0 ? "+" : "") + np.toFixed(2) + " USDT</td><td>" + Number(m.max_drawdown_usd || 0).toFixed(2) + " USDT</td><td>" + (m.avg_hold_hours == null ? "—" : Number(m.avg_hold_hours).toFixed(1) + " ч") + "</td><td>" + (m.avg_realized_r == null ? "—" : (Number(m.avg_realized_r) >= 0 ? "+" : "") + Number(m.avg_realized_r).toFixed(2) + "R") + "</td><td>" + (m.avg_slippage_bps == null ? "—" : Number(m.avg_slippage_bps).toFixed(1) + " bps") + "</td><td>" + Number(m.total_fees_usd || 0).toFixed(3) + " USDT</td></tr>";
        }).join("");
  }

  const shLab = st.shadow_lab || {};
  const shList = shLab.leaderboard || [];
  const pausedList = stCfg.paused_strategies || [];
  const pausedSet = new Set(pausedList);
  const stratMapWfa = wfaVal.strategies || {};
  const admittedPool = Array.from(new Set([].concat(demoLabOn ? demoLabList : [], Object.keys(stratMapWfa).filter(function(k) { return Boolean((stratMapWfa[k] || {}).wfe_passed); }))));
  const activeCount = admittedPool.filter(function(k) { return !pausedSet.has(k); }).length;
  const dynBadge = document.getElementById("dyn-demo-lab-badge");
  if (dynBadge) {
    dynBadge.className = demoLabOn ? "badge badge-purple" : "badge badge-green";
    dynBadge.textContent = (demoLabOn ? ("🧪 Demo Lab: " + activeCount + " активн.") : ("🛡 WFA Only: " + activeCount + " активн.")) + " + Shadow" + (pausedList.length ? (" · ⏸ " + pausedList.length) : "");
  }
  const dynShTitle = document.getElementById("dyn-shadow-title");
  if (dynShTitle) dynShTitle.textContent = "🧪 Live Shadow (" + (shList.length || activeCount) + " страт. · $1k)";
  const dynSigTitle = document.getElementById("dyn-signals-title");
  if (dynSigTitle) dynSigTitle.textContent = "🎯 Актуальные сигналы (" + activeCount + " активных страт. · " + ((stCfg.core_pairs || []).length || 20) + " пар)";
  const shLbl = document.getElementById("shadow-lab-summary-lbl");
  if (shLbl) shLbl.textContent = "Shadow: " + (shLab.total_open ?? 0) + " откр. / " + (shLab.total_closed ?? 0) + " закр.";
  const shBody = document.getElementById("shadow-lab-tbody");
  if (shBody) {
    shBody.innerHTML = shList.length === 0
      ? "<tr><td colspan=9 style=color:var(--muted)>Ожидание первых сигналов в Live Shadow...</td></tr>"
      : shList.map(function(r) {
          const np = Number(r.net_pnl_usd || 0);
          const up = Number(r.unrealized_pnl_usd || 0);
          const eq = Number(r.pod_equity_usd || 1000);
          return "<tr><td>" + stratLinkHtml(r.strategy_id) + "</td><td class=" + (eq >= 1000 ? "pos-green" : "pos-red") + "><b>$" + eq.toFixed(2) + "</b></td><td>" + (r.open_trades ?? 0) + " / " + (r.closed_trades ?? 0) + "</td><td>" + Number(r.win_rate_pct || 0).toFixed(1) + "%</td><td><b>" + (r.profit_factor == null ? "—" : Number(r.profit_factor).toFixed(2)) + "</b></td><td class=" + (np >= 0 ? "pos-green" : "pos-red") + ">" + (np >= 0 ? "+" : "") + np.toFixed(2) + "$</td><td class=" + (up >= 0 ? "pos-green" : "pos-red") + ">" + (up >= 0 ? "+" : "") + up.toFixed(2) + "$</td><td>" + (r.avg_r == null ? "—" : (Number(r.avg_r) >= 0 ? "+" : "") + Number(r.avg_r).toFixed(2) + "R") + "</td><td>" + Number(r.max_dd_usd || 0).toFixed(2) + "$</td></tr>";
        }).join("");
  }

  // Сборка Единой Матрицы Стратегий (Real Demo + Live Shadow + Sparklines + Вердикт)
  const shById = {};
  shList.forEach(function(r) { shById[r.strategy_id] = r; });
  const sampleByStrat = (window._mlSampleCounts && window._mlSampleCounts.by_strategy) || {};
  const allUnifiedIds = Array.from(new Set([].concat(Object.keys(smMap), Object.keys(shById), demoLabList, Object.keys(stratMapWfa).filter(function(k) { return Boolean((stratMapWfa[k] || {}).wfe_passed); }))));
  window._lastUnifiedRows = allUnifiedIds.map(function(sid) {
    const shR = shById[sid] || {};
    const dmR = smMap[sid] || {};
    const cat = (window._strategyCatalog || {})[sid] || {};
    const wfaOk = Boolean((stratMapWfa[sid] || {}).wfe_passed);
    const inLab = demoLabOn && demoLabList.indexOf(sid) !== -1;
    const isPaused = pausedSet.has(sid);
    const isActive = (wfaOk || inLab) && !isPaused;
    const shPnl = Number(shR.net_pnl_usd || 0);
    const dmPnl = Number(dmR.net_pnl_usd || 0);
    const dmTrades = Number(dmR.trades || 0);
    const shClosed = Number(shR.closed_trades || 0);
    const dmPf = dmR.profit_factor;
    const shPf = shR.profit_factor;
    const mlCnt = Math.max(Number(sampleByStrat[sid] || 0), dmTrades);
    const spark = (dmTrades >= 3 && dmR.sparkline && dmR.sparkline.length >= 2) ? dmR.sparkline : (shR.sparkline || [1000, 1000 + shPnl]);
    return {
      strategy_id: sid,
      timeframe: cat.timeframe || "",
      contour_short: (cat.contour || "").indexOf("Разгон") !== -1 ? "Booster" : "Core",
      wfa_ok: wfaOk,
      in_lab: inLab,
      is_paused: isPaused,
      is_active: isActive,
      ml_samples: mlCnt,
      sh_eq: Number(shR.pod_equity_usd || 1000),
      sh_pnl: shPnl,
      sh_open: Number(shR.open_trades || 0),
      sh_closed: shClosed,
      sh_wr: Number(shR.win_rate_pct || 0),
      sh_pf: shPf,
      sh_r: shR.avg_r,
      dm_pnl: dmPnl,
      dm_wr: Number(dmR.win_rate_pct || 0),
      dm_pf: dmPf,
      dm_trades: dmTrades,
      dm_open: Number(dmR.open_trades || 0),
      dm_slip: dmR.avg_slippage_bps,
      sparkline: spark,
      delta: Number((dmPnl - shPnl).toFixed(2))
    };
  });
  renderUnifiedLeaderboard();
  renderAutoInsights(st, window._lastUnifiedRows);
  renderPortfolioAnalytics(st);

  // Настройки и таблица фактических лимитов (Пространство 4)
  const dlBtn = document.getElementById("btn-toggle-demo-lab");
  if (dlBtn) {
    dlBtn.className = demoLabOn ? "btn-purple btn-sm" : "btn-ghost btn-sm";
    dlBtn.textContent = demoLabOn ? "🧪 Режим Demo Lab: ВКЛЮЧЕН (Нажмите, чтобы оставить только WFA)" : "🛡 Режим Demo Lab: ВЫКЛЮЧЕН (Нажмите для включения полигона)";
  }
  const limTbody = document.getElementById("cfg-effective-limits-tbody");
  if (limTbody) {
    limTbody.innerHTML =
      "<tr><td><b>Допуск стратегий</b></td><td>Только WFA PASSED</td><td>" + (demoLabOn ? "<span class=\"badge badge-purple\">WFA + Demo Lab (" + activeCount + " страт.)</span>" : "<span class=\"badge badge-green\">Строго WFA PASSED (" + activeCount + " страт.)</span>") + "</td></tr>" +
      "<tr><td><b>Слоты Автотрейдинга Core</b></td><td>" + (effLim.core_configured_max ?? stCfg.core_max_positions ?? 4) + " поз.</td><td><b>" + (effLim.core_open ?? 0) + " откр.</b> из <b>" + (effLim.core_effective_max ?? 4) + "</b>" + (demoLabOn ? " (расширено Demo Lab)" : "") + "</td></tr>" +
      "<tr><td><b>Слоты Разгона Booster</b></td><td>" + (effLim.booster_configured_max ?? 2) + " поз.</td><td><b>" + (effLim.booster_open ?? 0) + " откр.</b> из <b>" + (effLim.booster_effective_max ?? 2) + "</b>" + (demoLabOn ? " (расширено Demo Lab)" : "") + "</td></tr>" +
      "<tr><td><b>Общий лимит одновременных позиций</b></td><td>До " + ((effLim.core_configured_max ?? 4) + (effLim.booster_configured_max ?? 2)) + " поз.</td><td><b>" + (effLim.portfolio_max_concurrent ?? "—") + " поз.</b> (свободно: " + (effLim.portfolio_slots_left ?? "—") + ")</td></tr>" +
      "<tr><td><b>Совокупный риск портфеля</b></td><td>До 6% капитала</td><td><b>$" + Number(effLim.portfolio_risk_used_usd || 0).toFixed(0) + "</b> из <b>$" + Number(effLim.portfolio_risk_cap_usd || 0).toFixed(0) + "</b> (потолок " + (effLim.portfolio_risk_cap_pct ?? 6) + "%)</td></tr>" +
      "<tr><td><b>Расчёт капитала на сделку</b></td><td>Изолированный субаккаунт</td><td>" + escapeHtml(effLim.capital_note || "Расчётный капитал $1,000/страт.") + "</td></tr>";
  }

  // Макро-режим волатильности (Coarse HMM) и Funding Carry (Пространство 3)
  const cReg = sc.coarse_regime_gate || sc.coarse_regime || {};
  const crBadge = document.getElementById("coarse-regime-badge");
  const crBox = document.getElementById("coarse-regime-box");
  if (crBadge && crBox) {
    const rName = String(cReg.regime || cReg.vol_regime || "");
    const rMult = cReg.size_multiplier ?? cReg.risk_multiplier;
    if (rName) {
      crBadge.className = (rName.indexOf("PANIC") !== -1 || rName.indexOf("EXTREME") !== -1 || rName.indexOf("HIGH") !== -1 || cReg.allow_new_entries === false) ? "badge badge-amber" : "badge badge-green";
      crBadge.textContent = rName + (rMult != null ? (" · " + Number(rMult).toFixed(2) + "x") : "");
      crBox.innerHTML =
        "<div>Состояние рынка 4h: <b>" + escapeHtml(rName) + "</b>" + (cReg.vol_regime ? (" (" + escapeHtml(cReg.vol_regime) + ")") : "") + " · Множитель риска: <b>" + Number(rMult ?? 1).toFixed(2) + "x</b></div>" +
        "<div style=color:var(--muted);margin-top:3px>" + escapeHtml(cReg.reason || cReg.note || "Оценка скрытой марковской модели волатильности BTC/ETH 4h.") + "</div>";
    } else {
      crBadge.className = "badge badge-blue";
      crBadge.textContent = "Активен (1.0x)";
      crBox.textContent = "Штатный режим волатильности. Нажмите «🔍 Скан» для обновления оценки 4h-режима BTC/ETH.";
    }
  }
  const rawCarryList = sc.carry_opportunities || [];
  const carryList = rawCarryList.filter(function(co) {
    return !co.action || co.action === "OPEN_CARRY" || co.action === "HOLD" || Number(co.annualized_apr_pct ?? co.net_apr_pct ?? co.apr_pct ?? 0) >= 12.0;
  });
  const carryBadge = document.getElementById("carry-count-badge");
  const carryBody = document.getElementById("carry-opportunities-tbody");
  if (carryBadge) carryBadge.textContent = carryList.length + " пар";
  if (carryBody) {
    carryBody.innerHTML = carryList.length === 0
      ? "<tr><td colspan=5 style=color:var(--muted)>В текущем скане нет дельта-нейтральных связок с повышенной ставкой фандинга (порог APR ≥ 12%).</td></tr>"
      : carryList.slice(0, 8).map(function(co) {
          const frRaw = co.avg_funding_3_8h != null ? co.avg_funding_3_8h : co.funding_rate_8h;
          const frPct = Number(frRaw != null ? frRaw * 100 : (co.funding_rate_pct || 0));
          const apr = Number(co.annualized_apr_pct ?? co.net_apr_pct ?? co.apr_pct ?? 0);
          const basis = Number(co.basis_pct ?? 0);
          const actLbl = co.action === "OPEN_CARRY" ? "Spot + Short Perp" : (co.action || "Spot + Short Perp");
          return "<tr><td><b>" + escapeHtml(co.symbol) + "</b></td><td class=" + (frPct >= 0 ? "pos-green" : "pos-red") + ">" + (frPct >= 0 ? "+" : "") + frPct.toFixed(4) + "%</td><td class=pos-green><b>+" + apr.toFixed(1) + "% APR</b></td><td>" + (basis >= 0 ? "+" : "") + basis.toFixed(3) + "%</td><td><span class=\"badge badge-green\">" + escapeHtml(actLbl) + "</span></td></tr>";
        }).join("");
  }

  // Статус сервиса и пульс контуров
  const hNow = st.health || {};
  const svcB = document.getElementById("stage-service-badge");
  if (svcB) {
    const isScanRun = Boolean((hNow.scan || {}).running);
    svcB.title = hNow.entry_pause_reason || "";
    if (!hNow.ok) {
      svcB.className = "badge badge-amber";
      svcB.textContent = isScanRun ? "⏳ Прогрев..." : "⚠️ Требует внимания";
    } else if (hNow.entry_paused) {
      svcB.className = "badge badge-amber";
      svcB.textContent = "⏸ Входы на паузе";
    } else if (isScanRun) {
      svcB.className = "badge badge-blue";
      svcB.textContent = "🔍 Сканирует рынок";
    } else {
      svcB.className = "badge badge-green";
      svcB.textContent = "🟢 Работает штатно";
    }
  }
  const verB = document.getElementById("stage-version-badge");
  if (verB && hNow.version) verB.textContent = "v" + hNow.version;
  const next4hEl = document.getElementById("stage-next-4h-timer");
  if (next4hEl) {
    const nowU = new Date();
    const utcMinOfDay = nowU.getUTCHours() * 60 + nowU.getUTCMinutes();
    const minSince4h = utcMinOfDay % 240;
    const minLeft1h = 60 - nowU.getUTCMinutes();
    if (minSince4h <= 30) {
      next4hEl.textContent = "🟢 Активно 30-мин окно 4h T1 (ост. " + (30 - minSince4h) + "м) · до 1h-свечи: " + minLeft1h + "м";
      next4hEl.style.color = "#34d399";
    } else {
      const leftMin = 240 - minSince4h;
      next4hEl.textContent = "⏳ До 4h-окна: " + Math.floor(leftMin / 60) + "ч " + (leftMin % 60) + "м · до закрытия 1h-свечи: " + minLeft1h + "м";
      next4hEl.style.color = "#38bdf8";
    }
  }
  const t1F = fMap.T1_DONCHIAN_TSMOM || {};
  const t1M = smMap.T1_DONCHIAN_TSMOM || {};
  if (document.getElementById("stage-t1-reason")) {
    const t1Reason = t1F.last_idle_reason || "Ожидание первого скана";
    document.getElementById("stage-t1-reason").textContent = t1Reason;
    const t1B = document.getElementById("stage-t1-badge");
    if (t1B) {
      if ((t1M.open_trades || 0) > 0) { t1B.className = "badge badge-green"; t1B.textContent = "🟢 В позиции (" + t1M.open_trades + ")"; }
      else if (t1Reason.indexOf("Вне 30-мин") !== -1) { t1B.className = "badge badge-blue"; t1B.textContent = "⏳ Ждёт 4h-окно"; }
      else if (t1Reason.indexOf("Guard") !== -1 || t1Reason.indexOf("Отклон") !== -1) { t1B.className = "badge badge-amber"; t1B.textContent = "🛡 Фильтр"; }
      else { t1B.className = "badge badge-green"; t1B.textContent = "🔍 Ищет пробой"; }
    }
    document.getElementById("stage-t1-stats").textContent = "24ч: окон " + (t1F.scans_eligible ?? 0) + "/" + (t1F.scans_total ?? 0) + " · кандидатов " + (t1F.candidates ?? 0) + " · отправлено " + (t1F.submitted ?? 0) + " · сделки T1: " + (t1M.trades ?? 0) + " (" + (Number(t1M.net_pnl_usd || 0) >= 0 ? "+" : "") + Number(t1M.net_pnl_usd || 0).toFixed(2) + "$)";
  }
  const b1F = fMap.B1_SQUEEZE_BREAKOUT || {};
  const b1M = smMap.B1_SQUEEZE_BREAKOUT || {};
  if (document.getElementById("stage-b1-reason")) {
    const b1Reason = b1F.last_idle_reason || "Ожидание первого скана";
    document.getElementById("stage-b1-reason").textContent = b1Reason;
    const b1B = document.getElementById("stage-b1-badge");
    if (b1B) {
      if ((b1M.open_trades || 0) > 0) { b1B.className = "badge badge-green"; b1B.textContent = "🟢 В позиции (" + b1M.open_trades + ")"; }
      else if (b1Reason.indexOf("NoWeekendChop") !== -1) { b1B.className = "badge badge-amber"; b1B.textContent = "🌙 Пауза выходных"; }
      else if (b1Reason.indexOf("Guard") !== -1 || b1Reason.indexOf("Отклон") !== -1) { b1B.className = "badge badge-amber"; b1B.textContent = "🛡 Фильтр"; }
      else { b1B.className = "badge badge-purple"; b1B.textContent = "🔍 Ищет сжатие"; }
    }
    document.getElementById("stage-b1-stats").textContent = "24ч: окон " + (b1F.scans_eligible ?? 0) + "/" + (b1F.scans_total ?? 0) + " · кандидатов " + (b1F.candidates ?? 0) + " · отправлено " + (b1F.submitted ?? 0) + " · сделки B1: " + (b1M.trades ?? 0) + " (" + (Number(b1M.net_pnl_usd || 0) >= 0 ? "+" : "") + Number(b1M.net_pnl_usd || 0).toFixed(2) + "$)";
  }
  const shBadge = document.getElementById("stage-shadow-badge");
  const shReason = document.getElementById("stage-shadow-reason");
  const shStats = document.getElementById("stage-shadow-stats");
  if (shBadge && shReason && shStats) {
    const shOpen = Number(shLab.total_open || 0);
    const shClosed = Number(shLab.total_closed || 0);
    const shBoard = shLab.leaderboard || [];
    shBadge.className = shOpen > 0 ? "badge badge-green" : "badge badge-purple";
    shBadge.textContent = shOpen + " откр. / " + shClosed + " закр.";
    if (shBoard.length > 0) {
      const top = shBoard[0];
      const topPnl = Number(top.net_pnl_usd || 0);
      shReason.innerHTML = "Лидер: " + stratLinkHtml(top.strategy_id) + " (" + (topPnl >= 0 ? "+" : "") + topPnl.toFixed(2) + "$ · WR " + Number(top.win_rate_pct || 0).toFixed(0) + "%)";
    } else {
      shReason.textContent = "Ожидание первых сигналов Shadow Lab...";
    }
    shStats.textContent = "Стратегий в рейтинге: " + shBoard.length + " · Риск: $" + (shLab.risk_per_trade_usd ?? 15) + "/сд. · Без конфликта тикеров";
  }

  renderEquitySvg(b.equity_curve || [1000, bLive], b.floor_usd || 920, b.high_water_mark || 1000, bLive);

  // Пульт Автопилотов
  const ap = st.autopilot || null;
  const bOn = Boolean(ap && ap.booster_enabled);
  const cOn = Boolean(ap && ap.core_enabled);
  const cfg = st.settings || {};
  if (!hasSnapshot) {
    document.getElementById("deck-b-eq").textContent = "—";
    document.getElementById("deck-b-phase").textContent = "—";
    document.getElementById("deck-b-risk").textContent = "—";
    const bSlotsEl = document.getElementById("deck-b-slots");
    if (bSlotsEl) bSlotsEl.textContent = "—";
    const cSlotsEl = document.getElementById("deck-c-slots");
    if (cSlotsEl) cSlotsEl.textContent = "—";
  } else {
    document.getElementById("deck-b-eq").textContent = "$" + bLive.toFixed(2);
    document.getElementById("deck-b-phase").textContent = "Фаза " + (b.phase_num || 1) + " (дно $" + Number(b.floor_usd || 920).toFixed(0) + ")";
    document.getElementById("deck-b-risk").textContent = "$" + Number(b.effective_risk_usd ?? 0).toFixed(2) + " (" + (b.effective_risk_pct ?? 0) + "%)";
    const bSlotsEl = document.getElementById("deck-b-slots");
    if (bSlotsEl) bSlotsEl.textContent = (effLim.booster_open ?? 0) + " / " + (effLim.booster_effective_max ?? 12) + (effLim.demo_lab_enabled ? " (Lab)" : "");
    const cSlotsEl = document.getElementById("deck-c-slots");
    if (cSlotsEl) cSlotsEl.textContent = (effLim.core_open ?? 0) + " / " + (effLim.core_effective_max ?? cfg.core_max_positions ?? 4) + (effLim.demo_lab_enabled ? " (Demo Lab)" : "");
  }
  document.getElementById("deck-b-cycles").textContent = ap ? String(ap.booster_cycles_done || 0) : "—";
  document.getElementById("deck-c-lev").textContent = (cfg.max_leverage || 3) + "x";
  document.getElementById("deck-c-cycles").textContent = ap ? String(ap.core_cycles_done || 0) : "—";

  const badgeB = document.getElementById("badge-booster-state");
  const btnB = document.getElementById("btn-toggle-booster");
  const badgeC = document.getElementById("badge-core-state");
  const btnC = document.getElementById("btn-toggle-core");
  const masterBadge = document.getElementById("master-status-badge");
  const summaryEl = document.getElementById("deck-active-summary");
  if (!ap) {
    badgeB.className = "badge badge-blue";
    badgeB.textContent = "Загрузка…";
    badgeC.className = "badge badge-blue";
    badgeC.textContent = "Загрузка…";
    masterBadge.className = "badge badge-blue";
    masterBadge.textContent = "⏳ Загрузка…";
    summaryEl.style.color = "#94a3b8";
    summaryEl.textContent = "Загрузка состояния…";
  } else {
    document.getElementById("card-booster").className = bOn ? "strat-card active-booster" : "strat-card";
    badgeB.className = bOn ? "badge badge-green" : "badge badge-amber";
    badgeB.textContent = bOn ? "ВКЛЮЧЕН" : "ВЫКЛЮЧЕН";
    btnB.className = bOn ? "btn-big-toggle btn-success" : "btn-big-toggle btn-purple";
    btnB.textContent = bOn ? "🟢 АВТОПИЛОТ РАЗГОНА: АКТИВЕН" : "🚀 ВКЛЮЧИТЬ АВТОПИЛОТ РАЗГОНА";

    document.getElementById("card-core").className = cOn ? "strat-card active-core" : "strat-card";
    badgeC.className = cOn ? "badge badge-green" : "badge badge-amber";
    badgeC.textContent = cOn ? "ВКЛЮЧЕН" : "ВЫКЛЮЧЕН";
    btnC.className = cOn ? "btn-big-toggle btn-success" : "btn-big-toggle btn-primary";
    btnC.textContent = cOn ? "🟢 АВТОТРЕЙДИНГ CORE: АКТИВЕН" : "🎯 ВКЛЮЧИТЬ АВТОТРЕЙДИНГ CORE";

    if (bOn && cOn) {
      masterBadge.className = "badge badge-green";
      masterBadge.textContent = "🤖 ОБА: Разгон + Core";
      summaryEl.style.color = "#34d399";
      summaryEl.textContent = "Работают ОБА: 🚀 Разгон + 🎯 Core";
    } else if (bOn) {
      masterBadge.className = "badge badge-purple";
      masterBadge.textContent = "🚀 Активен Разгон";
      summaryEl.style.color = "#c4b5fd";
      summaryEl.textContent = "Работает только 🚀 Разгон";
    } else if (cOn) {
      masterBadge.className = "badge badge-blue";
      masterBadge.textContent = "🎯 Активен Core";
      summaryEl.style.color = "#38bdf8";
      summaryEl.textContent = "Работает только 🎯 Автотрейдинг Core";
    } else {
      masterBadge.className = "badge badge-amber";
      masterBadge.textContent = "⏸ Автопилоты: ПАУЗА";
      summaryEl.style.color = "#fbbf24";
      summaryEl.textContent = "Все автопилоты на паузе";
    }
  }
  document.getElementById("deck-next-timer").textContent = !ap ? "—" : ((bOn || cOn) ? ((ap.next_in_sec || 0) + " сек") : "На паузе");
  const topStopBtn = document.getElementById("btn-stop-all-top");
  if (topStopBtn) {
    if (bOn || cOn) {
      topStopBtn.disabled = false;
      topStopBtn.className = "btn-warning btn-sm";
      topStopBtn.textContent = "⏸ Пауза";
    } else {
      topStopBtn.disabled = true;
      topStopBtn.className = "btn-ghost btn-sm";
      topStopBtn.textContent = ap ? "⏸ На паузе" : "⏳ Загрузка…";
    }
  }
  const guardErr = ((st.health || {}).guard || {}).last_error || "";
  const sgObj = st.smart_guard || null;
  const sgOn = Boolean(sgObj && sgObj.enabled);
  const gBadge = document.getElementById("badge-guard-state");
  if (gBadge) {
    if (guardErr) { gBadge.className = "badge badge-red"; gBadge.textContent = "⚠️ Smart Guard: ОШИБКА"; }
    else if (!sgObj) { gBadge.className = "badge badge-blue"; gBadge.textContent = "⏳ Smart Guard: Загрузка…"; }
    else if (!sgOn) { gBadge.className = "badge badge-amber"; gBadge.textContent = "⏸ Smart Guard ВЫКЛ"; }
    else { gBadge.className = "badge badge-green"; gBadge.textContent = "🛡 Smart Guard АКТИВЕН"; }
  }
  const kpiGSub = document.getElementById("kpi-guard-sub");
  if (kpiGSub) {
    kpiGSub.textContent = guardErr ? "⚠️ Ошибка Smart Guard" : (!sgObj ? "Загрузка статуса защиты…" : (sgOn ? "Защита Ratchet + SL/TP активна" : "⏸ Smart Guard выключен"));
  }
  const ivSel = document.getElementById("autopilot-interval");
  if (ap && document.activeElement !== ivSel && ap.interval_sec) ivSel.value = String(ap.interval_sec);

  // Компактная полоса активных позиций (чипы)
  const stickyBanner = document.getElementById("sticky-pos-banner");
  const chipsEl = document.getElementById("sticky-pos-chips");
  if (posList.length > 0 && stickyBanner && chipsEl) {
    stickyBanner.classList.add("visible");
    chipsEl.innerHTML = posList.map(function(p) {
      const u = Number(p.unrealisedPnl || 0);
      const rawS = String(p.strategy_id || "");
      const cleanS = rawS.indexOf(":") !== -1 ? rawS.split(":")[1] : rawS;
      const sideLbl = p.side === "Buy" ? "LONG" : "SHORT";
      return "<div class=\"pos-chip\"><b>" + escapeHtml(p.symbol) + "</b> <span class=" + (p.side === "Buy" ? "pos-green" : "pos-red") + ">" + sideLbl + "</span> <span class=" + (u >= 0 ? "pos-green" : "pos-red") + ">" + (u >= 0 ? "+" : "") + u.toFixed(2) + "$</span>" +
        (cleanS && cleanS !== "UNATTRIBUTED" && cleanS !== "MANUAL" ? (" <span style=color:var(--muted)>·</span> " + stratLinkHtml(cleanS)) : "") + "</div>";
    }).join("");
  } else if (stickyBanner) {
    stickyBanner.classList.remove("visible");
  }
  if (posList.length > window._prevPosCount) playAlertTone(920, 220);
  window._prevPosCount = posList.length;

  const sqList = st.oi_squeeze || [];
  const aPlusCount = sqList.filter(function(x) { return x.grade === "A+"; }).length;
  if (aPlusCount > window._prevAPlusCount) playAlertTone(1040, 180);
  window._prevAPlusCount = aPlusCount;

  const allSigs = [].concat(sc.approved_signals || [], sc.rejected_signals || []);
  const cList = st.closed_pnl || [];
  document.getElementById("cnt-booster").textContent = "A+: " + aPlusCount;
  document.getElementById("cnt-signals").textContent = activeCount + " активн.";
  document.getElementById("cnt-pos").textContent = oc.positions + " поз.";
  document.getElementById("cnt-ws").textContent = String(ws.symbols_live || 0);
  document.getElementById("cnt-scr").textContent = allSigs.length + " сигн.";
  const totHist = ps ? Number(ps.total_records_count || cList.length) : cList.length;
  document.getElementById("cnt-hist").textContent = totHist > cList.length ? (cList.length + "/" + totHist) : String(cList.length);
  const hLimLbl = document.getElementById("history-limit-lbl");
  if (hLimLbl) hLimLbl.textContent = totHist > cList.length ? ("Показано последние " + cList.length + " из " + totHist + " записей (7д)") : ("Всего записей за 7д: " + totHist);

  // Таблица OI Squeeze (без кнопок ручного входа)
  const sqBody = document.getElementById("oi-squeeze-tbody");
  if (sqBody) {
    if (sqList.length === 0) {
      sqBody.innerHTML = "<tr><td colspan=11 style=text-align:center;color:var(--muted);padding:14px>Нажмите «🔍 Скан» для расчёта деривативных аномалий...</td></tr>";
    } else {
      sqBody.innerHTML = sqList.map(function(s) {
        const side = s.side || (s.direction === "LONG" ? "Buy" : "Sell");
        const gCls = s.grade === "A+" ? "badge-green" : (s.grade === "A" ? "badge-blue" : "badge-amber");
        const oiCls = s.oi_delta_45m_pct >= 0 ? "pos-green" : "pos-red";
        const tpVal = s.take_profit || s.take_profit_2 || s.take_profit_1;
        return "<tr><td><b>" + escapeHtml(s.symbol) + "</b></td><td><b>" + escapeHtml(s.setup_type) + "</b></td><td><span class=\"badge " + gCls + "\">" + escapeHtml(s.grade) + " (" + escapeHtml(s.score) + ")</span></td><td class=" + (side === "Buy" ? "pos-green" : "pos-red") + ">" + escapeHtml(s.direction || (side === "Buy" ? "LONG" : "SHORT")) + "</td><td>" + fmtPrice(s.entry_price) + "</td><td class=" + oiCls + ">" + (s.oi_delta_45m_pct >= 0 ? "+" : "") + escapeHtml(s.oi_delta_45m_pct) + "% ($" + escapeHtml(s.oi_value_m) + "M)</td><td>" + escapeHtml(s.funding_rate_pct) + "%</td><td class=" + (s.obi_top5_pct >= 0 ? "pos-green" : "pos-red") + ">" + (s.obi_top5_pct >= 0 ? "+" : "") + escapeHtml(s.obi_top5_pct) + "%</td><td>" + fmtPrice(s.tp1_price) + " / <b>" + fmtPrice(tpVal) + "</b></td><td>" + fmtPrice(s.stop_loss) + "</td><td class=\"wrap-cell\" style=font-size:11px;color:var(--muted)>" + escapeHtml(s.rationale) + "</td></tr>";
      }).join("");
    }
  }

  if (!hasSnapshot && !ws.msg_count) {
    document.getElementById("kpi-ws").textContent = "Загрузка…";
    document.getElementById("kpi-ws-sub").textContent = "Загрузка потока";
  } else {
    document.getElementById("kpi-ws").textContent = Number(ws.msg_count || 0).toLocaleString() + " тиков";
    document.getElementById("kpi-ws-sub").textContent = "Активных пар L2: " + (ws.symbols_live || 0) + "/" + (ws.symbols_total || "—");
  }
  const wsB = document.getElementById("ws-badge");
  wsB.className = ws.connected ? "badge badge-blue" : "badge badge-amber";
  wsB.textContent = ws.connected ? ("📡 WS: " + (ws.symbols_live || 0) + " пар") : "📡 WS: реконнект";
  const lc = st.limit_chaser || {};
  const chB = document.getElementById("chaser-badge");
  if (chB) {
    if (!lc.enabled) {
      chB.className = "badge badge-amber";
      chB.textContent = "💎 Maker: ВЫКЛ";
    } else {
      chB.className = "badge badge-green";
      chB.textContent = "💎 Maker: " + (lc.maker_rate_pct == null ? "0%" : lc.maker_rate_pct + "%");
    }
  }

  const bReg = st.btc_regime || {};
  window._rgCfg = st.regime_guard_config || {};
  const regB = document.getElementById("btc-regime-badge");
  if (regB) {
    regB.textContent = bReg.label || "⚖️ BTC: NEUTRAL";
    regB.title = bReg.reason || "";
    if (bReg.state === "DUMP_GUARD") regB.className = "badge badge-red";
    else if (bReg.state === "PUMP_GUARD" || bReg.state === "BULL_TREND") regB.className = "badge badge-green";
    else if (bReg.state === "BEAR_TREND") regB.className = "badge badge-amber";
    else regB.className = "badge badge-blue";
  }

  const sg = st.smart_guard || {};
  const mp = st.manual_prefs || {};
  const symSel = document.getElementById("manual-symbol");
  if (symSel && symSel.options.length === 0 && cfg.core_pairs) {
    cfg.core_pairs.forEach(function(s) {
      const o = document.createElement("option");
      o.value = s;
      o.textContent = s;
      symSel.appendChild(o);
    });
    if (mp.symbol) symSel.value = mp.symbol;
  }
  if (!window._prefsHydrated) {
    window._prefsHydrated = true;
    document.getElementById("sg-enabled").value = sg.enabled ? "1" : "0";
    document.getElementById("sg-split").value = sg.split_tp_enabled ? "1" : "0";
    if (sg.breakeven_trigger_pct !== undefined) document.getElementById("sg-be-pct").value = sg.breakeven_trigger_pct;
    if (sg.trailing_step_pct !== undefined) document.getElementById("sg-trail-pct").value = sg.trailing_step_pct;
    if (cfg.max_leverage && document.getElementById("cfg-leverage")) document.getElementById("cfg-leverage").value = cfg.max_leverage;
    if (cfg.core_max_positions) document.getElementById("core-max-pos").value = cfg.core_max_positions;
    if (cfg.core_min_prob_pct) document.getElementById("core-min-prob").value = cfg.core_min_prob_pct;
    const rgc = st.regime_guard_config || {};
    if (rgc.enabled !== undefined) document.getElementById("rg-enabled").value = rgc.enabled ? "1" : "0";
    if (rgc.max_same_sector) document.getElementById("rg-max-sector").value = rgc.max_same_sector;
    if (rgc.max_same_direction_total) document.getElementById("rg-max-dir").value = rgc.max_same_direction_total;
    if (rgc.time_stop_enabled !== undefined) document.getElementById("ts-enabled").value = rgc.time_stop_enabled ? "1" : "0";
    if (rgc.time_stop_minutes) document.getElementById("ts-minutes").value = rgc.time_stop_minutes;
    const lcc = st.limit_chaser || {};
    if (document.getElementById("lc-mode")) {
      document.getElementById("lc-mode").value = !lcc.enabled ? "off" : (lcc.strict_post_only ? "strict" : "hybrid");
    }
    updateManualCalculator();
  }

  window._allLogs = st.logs || [];
  renderLogs();

  const pBody = document.getElementById("positions-tbody");
  pBody.innerHTML = posList.length === 0
    ? "<tr><td colspan=13 style=text-align:center;color:var(--muted);padding:16px>Нет открытых позиций.</td></tr>"
    : buildPositionsRows(posList);

  const oBody = document.getElementById("orders-tbody");
  oBody.innerHTML = ordList.length === 0
    ? "<tr><td colspan=8 style=text-align:center;color:var(--muted);padding:14px>Нет активных ордеров.</td></tr>"
    : ordList.map(function(o) {
        const rawPx = Number(o.price || 0);
        const trigPx = Number(o.triggerPrice || 0);
        const dispPx = rawPx > 0 ? fmtPrice(rawPx) : (trigPx > 0 ? (fmtPrice(trigPx) + " <span style=color:var(--muted);font-size:10.5px>(триггер)</span>") : "<span style=color:var(--muted)>Рыночная</span>");
        const stopT = String(o.stopOrderType || "").trim();
        let purpose = "<span class=\"badge badge-amber\">📥 Лимитный вход</span>";
        if (stopT.toLowerCase().indexOf("stop") !== -1) {
          purpose = "<span class=\"badge badge-red\">🛑 Stop Loss</span>";
        } else if (stopT.toLowerCase().indexOf("take") !== -1 || stopT.toLowerCase().indexOf("profit") !== -1) {
          purpose = "<span class=\"badge badge-green\">🎯 Take Profit</span>";
        } else if (stopT && stopT.toLowerCase() !== "unknown") {
          purpose = "<span class=\"badge badge-purple\">🛡 " + escapeHtml(stopT) + "</span>";
        } else if (o.reduceOnly) {
          purpose = "<span class=\"badge badge-blue\">🎯 TP1 50% (Reduce-Only)</span>";
        }
        return "<tr><td><b>" + escapeHtml(o.symbol) + "</b></td><td class=" + (o.side === "Buy" ? "pos-green" : "pos-red") + ">" + escapeHtml(o.side) + "</td><td>" + purpose + "</td><td><b>" + escapeHtml(o.qty) + "</b></td><td><b>" + dispPx + "</b></td><td>" + escapeHtml(o.orderStatus) + "</td><td style=font-family:monospace>" + escapeHtml((o.orderId || "").slice(0, 10)) + "</td><td><button type=\"button\" class=\"btn-danger btn-xs\" data-action=\"cancel_ord\" data-account=\"" + escapeHtml(o.account || "autotrade") + "\" data-symbol=\"" + escapeHtml(o.symbol) + "\" data-oid=\"" + escapeHtml(o.orderId || "") + "\">🗑 Отменить</button></td></tr>";
      }).join("");

  // WebSocket L2 (чистая аналитика микроструктуры без ручных кнопок)
  const wsMetrics = ws.metrics || [];
  document.getElementById("ws-metrics-tbody").innerHTML = wsMetrics.length === 0
    ? "<tr><td colspan=8 style=text-align:center;color:var(--muted);padding:14px>Ожидание прогрева стаканов WebSocket L2...</td></tr>"
    : wsMetrics.map(function(m) {
        const obiCls = m.obi_top5_pct >= 0 ? "pos-green" : "pos-red";
        const cvdCls = m.cvd_usd >= 0 ? "pos-green" : "pos-red";
        return "<tr><td><b>" + escapeHtml(m.symbol) + "</b></td><td>" + fmtPrice(m.mid_price) + " / <span style=color:#38bdf8>" + fmtPrice(m.vamp_price) + "</span></td><td>" + escapeHtml(m.spread_bps) + "</td><td class=" + obiCls + ">" + (m.obi_top5_pct >= 0 ? "+" : "") + escapeHtml(m.obi_top5_pct) + "%</td><td class=" + cvdCls + ">" + (m.cvd_usd >= 0 ? "+$" : "-$") + Math.abs(m.cvd_usd).toLocaleString() + "</td><td>" + escapeHtml(m.flow_imbalance_pct) + "% (" + escapeHtml(m.trades_count) + ")</td><td>" + escapeHtml(m.largest_wall_age_sec) + "с</td><td>" + escapeHtml(m.long_liq_usd) + "$ / " + escapeHtml(m.short_liq_usd) + "$</td></tr>";
      }).join("");

  const liqs = ws.recent_liquidations || [];
  document.getElementById("ws-liq-tbody").innerHTML = liqs.length === 0
    ? "<tr><td colspan=5 style=color:var(--muted);text-align:center;padding:14px>Поток allLiquidation активен — ожидаем крупные ликвидации...</td></tr>"
    : liqs.map(function(l) { return "<tr><td>" + escapeHtml(l.time) + "</td><td><b>" + escapeHtml(l.symbol) + "</b></td><td class=" + (String(l.side || "").includes("LONG") ? "pos-red" : "pos-green") + ">" + escapeHtml(l.side) + "</td><td>" + fmtPrice(l.price) + "</td><td><b>$" + Number(l.usd).toLocaleString() + "</b></td></tr>"; }).join("");

  // Актуальные сигналы (с расчётным R:R и типом ордера вместо кнопок ручного входа)
  document.getElementById("signals-tbody").innerHTML = allSigs.length === 0
    ? "<tr><td colspan=9 style=text-align:center;color:var(--muted);padding:14px>Нажмите «🔍 Скан» для расчёта свежих сигналов</td></tr>"
    : allSigs.map(function(s) {
        const side = s.side || (s.direction === "LONG" ? "Buy" : "Sell");
        const isRej = String(s.debate_verdict || "").toUpperCase() === "REJECTED";
        const verdBadge = isRej ? "<span class=\"badge badge-red\">REJECTED</span>" : "<span class=\"badge badge-green\">" + escapeHtml(s.debate_verdict || "APPROVED") + "</span>";
        const tpVal = Number(s.take_profit || s.take_profit_2 || s.take_profit_1 || 0);
        const epVal = Number(s.entry_price || 0);
        const slVal = Number(s.stop_loss || 0);
        const riskDist = Math.abs(epVal - slVal);
        const rrVal = (epVal > 0 && tpVal > 0 && riskDist > 0) ? (Math.abs(tpVal - epVal) / riskDist) : null;
        const oType = s.order_type || "Market";
        return "<tr><td><b>" + escapeHtml(s.symbol) + "</b></td><td>" + stratLinkHtml(s.strategy_id || s.strategy_name, s.strategy_name || s.strategy_id) + "</td><td class=" + (side === "Buy" ? "pos-green" : "pos-red") + ">" + escapeHtml(s.direction || (side === "Buy" ? "LONG" : "SHORT")) + "</td><td>" + fmtPrice(epVal) + "</td><td>" + fmtPrice(slVal) + "</td><td>" + fmtPrice(tpVal) + "</td><td><b>" + (rrVal == null ? "—" : ("1:" + rrVal.toFixed(1))) + "</b> · <span style=color:var(--muted)>" + escapeHtml(oType) + "</span></td><td><b>" + (Number(s.ml_win_probability || 0) * 100).toFixed(1) + "%</b></td><td>" + verdBadge + "</td></tr>";
      }).join("");

  // Скринер «Монеты в игре» (без кнопок ручной сделки)
  const scrList = sc.screener_top || [];
  document.getElementById("screener-tbody").innerHTML = scrList.length === 0
    ? "<tr><td colspan=8 style=text-align:center;color:var(--muted);padding:14px>Нажмите «🔍 Скан» для расчёта рейтинга монет в игре</td></tr>"
    : scrList.map(function(r) {
        const livePx = Number(window._priceMap[r.symbol] || r.last_price || 0);
        return "<tr><td><b>" + escapeHtml(r.symbol) + "</b></td><td>" + fmtPrice(livePx) + "</td><td><span class=\"badge " + (r.passed ? "badge-green" : "badge-amber") + "\">" + (r.passed ? "IN PLAY" : "WAIT") + "</span></td><td><b>" + Number(r.in_play_score || 0).toFixed(2) + "</b></td><td>" + Number(r.rvol || 0).toFixed(2) + "x</td><td>" + Number(r.natr_pct || 0).toFixed(2) + "%</td><td>" + Number(r.spread_pct || 0).toFixed(4) + "%</td><td>" + escapeHtml(r.mtf_bias || "NEUTRAL") + "</td></tr>";
      }).join("");

  // Радар X (Twitter) & Новости (без кнопок ручной сделки)
  const xn = st.x_news || {};
  window._xNewsEnabled = xn.enabled !== false;
  const xnB = document.getElementById("x-news-badge");
  if (xnB) {
    xnB.textContent = xn.global_label || "🐦 X/News: NEUTRAL";
    if (xn.global_state === "PANIC") xnB.className = "badge badge-red";
    else if (xn.global_state === "BULLISH") xnB.className = "badge badge-green";
    else if (xn.global_state === "BEARISH") xnB.className = "badge badge-amber";
    else xnB.className = "badge badge-blue";
  }
  const xnItems = xn.items || [];
  const cntXnEl = document.getElementById("cnt-xnews");
  if (cntXnEl) cntXnEl.textContent = String(xnItems.length);

  if (document.getElementById("xn-score")) {
    const gSc = Number(xn.global_score || 0);
    const scEl = document.getElementById("xn-score");
    scEl.textContent = (gSc > 0 ? "+" : "") + gSc.toFixed(1);
    scEl.className = "kpi-mini-val " + (gSc >= 10 ? "pos-green" : (gSc <= -10 ? "pos-red" : ""));
    document.getElementById("xn-state").textContent = xn.global_label || "—";
    document.getElementById("xn-bull").textContent = String(xn.bullish_count || 0);
    document.getElementById("xn-bear").textContent = String(xn.bearish_count || 0);
    document.getElementById("xn-shield").textContent = xn.panic_active ? "🛑 ТРЕВОГА PANIC" : "🛡 В НОРМЕ";
    const pBadge = document.getElementById("xnews-panic-badge");
    if (pBadge) {
      pBadge.className = xn.panic_active ? "badge badge-red" : "badge badge-green";
      pBadge.textContent = xn.panic_active ? ("🛑 PANIC: " + (xn.panic_reason || "Экстренный негатив")) : "🛡 Щит Black-Swan: В НОРМЕ";
    }
    const cMap = xn.coin_sentiment || {};
    const hotKeys = Object.keys(cMap);
    document.getElementById("xn-hot-coins").textContent = hotKeys.length === 0
      ? "Спокойный фон по отслеживаемым монетам"
      : hotKeys.slice(0, 6).map(function(k) {
          const cs = cMap[k].score || 0;
          return k.replace("USDT", "") + " (" + (cs >= 0 ? "+" : "") + cs + ")";
        }).join("  •  ");

    document.getElementById("xnews-tbody").innerHTML = xnItems.length === 0
      ? "<tr><td colspan=6 style=text-align:center;color:var(--muted);padding:14px>Нажмите «🔄 Обновить твиты»</td></tr>"
      : xnItems.map(function(it) {
          const sCls = it.sentiment === "BULLISH" ? "badge-green" : (it.sentiment === "BEARISH" ? "badge-red" : "badge-blue");
          const symBadges = (it.symbols && it.symbols.length > 0)
            ? it.symbols.map(function(s) { return "<span class=\"badge badge-purple\">" + escapeHtml(s) + "</span>"; }).join(" ")
            : "<span style=color:var(--muted)>РЫНОК (BTC)</span>";
          return "<tr><td>" + escapeHtml(it.time) + " <span style=color:var(--muted);font-size:10px>(" + escapeHtml(it.age_min) + "м)</span></td><td><b>" + escapeHtml(it.source) + "</b></td><td>" + symBadges + "</td><td><span class=\"badge " + sCls + "\">" + escapeHtml(it.sentiment) + " (" + (it.score >= 0 ? "+" : "") + escapeHtml(it.score) + ")</span></td><td class=\"wrap-cell\">" + escapeHtml(it.headline) + "</td><td style=font-size:11px;color:var(--muted)>" + escapeHtml(it.triggers) + "</td></tr>";
        }).join("");
  }

  // Adaptive ML Calibrator
  const mlc = st.ml_calibration || {};
  window._mlCalEnabled = mlc.enabled !== false;
  const pStats = mlc.portfolio_stats || {};
  const sList = mlc.strategy_list || [];
  const recThr = Number(mlc.recommended_ml_threshold_pct || 58.0);
  const cntMlEl = document.getElementById("cnt-ml");
  if (cntMlEl) cntMlEl.textContent = "ML " + recThr.toFixed(0) + "%";
  const mlBadge = document.getElementById("ml-cal-status-badge");
  if (mlBadge) {
    mlBadge.className = window._mlCalEnabled ? "badge badge-green" : "badge badge-amber";
    mlBadge.textContent = window._mlCalEnabled ? ("🧠 Авто-калибровка: ВКЛ (порог " + recThr.toFixed(1) + "%)") : "⏸ Авто-калибровка: ВЫКЛ (нажмите «ВКЛ / ВЫКЛ адаптацию»)";
  }
  if (document.getElementById("ml-rec-thr")) {
    document.getElementById("ml-rec-thr").textContent = recThr.toFixed(1) + "%";
    document.getElementById("ml-base-thr").textContent = "Базовый порог: " + Number(mlc.base_ml_threshold_pct || 58).toFixed(1) + "%";
    document.getElementById("ml-port-pf").textContent = (pStats.profit_factor == null ? "—" : Number(pStats.profit_factor).toFixed(2));
    document.getElementById("ml-port-wr").textContent = Number(pStats.win_rate_pct || 0).toFixed(1) + "%";
    document.getElementById("ml-port-wl").textContent = "Побед: " + (pStats.wins || 0) + " / Стопов: " + (pStats.losses || 0);
    const netP = Number(pStats.net_pnl_usd || 0);
    const netEl = document.getElementById("ml-port-net");
    netEl.textContent = (netP >= 0 ? "+$" : "-$") + Math.abs(netP).toFixed(2);
    netEl.className = "kpi-mini-val " + (netP >= 0 ? "pos-green" : "pos-red");
    document.getElementById("ml-top-strat").textContent = sList.length > 0 ? (sList[0].strategy_name + " (" + sList[0].weight_multiplier + "x)") : "—";
    document.getElementById("ml-last-ts").textContent = mlc.last_calibrated_at || "—";

    document.getElementById("ml-cal-tbody").innerHTML = sList.length === 0
      ? "<tr><td colspan=8 style=color:var(--muted)>Калибратор ожидает закрытых сделок Bybit для расчёта весов.</td></tr>"
      : sList.map(function(sr) {
          const bCls = sr.status === "BOOST" ? "badge-green" : (sr.status === "QUARANTINE" ? "badge-red" : (sr.status === "COOLING" ? "badge-amber" : "badge-blue"));
          const np = Number(sr.net_pnl_usd || 0);
          const padj = Number(sr.prob_adjustment_pct || 0);
          return "<tr><td>" + stratLinkHtml(sr.strategy_name) + "</td><td><span class=\"badge " + bCls + "\">" + sr.badge + "</span></td><td>" + sr.trades + " (" + sr.wins + "W / " + sr.losses + "L)</td><td><b>" + sr.win_rate_pct + "%</b></td><td><b>" + (sr.profit_factor == null ? "—" : sr.profit_factor) + "</b></td><td class=" + (sr.streak >= 0 ? "pos-green" : "pos-red") + "><b>" + sr.streak_str + "</b></td><td class=" + (np >= 0 ? "pos-green" : "pos-red") + ">" + (np >= 0 ? "+$" : "-$") + Math.abs(np).toFixed(2) + "</td><td class=" + (padj >= 0 ? "pos-green" : "pos-red") + ">" + (padj >= 0 ? "+" : "") + padj + "%</td></tr>";
        }).join("");
  }

  window._lastClosedPnl = cList;
  syncHistoryStratFilter(cList);
  renderClosedPnlHistory();
}

// Единая Матрица Стратегий (сортировка + фильтры + Sparkline + Авто-вердикт + полная пауза)
window._uSortKey = "dm_pnl";
window._uSortDir = "desc";
window._uFilter = "ALL";
window._lastUnifiedRows = [];

function computeStrategyVerdict(r) {
  if (r.is_paused) return "<span class=\"badge badge-amber\">⏸ Остановлена</span>";
  if (!r.wfa_ok && !r.in_lab) return "<span class=\"badge badge-red\">⛔ Архив</span>";
  if (r.dm_trades >= 6 && r.dm_pnl > 0 && (r.dm_pf == null || r.dm_pf >= 1.25)) {
    if (r.sh_pnl < 0) return "<span class=\"badge badge-green\" title=\"Положительна в Real Demo за счёт защитных фильтров (BTC Guard)\">🛡 Альфа фильтра</span>";
    return "<span class=\"badge badge-green\">🟢 Лидер портфеля</span>";
  }
  if (r.dm_trades < 5 && r.sh_closed < 8) {
    return "<span class=\"badge badge-blue\">🔵 Набор " + Math.min(20, r.ml_samples) + "/20</span>";
  }
  if ((r.dm_trades >= 6 && r.dm_pnl < -15 && r.dm_pf != null && r.dm_pf < 0.85) || (r.dm_trades < 4 && r.sh_closed >= 15 && r.sh_pnl < -35 && r.sh_pf != null && r.sh_pf < 0.80)) {
    return "<span class=\"badge badge-red\">🔴 Слабая (в бан?)</span>";
  }
  if (r.sh_pnl > 0 || r.dm_pnl > 0) return "<span class=\"badge badge-purple\">🟢 Плюсовая</span>";
  return "<span class=\"badge badge-amber\">🟡 Наблюдение</span>";
}

function renderUnifiedLeaderboard() {
  const tbody = document.getElementById("unified-strat-tbody");
  if (!tbody) return;
  const rows = (window._lastUnifiedRows || []).filter(function(r) {
    if (window._uFilter === "ACTIVE") return r.is_active;
    if (window._uFilter === "LEADERS") return (r.dm_trades >= 3 && r.dm_pnl > 0 && (r.dm_pf == null || r.dm_pf >= 1.15)) || (r.sh_closed >= 5 && r.sh_pnl > 0 && (r.sh_pf == null || r.sh_pf >= 1.15));
    if (window._uFilter === "OPEN") return (r.sh_open > 0 || r.dm_open > 0);
    if (window._uFilter === "PAUSED") return r.is_paused;
    return true;
  });
  const k = window._uSortKey || "dm_pnl";
  const mul = window._uSortDir === "asc" ? 1 : -1;
  rows.sort(function(a, b) {
    if (k === "strategy_id") return mul * String(a.strategy_id).localeCompare(String(b.strategy_id));
    const av = Number(a[k] == null ? -1e9 : a[k]);
    const bv = Number(b[k] == null ? -1e9 : b[k]);
    if (av === bv) return mul * (Number(a.sh_pnl || 0) - Number(b.sh_pnl || 0));
    return mul * (av - bv);
  });
  if (rows.length === 0) {
    tbody.innerHTML = "<tr><td colspan=8 style=color:var(--muted)>Нет стратегий по выбранному фильтру.</td></tr>";
    return;
  }
  tbody.innerHTML = rows.map(function(r) {
    let stBadge = "<span class=\"badge badge-red\">⛔ Архив</span>";
    if (r.is_paused) stBadge = "<span class=\"badge badge-amber\">⏸ Полная пауза</span>";
    else if (r.wfa_ok) stBadge = "<span class=\"badge badge-green\">✅ WFA</span>";
    else if (r.in_lab) stBadge = "<span class=\"badge badge-purple\">🧪 Demo Lab</span>";
    const mlSub = "<span style=\"font-size:10.5px;color:var(--muted);margin-left:4px\">ML " + Math.min(20, r.ml_samples) + "/20</span>";
    const shCls = r.sh_pnl >= 0 ? "pos-green" : "pos-red";
    const dmCls = r.dm_pnl >= 0 ? "pos-green" : "pos-red";
    const dCls = r.delta >= 0 ? "pos-green" : "pos-red";
    const shPfStr = r.sh_pf == null ? "—" : Number(r.sh_pf).toFixed(2);
    const dmPfStr = r.dm_pf == null ? "—" : Number(r.dm_pf).toFixed(2);
    const rStr = r.sh_r == null ? "—" : ((Number(r.sh_r) >= 0 ? "+" : "") + Number(r.sh_r).toFixed(2) + "R");
    const tfSub = r.timeframe ? ("<div style=font-size:10.5px;color:var(--muted)>" + escapeHtml(r.contour_short + " · " + r.timeframe) + "</div>") : "";
    const togCls = r.is_paused ? "btn-success btn-xs" : "btn-ghost btn-xs";
    const togLbl = r.is_paused ? "▶️ Вкл." : "⏸ Пауза";
    return "<tr><td>" + stratLinkHtml(r.strategy_id) + tfSub + "</td>" +
      "<td>" + stBadge + mlSub + "</td>" +
      "<td><span class=" + dmCls + "><b>" + (r.dm_pnl >= 0 ? "+" : "") + r.dm_pnl.toFixed(2) + "$</b></span> <span style=color:var(--muted);font-size:11px>· WR " + r.dm_wr.toFixed(0) + "% · PF <b>" + dmPfStr + "</b> · " + r.dm_trades + " сд." + (r.dm_open > 0 ? (" (+" + r.dm_open + " откр.)") : "") + "</span></td>" +
      "<td><span class=" + shCls + "><b>" + (r.sh_pnl >= 0 ? "+" : "") + r.sh_pnl.toFixed(2) + "$</b></span> <span style=color:var(--muted);font-size:11px>· WR " + r.sh_wr.toFixed(0) + "% · PF <b>" + shPfStr + "</b> · " + rStr + " (" + r.sh_closed + " сд.)</span></td>" +
      "<td>" + renderMiniSparklineSvg(r.sparkline) + "</td>" +
      "<td class=" + dCls + ">" + (r.delta >= 0 ? "+" : "") + r.delta.toFixed(2) + "$</td>" +
      "<td>" + computeStrategyVerdict(r) + "</td>" +
      "<td><button type=\"button\" class=\"" + togCls + "\" title=\"Полная остановка/запуск стратегии в Real Demo и Live Shadow\" data-toggle-strategy=\"" + escapeHtml(r.strategy_id) + "\" data-want-pause=\"" + (r.is_paused ? "0" : "1") + "\">" + togLbl + "</button></td></tr>";
  }).join("");
}

const uFilterBar = document.getElementById("unified-filter-bar");
if (uFilterBar) {
  uFilterBar.addEventListener("click", function(e) {
    const chip = e.target.closest(".filter-chip");
    if (!chip) return;
    uFilterBar.querySelectorAll(".filter-chip").forEach(function(c) { c.classList.remove("active"); });
    chip.classList.add("active");
    window._uFilter = chip.getAttribute("data-ufilter") || "ALL";
    renderUnifiedLeaderboard();
  });
}
const uTable = document.getElementById("unified-strat-table");
if (uTable) {
  uTable.addEventListener("click", function(e) {
    const th = e.target.closest("th[data-usort]");
    if (!th) return;
    const key = th.getAttribute("data-usort");
    if (window._uSortKey === key) window._uSortDir = window._uSortDir === "desc" ? "asc" : "desc";
    else { window._uSortKey = key; window._uSortDir = key === "strategy_id" ? "asc" : "desc"; }
    uTable.querySelectorAll("th.sortable").forEach(function(h) { h.classList.remove("sort-asc", "sort-desc"); });
    th.classList.add(window._uSortDir === "asc" ? "sort-asc" : "sort-desc");
    renderUnifiedLeaderboard();
  });
}

// Фильтры истории Closed PnL
window._lastClosedPnl = [];
function syncHistoryStratFilter(cList) {
  const sel = document.getElementById("hist-filter-strat");
  if (!sel || document.activeElement === sel) return;
  const set = new Set();
  (cList || []).forEach(function(c) {
    const rawS = String(c.strategy_id || "");
    const cleanS = rawS.indexOf(":") !== -1 ? rawS.split(":")[1].trim() : (rawS.trim() || "LEGACY");
    if (cleanS) set.add(cleanS);
  });
  const arr = Array.from(set).sort();
  const sig = arr.join("|");
  if (sel.getAttribute("data-sig") !== sig) {
    const cur = sel.value;
    sel.innerHTML = "<option value=\"\">Все стратегии</option>" + arr.map(function(s) { return "<option value=\"" + escapeHtml(s) + "\">" + escapeHtml(s) + "</option>"; }).join("");
    sel.setAttribute("data-sig", sig);
    if (cur) sel.value = cur;
  }
}
function renderClosedPnlHistory() {
  const tbody = document.getElementById("closed-pnl-tbody");
  if (!tbody) return;
  const stratF = (document.getElementById("hist-filter-strat") || {}).value || "";
  const symF = String((document.getElementById("hist-filter-sym") || {}).value || "").trim().toUpperCase();
  const hideLeg = Boolean((document.getElementById("hist-hide-legacy") || {}).checked);
  const filtered = (window._lastClosedPnl || []).filter(function(c) {
    const rawS = String(c.strategy_id || "");
    const cleanS = rawS.indexOf(":") !== -1 ? rawS.split(":")[1].trim() : (rawS.trim() || "LEGACY");
    if (hideLeg && !window._activeStrategySet.has(cleanS)) return false;
    if (stratF && cleanS !== stratF) return false;
    if (symF && String(c.symbol || "").toUpperCase().indexOf(symF) === -1) return false;
    return true;
  });
  tbody.innerHTML = filtered.length === 0
    ? "<tr><td colspan=9 style=text-align:center;color:var(--muted);padding:14px>Нет сделок по выбранному фильтру.</td></tr>"
    : filtered.map(function(c) {
        const p = Number(c.closedPnl || 0);
        const rawS = String(c.strategy_id || "");
        const cleanS = rawS.indexOf(":") !== -1 ? rawS.split(":")[1] : (rawS || "LEGACY");
        const sCls = rawS.indexOf("BOOSTER:") === 0 ? "badge-purple" : (rawS.indexOf("CORE:") === 0 ? "badge-blue" : "badge-amber");
        const posDir = c.side === "Sell" ? "LONG" : (c.side === "Buy" ? "SHORT" : (c.side || "—"));
        const dirCls = posDir === "LONG" ? "pos-green" : (posDir === "SHORT" ? "pos-red" : "");
        const dtStr = c.updatedTime
          ? new Date(Number(c.updatedTime)).toLocaleString("ru-RU", {day:"2-digit", month:"2-digit", year:"numeric", hour:"2-digit", minute:"2-digit", second:"2-digit"})
          : "—";
        return "<tr><td><b>" + escapeHtml(c.symbol) + "</b></td><td><span class=\"badge " + sCls + "\">" + stratLinkHtml(cleanS) + "</span></td><td class=" + dirCls + "><b>" + posDir + "</b></td><td>" + escapeHtml(c.qty) + "</td><td>" + fmtPrice(c.avgEntryPrice) + "</td><td>" + fmtPrice(c.avgExitPrice) + "</td><td class=" + (p >= 0 ? "pos-green" : "pos-red") + ">" + (p >= 0 ? "+" : "") + p.toFixed(2) + " USDT</td><td>" + escapeHtml(c.leverage || "3") + "x</td><td>" + dtStr + "</td></tr>";
      }).join("");
}
["hist-filter-strat", "hist-filter-sym", "hist-hide-legacy"].forEach(function(id) {
  const el = document.getElementById(id);
  if (el) {
    el.addEventListener("input", renderClosedPnlHistory);
    el.addEventListener("change", renderClosedPnlHistory);
  }
});

// Детальная страница стратегии
window._activeStrategyDetail = null;
window._activeStrategyPaused = false;

function renderSimpleEquitySvg(svgId, lblId, points, lineColor) {
  const svg = document.getElementById(svgId);
  const lbl = document.getElementById(lblId);
  if (!svg) return;
  const pts = (points && points.length >= 2) ? points : [1000, 1000];
  const minV = Math.min.apply(null, pts.concat([1000])) * 0.996;
  const maxV = Math.max.apply(null, pts.concat([1000])) * 1.004;
  const span = Math.max(1, maxV - minV);
  const W = 460, H = 115;
  const toY = function(v) { return Math.round(H - 14 - ((v - minV) / span) * (H - 28)); };
  const stepX = (W - 20) / Math.max(1, pts.length - 1);
  const coords = pts.map(function(v, i) { return [Math.round(10 + i * stepX), toY(v), Number(v)]; });
  const poly = coords.map(function(c) { return c[0] + "," + c[1]; }).join(" ");
  const baseY = toY(1000);
  const lastVal = Number(pts[pts.length - 1]);
  const fillClr = lastVal >= 1000 ? "rgba(16,185,129,0.14)" : "rgba(239,68,68,0.16)";
  const areaPts = "10," + baseY + " " + poly + " " + coords[coords.length - 1][0] + "," + baseY;
  const dotStep = Math.max(1, Math.floor(coords.length / 20));
  const dots = coords.filter(function(_, i) { return i === coords.length - 1 || i % dotStep === 0; }).map(function(c, idx) {
    return "<circle cx=" + c[0] + " cy=" + c[1] + " r=2.6 fill=" + (lineColor || "#38bdf8") + " opacity=0.85><title>#" + (idx + 1) + ": $" + c[2].toFixed(2) + "</title></circle>";
  }).join("");
  if (lbl) lbl.textContent = "Старт: $1,000 → Текущий: $" + lastVal.toFixed(2) + " (точек: " + pts.length + ")";
  svg.innerHTML =
    "<polygon fill=\"" + fillClr + "\" points=\"" + areaPts + "\" />" +
    "<line x1=10 y1=" + baseY + " x2=450 y2=" + baseY + " stroke=#475569 stroke-dasharray=4,4 stroke-width=1 vector-effect=non-scaling-stroke />" +
    "<polyline fill=none stroke=" + (lineColor || "#38bdf8") + " stroke-width=2.2 vector-effect=non-scaling-stroke points=\"" + poly + "\" />" +
    dots +
    "<text x=12 y=13 fill=#94a3b8 font-size=10>$" + maxV.toFixed(0) + "</text>" +
    "<text x=12 y=" + (H - 4) + " fill=#94a3b8 font-size=10>$" + minV.toFixed(0) + "</text>";
}

function formatExitBarHtml(label, counts, extraRatchetWins) {
  const c = counts || {};
  const hasExplicitBe = c.RATCHET_BE != null;
  const rbe = hasExplicitBe ? Number(c.RATCHET_BE || 0) : Number(extraRatchetWins || 0);
  const rawSl = Number(c.SL || 0);
  const sl = hasExplicitBe ? rawSl : Math.max(0, rawSl - rbe);
  const tp = Number(c.TP || 0), ts = Number(c.TIME_STOP || 0), oth = Number(c.OTHER || 0);
  const tot = tp + rbe + ts + sl + oth;
  if (tot <= 0) return "<div style=color:var(--muted)>" + escapeHtml(label) + ": нет закрытий за выбранный период</div>";
  const pTp = (tp / tot * 100), pBe = (rbe / tot * 100), pTs = (ts / tot * 100), pSl = (sl / tot * 100), pOth = (oth / tot * 100);
  return "<div style=min-width:220px;flex:1>" +
    "<div style=display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap>" +
    "<span><b>" + escapeHtml(label) + "</b> (" + tot + " закр.):</span>" +
    "<span><span class=pos-green>TP " + pTp.toFixed(0) + "% (" + tp + ")</span>" +
    (rbe > 0 ? (" · <span style=color:#38bdf8>🛡 БУ+ " + pBe.toFixed(0) + "% (" + rbe + ")</span>") : "") +
    " · <span style=color:#fbbf24>TIME " + pTs.toFixed(0) + "% (" + ts + ")</span> · <span class=pos-red>SL " + pSl.toFixed(0) + "% (" + sl + ")</span>" + (oth > 0 ? (" · Проч. " + oth) : "") + "</span></div>" +
    "<div class=\"exit-bar-track\"><div class=\"exit-bar-tp\" style=\"width:" + pTp.toFixed(1) + "%\"></div><div class=\"exit-bar-be\" style=\"width:" + pBe.toFixed(1) + "%\"></div><div class=\"exit-bar-ts\" style=\"width:" + pTs.toFixed(1) + "%\"></div><div class=\"exit-bar-sl\" style=\"width:" + pSl.toFixed(1) + "%\"></div><div class=\"exit-bar-other\" style=\"width:" + pOth.toFixed(1) + "%\"></div></div></div>";
}

function buildStrategyAutoSummary(meta, dm, sh) {
  if (meta.is_paused) return "⏸ Стратегия полностью остановлена пользователем: новые сделки не открываются ни в Real Demo, ни в Live Shadow.";
  if (meta.admission_status === "BLOCKED") return "⛔ Стратегия находится в архиве и не допущена к открытию реальных сделок.";
  const dmN = Number(dm.trades || 0);
  const shN = Number(sh.closed_trades || 0);
  const dmPnl = Number(dm.net_pnl_usd || 0);
  const shPnl = Number(sh.net_pnl_usd || 0);
  const dmPf = dm.profit_factor;
  const shPf = sh.profit_factor;
  if (dmN >= 6 && dmPnl > 0 && (dmPf == null || dmPf >= 1.25)) {
    if (shPnl < 0) {
      return "🛡 Подтверждён сильный эффект фильтров: без фильтрации в Shadow результат " + shPnl.toFixed(1) + "$, а в Real Demo с BTC Guard — +" + dmPnl.toFixed(1) + "$ (PF " + Number(dmPf || 1).toFixed(2) + "). Оставлять включённой.";
    }
    return "🟢 Доказанный лидер: положительное матожидание и в Real Demo (+" + dmPnl.toFixed(1) + "$, PF " + Number(dmPf || 1).toFixed(2) + "), и в Shadow. Рекомендуется держать активной.";
  }
  if (dmN < 5 && shN < 10) {
    return "🔵 Накопление статистической выборки (" + dmN + " Demo / " + shN + " Shadow закрытий). Дайте стратегии набрать 15–20 сделок для объективного вывода.";
  }
  if ((dmN >= 6 && dmPnl < -15 && dmPf != null && dmPf < 0.85) || (dmN < 4 && shN >= 15 && shPnl < -35 && shPf != null && shPf < 0.80)) {
    return "🔴 Отрицательное матожидание на текущей выборке (PF < 0.85). Рекомендуется остановить кнопкой «⏸ Полная пауза» или пересмотреть фильтры.";
  }
  return "🟡 Нейтрально-положительная зона наблюдения (" + (meta.target_profile || "контроль динамики R:R") + "). Следите за дельтой между Demo и Shadow.";
}

function renderStrategyDetail(d) {
  const meta = d.meta || {};
  const sh = d.shadow || {};
  const dm = d.demo_metrics || {};
  const fnl = d.funnel_24h || {};
  const wfa = d.wfa || {};
  const mlc = d.ml_cal || {};

  window._activeStrategyPaused = Boolean(meta.is_paused);
  document.getElementById("sd-title").textContent = d.strategy_id || "Стратегия";
  syncStrategyDropdown([d.strategy_id]);
  document.getElementById("sd-updated").textContent = "Обновлено: " + (d.updated_at || "—");
  document.getElementById("sd-desc").textContent = meta.desc || "—";
  document.getElementById("sd-params").textContent = "Таймфрейм: " + (meta.timeframe || "—") + " · Горизонт: " + (meta.max_hold || "—") + " · Ордер: " + (meta.order_type || "—") + " · Риск: " + (meta.risk_per_trade || "—");

  // 4 карточки Паспорта стратегии и Авто-вывод
  const pEntry = document.getElementById("sd-pass-entry");
  if (pEntry) pEntry.textContent = meta.entry_rule || "Вход по формализованному сигналу стратегии после закрытия свечи.";
  const pFilters = document.getElementById("sd-pass-filters");
  if (pFilters) {
    const mlCnt = Math.max(Number(meta.ml_samples_count || 0), Number(dm.trades || 0));
    const mlTgt = Number(meta.ml_samples_target || 20);
    pFilters.innerHTML = escapeHtml(meta.filters_rule || "ML Meta-Labeler + Совет Агентов + BTC Guard.") +
      "<div style=\"margin-top:4px;font-size:11px;color:#38bdf8\">Выборка ML: <b>" + mlCnt + " / " + mlTgt + "</b> сэмплов</div>";
  }
  const pExit = document.getElementById("sd-pass-exit");
  if (pExit) pExit.textContent = meta.exit_rule || "Защитный SL, целевой TP и перевод в БУ+0.20R через Asymmetric Ratchet.";
  const pVerd = document.getElementById("sd-pass-verdict");
  if (pVerd) pVerd.textContent = buildStrategyAutoSummary(meta, dm, sh);

  const sdPauseBtn = document.getElementById("btn-sd-toggle-pause");
  if (sdPauseBtn) {
    sdPauseBtn.className = window._activeStrategyPaused ? "btn-success btn-sm" : "btn-warning btn-sm";
    sdPauseBtn.textContent = window._activeStrategyPaused ? "▶️ Включить стратегию (Demo + Shadow)" : "⏸ Полная пауза (Demo + Shadow)";
  }

  const admB = document.getElementById("sd-admission-badge");
  if (window._activeStrategyPaused) { admB.className = "badge badge-amber"; admB.textContent = "⏸ ПОЛНАЯ ПАУЗА (DEMO + SHADOW)"; }
  else if (meta.admission_status === "WFA_PASSED") { admB.className = "badge badge-green"; admB.textContent = "✅ WFA PASSED (В БОЮ)"; }
  else if (meta.admission_status === "DEMO_LAB") { admB.className = "badge badge-purple"; admB.textContent = "🧪 DEMO LAB (В БОЮ)"; }
  else { admB.className = "badge badge-red"; admB.textContent = "⛔ BLOCKED"; }
  document.getElementById("sd-contour-badge").textContent = meta.contour || "—";
  document.getElementById("sd-tier-badge").textContent = meta.tier || "—";

  const ebBox = document.getElementById("sd-exit-breakdown-box");
  if (ebBox) {
    ebBox.innerHTML = "<div style=display:flex;gap:16px;flex-wrap:wrap>" +
      formatExitBarHtml("🧪 Shadow исходы", sh.exit_breakdown, sh.ratchet_be_wins) +
      formatExitBarHtml("💰 Real Demo исходы", d.demo_exit_breakdown) +
      "</div>";
  }

  const shEq = Number(sh.pod_equity_usd || 1000);
  const shEqEl = document.getElementById("sd-kpi-sh-eq");
  shEqEl.textContent = "$" + shEq.toFixed(2);
  shEqEl.className = "kpi-mini-val " + (shEq >= 1000 ? "pos-green" : "pos-red");
  document.getElementById("sd-kpi-sh-sub").textContent = (sh.open_trades || 0) + " откр. / " + (sh.closed_trades || 0) + " закр. (Net " + (Number(sh.net_pnl_usd || 0) >= 0 ? "+" : "") + Number(sh.net_pnl_usd || 0).toFixed(2) + "$)";

  const dmPnl = Number(dm.net_pnl_usd || 0);
  const dmPnlEl = document.getElementById("sd-kpi-dm-pnl");
  dmPnlEl.textContent = (dmPnl >= 0 ? "+$" : "-$") + Math.abs(dmPnl).toFixed(2);
  dmPnlEl.className = "kpi-mini-val " + (dmPnl >= 0 ? "pos-green" : "pos-red");
  document.getElementById("sd-kpi-dm-sub").textContent = (dm.open_trades || 0) + " откр. / " + (dm.trades || 0) + " закр.";

  document.getElementById("sd-kpi-sh-wr").textContent = Number(sh.win_rate_pct || 0).toFixed(1) + "% / " + (sh.profit_factor == null ? "—" : Number(sh.profit_factor).toFixed(2));
  document.getElementById("sd-kpi-dm-wr").textContent = "Real Demo: " + Number(dm.win_rate_pct || 0).toFixed(1) + "% / " + (dm.profit_factor == null ? "—" : Number(dm.profit_factor).toFixed(2));
  document.getElementById("sd-kpi-sh-r").textContent = (sh.avg_r == null ? "—" : ((Number(sh.avg_r) >= 0 ? "+" : "") + Number(sh.avg_r).toFixed(2) + "R")) + " / $" + Number(sh.max_dd_usd || 0).toFixed(2);
  document.getElementById("sd-kpi-dm-r").textContent = "Real Demo: " + (dm.avg_realized_r == null ? "—" : ((Number(dm.avg_realized_r) >= 0 ? "+" : "") + Number(dm.avg_realized_r).toFixed(2) + "R")) + " / $" + Number(dm.max_drawdown_usd || 0).toFixed(2);
  document.getElementById("sd-kpi-slip").textContent = dm.avg_slippage_bps == null ? "—" : (Number(dm.avg_slippage_bps).toFixed(1) + " bps");
  document.getElementById("sd-kpi-fees").textContent = "Demo: $" + Number(dm.total_fees_usd || 0).toFixed(3) + " · Shadow: $" + Number(sh.total_fees_usd || 0).toFixed(3);
  document.getElementById("sd-kpi-funnel").textContent = (fnl.candidates ?? 0) + " канд. / " + (fnl.submitted ?? 0) + " отпр.";
  const idleEl = document.getElementById("sd-kpi-idle");
  idleEl.textContent = fnl.last_idle_reason || "Ожидание скана";
  idleEl.title = fnl.last_idle_reason || "";

  renderSimpleEquitySvg("sd-shadow-svg", "sd-shadow-chart-lbl", sh.equity_curve || [1000, 1000], "#a78bfa");
  renderSimpleEquitySvg("sd-demo-svg", "sd-demo-chart-lbl", d.demo_equity_curve || [1000, 1000], "#38bdf8");

  const wfaBox = document.getElementById("sd-wfa-box");
  if (wfa && wfa.oos_trades != null) {
    const extraParts = [];
    if (wfa.psr != null) extraParts.push("PSR: <b>" + Number(wfa.psr).toFixed(2) + "</b>");
    if (wfa.pbo != null) extraParts.push("PBO: <b>" + Number(wfa.pbo).toFixed(2) + "</b>");
    if (wfa.btc_beta != null) extraParts.push("BTC β: <b>" + Number(wfa.btc_beta).toFixed(2) + "</b>");
    if (wfa.jensen_alpha_ann_pct != null) extraParts.push("α Йенсена: <b>" + (Number(wfa.jensen_alpha_ann_pct) >= 0 ? "+" : "") + Number(wfa.jensen_alpha_ann_pct).toFixed(1) + "%/г</b>");
    const extraLine = extraParts.length ? ("<div style=margin-top:3px>" + extraParts.join(" · ") + "</div>") : "";
    const rf = wfa.red_flags || [];
    const rfLine = rf.length
      ? ("<div style=margin-top:5px;color:#fbbf24;font-size:11.5px>🚩 Красные флаги: " + rf.map(escapeHtml).join(" · ") + "</div>")
      : "";
    wfaBox.innerHTML =
      "<div>Статус WFA: <b>" + (wfa.wfe_passed ? "✅ PASSED" : "⛔ FAILED") + "</b> · OOS сделок: <b>" + wfa.oos_trades + "</b></div>" +
      "<div>Profit Factor: <b>" + (wfa.oos_pf == null ? "—" : Number(wfa.oos_pf).toFixed(2)) + "</b> · WFE: <b>" + (wfa.wfe == null ? "—" : Number(wfa.wfe).toFixed(2)) + "</b></div>" +
      "<div>1x E[R]: <b>" + Number(wfa.oos_avg_r || 0).toFixed(3) + "R</b> · 2x Stress E[R]: <b>" + Number(wfa.oos_2x_avg_r || 0).toFixed(3) + "R</b></div>" +
      extraLine + rfLine;
  } else {
    wfaBox.innerHTML = "<div style=color:var(--muted)>180-дневный Rolling WFA ещё не запускался для этой стратегии (идёт живой тест в Demo Lab / Shadow Lab).</div>";
  }

  const mlBox = document.getElementById("sd-ml-box");
  if (mlc && mlc.strategy_name) {
    const sess = mlc.sessions || {};
    const sHtml = ["ASIA", "EUROPE", "US_OVERLAP"].map(function(sk) {
      const sv = sess[sk] || {};
      return sk + ": " + (sv.trades || 0) + " сд. (WR " + Number(sv.win_rate_pct || 0).toFixed(0) + "%, " + Number(sv.session_multiplier || 1).toFixed(2) + "x)";
    }).join(" · ");
    mlBox.innerHTML =
      "<div>Статус: <b>" + escapeHtml(mlc.badge || "⚖️ 1.0x") + "</b> · Серия: <b>" + escapeHtml(mlc.streak_str || "0") + "</b> · Закрыто: <b>" + (mlc.trades || 0) + "</b></div>" +
      "<div style=color:var(--muted);font-size:11.5px;margin-top:4px>" + escapeHtml(sHtml) + "</div>";
  } else {
    mlBox.innerHTML = "<div style=color:var(--muted)>Пока нет закрытых реальных сделок в калибраторе (базовый вес 1.0x).</div>";
  }

  // Триангуляция Shadow vs Real Demo по signal_id
  const rec = d.reconciliation || {};
  const rSum = rec.summary || {};
  const recDegraded = Boolean(rec.degraded || rec.ok === false);
  const recSrc = rec.sources || {};
  const recSumEl = document.getElementById("sd-reconcile-summary");
  if (recSumEl) {
    const degParts = [];
    if (recSrc.shadow && recSrc.shadow.ok === false) degParts.push("Shadow недоступен");
    if (recSrc.demo && recSrc.demo.ok === false) degParts.push("Demo недоступен");
    const degPrefix = recDegraded ? ("⚠️ Данные неполны" + (degParts.length ? (" (" + degParts.join(", ") + ")") : "") + " · ") : "";
    recSumEl.style.color = recDegraded ? "#f87171" : "#38bdf8";
    recSumEl.textContent = degPrefix + "Всего: " + (rSum.total_signals || 0) + " · Совпали: " + (rSum.matched_both || 0) + " (закр. " + (rSum.matched_closed || 0) + ") · Только Shadow: " + (rSum.shadow_only || 0) + " · Только Demo: " + (rSum.demo_only || 0) + " · Пропущено: " + (rSum.skipped_both || 0) + ((rSum.unverified || 0) > 0 ? (" · Не проверено: " + rSum.unverified) : "");
  }
  const recTbody = document.getElementById("sd-reconcile-tbody");
  if (recTbody) {
    const rSigs = rec.signals || [];
    recTbody.innerHTML = rSigs.length === 0
      ? (recDegraded ? "<tr><td colspan=8 style=color:#f87171>⚠️ Данные сверки недоступны из-за ошибки чтения источника</td></tr>" : "<tr><td colspan=8 style=color:var(--muted)>Пока нет сигналов с общим signal_id за выбранный период</td></tr>")
      : rSigs.map(function(s) {
          const pCls = s.pair_status === "MATCHED_BOTH" ? "badge-green" : (s.pair_status === "SHADOW_ONLY" ? "badge-purple" : (s.pair_status === "DEMO_ONLY" ? "badge-blue" : ((String(s.pair_status || "").indexOf("UNVERIFIED") === 0 || s.pair_status === "SOURCE_UNAVAILABLE") ? "badge-red" : "badge-amber")));
          const shInfo = s.shadow || {};
          const dmInfo = s.demo || {};
          const shExit = (shInfo.trade && shInfo.trade.exit_reason) ? (" / " + shInfo.trade.exit_reason) : "";
          const dmExit = dmInfo.exit_reason ? (" / " + dmInfo.exit_reason) : "";
          const latStr = dmInfo.fill_latency_ms == null ? "—" : (dmInfo.fill_latency_ms >= 1000 ? (Number(dmInfo.fill_latency_ms / 1000).toFixed(1) + " с") : (dmInfo.fill_latency_ms + " мс"));
          const skipReason = dmInfo.skip_reason || shInfo.skip_reason || "—";
          return "<tr><td>" + escapeHtml(s.signal_created_utc || "—") + "</td><td><b>" + escapeHtml(s.symbol) + "</b></td><td class=" + (s.side === "Buy" ? "pos-green" : "pos-red") + ">" + (s.side === "Buy" ? "LONG" : "SHORT") + "</td><td><span class=\"badge " + pCls + "\">" + escapeHtml(s.pair_status) + "</span></td><td>" + escapeHtml((shInfo.decision || "—") + shExit) + "</td><td>" + escapeHtml((dmInfo.decision || "—") + dmExit) + "</td><td>" + escapeHtml(latStr) + "</td><td class=\"wrap-cell\" style=color:var(--muted)>" + escapeHtml(skipReason) + "</td></tr>";
        }).join("");
  }

  const openRows = [];
  (d.demo_open_positions || []).forEach(function(p) {
    const u = Number(p.unrealisedPnl || 0);
    openRows.push("<tr><td><span class=\"badge badge-green\">💰 Real Demo</span></td><td><b>" + escapeHtml(p.symbol) + "</b></td><td class=" + (p.side === "Buy" ? "pos-green" : "pos-red") + ">" + (p.side === "Buy" ? "LONG" : "SHORT") + "</td><td>" + fmtPrice(p.avgPrice) + "</td><td>" + fmtPrice(p.markPrice) + "</td><td>" + (p.stopLoss ? fmtPrice(p.stopLoss) : "—") + "</td><td>" + (p.takeProfit ? fmtPrice(p.takeProfit) : "—") + "</td><td class=" + (u >= 0 ? "pos-green" : "pos-red") + ">" + (u >= 0 ? "+" : "") + u.toFixed(2) + "$</td><td>" + Number(p.age_min || 0).toFixed(0) + "м</td></tr>");
  });
  (sh.open_positions || []).forEach(function(p) {
    const u = Number(p.upnl_usd || 0);
    openRows.push("<tr><td><span class=\"badge badge-purple\">🧪 Shadow</span></td><td><b>" + escapeHtml(p.symbol) + "</b></td><td class=" + (p.side === "Buy" ? "pos-green" : "pos-red") + ">" + (p.side === "Buy" ? "LONG" : "SHORT") + "</td><td>" + fmtPrice(p.entry_px) + "</td><td>" + fmtPrice(p.mark_px) + "</td><td>" + fmtPrice(p.sl_px) + "</td><td>" + fmtPrice(p.tp_px) + "</td><td class=" + (u >= 0 ? "pos-green" : "pos-red") + ">" + (u >= 0 ? "+" : "") + u.toFixed(2) + "$</td><td>" + p.age_hours + "ч</td></tr>");
  });
  document.getElementById("sd-open-tbody").innerHTML = openRows.length ? openRows.join("") : "<tr><td colspan=9 style=color:var(--muted)>Нет открытых позиций</td></tr>";

  const shClosed = sh.closed_trades_list || [];
  document.getElementById("sd-shadow-closed-tbody").innerHTML = shClosed.length === 0
    ? "<tr><td colspan=10 style=color:var(--muted)>Пока нет закрытых сделок Shadow за выбранный период</td></tr>"
    : shClosed.map(function(c) {
        const p = Number(c.pnl_usd || 0);
        const r = Number(c.realized_r || 0);
        const isRatchetWin = c.exit_reason === "SL" && p > 0;
        const rsnLbl = isRatchetWin ? "RATCHET_BE" : c.exit_reason;
        const rsnCls = (c.exit_reason === "TP" || isRatchetWin) ? "badge-green" : (c.exit_reason === "SL" ? "badge-red" : "badge-amber");
        return "<tr><td><b>" + escapeHtml(c.symbol) + "</b></td><td class=" + (c.side === "Buy" ? "pos-green" : "pos-red") + ">" + (c.side === "Buy" ? "LONG" : "SHORT") + "</td><td>" + fmtPrice(c.entry_px) + "</td><td>" + fmtPrice(c.exit_px) + "</td><td><span class=\"badge " + rsnCls + "\">" + escapeHtml(rsnLbl) + "</span></td><td class=" + (p >= 0 ? "pos-green" : "pos-red") + ">" + (p >= 0 ? "+" : "") + p.toFixed(2) + "$</td><td class=" + (r >= 0 ? "pos-green" : "pos-red") + ">" + (r >= 0 ? "+" : "") + r.toFixed(2) + "R</td><td>$" + Number(c.fees_usd || 0).toFixed(3) + "</td><td>" + Number(c.hold_hours || 0).toFixed(1) + "ч</td><td>" + escapeHtml(c.closed_at || "—") + "</td></tr>";
      }).join("");

  const traces = d.demo_traces || [];
  document.getElementById("sd-demo-traces-tbody").innerHTML = traces.length === 0
    ? "<tr><td colspan=13 style=color:var(--muted)>Пока нет реальных Demo-ордеров по этой стратегии за выбранный период</td></tr>"
    : traces.map(function(t) {
        const p = t.closed_pnl_usd;
        const r = t.realized_r;
        const er = String(t.exit_reason || "").trim();
        const isRatchet = er === "RATCHET_BE" || ((er === "SL" || er === "TRAILING") && p != null && Number(p) > 0);
        const erLbl = isRatchet ? "RATCHET_BE" : er;
        const erBadge = !er ? "—" : ("<span class=\"badge " + ((er === "TP" || isRatchet) ? "badge-green" : (er === "SL" ? "badge-red" : "badge-amber")) + "\">" + escapeHtml(erLbl) + "</span>");
        const lat = t.fill_latency_ms == null ? "—" : (t.fill_latency_ms >= 1000 ? (Number(t.fill_latency_ms / 1000).toFixed(1) + "с") : (t.fill_latency_ms + "мс"));
        return "<tr><td><b>" + escapeHtml(t.symbol) + "</b></td><td class=" + (t.side === "Buy" ? "pos-green" : "pos-red") + ">" + (t.side === "Buy" ? "LONG" : "SHORT") + "</td><td><span class=\"badge " + (t.status === "OPEN" ? "badge-blue" : (t.status === "CLOSED" ? "badge-green" : "badge-amber")) + "\">" + escapeHtml(t.status) + "</span></td><td>" + erBadge + "</td><td>" + escapeHtml(lat) + "</td><td>" + (t.signal_entry_px == null ? "—" : fmtPrice(t.signal_entry_px)) + "</td><td>" + (t.actual_fill_px == null ? "—" : fmtPrice(t.actual_fill_px)) + "</td><td>" + (t.slippage_bps == null ? "—" : Number(t.slippage_bps).toFixed(1) + " bps") + "</td><td>$" + Number(t.fees_usd || 0).toFixed(3) + "</td><td class=" + (p == null ? "" : (Number(p) >= 0 ? "pos-green" : "pos-red")) + ">" + (p == null ? "—" : ((Number(p) >= 0 ? "+" : "") + Number(p).toFixed(2) + "$")) + "</td><td class=" + (r == null ? "" : (Number(r) >= 0 ? "pos-green" : "pos-red")) + ">" + (r == null ? "—" : ((Number(r) >= 0 ? "+" : "") + Number(r).toFixed(2) + "R")) + "</td><td>" + (t.hold_hours == null ? "—" : Number(t.hold_hours).toFixed(1) + "ч") + "</td><td>" + escapeHtml(t.opened_at_utc || "—") + "</td></tr>";
      }).join("");
}

async function fetchStrategyDetail(sid) {
  if (!sid) return;
  try {
    const pSuffix = (window._analyticsPeriod && window._analyticsPeriod !== "all") ? ("&period=" + encodeURIComponent(window._analyticsPeriod)) : "";
    const r = await fetch(API_BASE + "/api/strategy_detail?id=" + encodeURIComponent(sid) + pSuffix, {credentials: "same-origin"});
    if (r.status === 401) { redirectToLogin(); return; }
    if (!r.ok) throw new Error("HTTP " + r.status);
    const d = await r.json();
    if (d && d.ok) renderStrategyDetail(d);
  } catch (e) {
    showToast("Не удалось загрузить стратегию: " + e.message, true);
  }
}

function openStrategyDetail(sid, skipPush) {
  if (!sid) return;
  if (!window._activeStrategyDetail) window._mainScrollY = window.scrollY || 0;
  window._activeStrategyDetail = sid;
  const mainC = document.getElementById("main-dashboard-view");
  const detV = document.getElementById("strategy-detail-view");
  if (mainC) mainC.style.display = "none";
  if (detV) detV.style.display = "block";
  if (!skipPush) {
    try { history.pushState({strategy: sid}, "", "#strategy=" + encodeURIComponent(sid)); } catch (e) {}
  }
  window.scrollTo(0, 0);
  syncStrategyDropdown([sid]);
  fetchStrategyDetail(sid);
}

function closeStrategyDetail(fromPopState, skipScroll) {
  window._activeStrategyDetail = null;
  const mainC = document.getElementById("main-dashboard-view");
  const detV = document.getElementById("strategy-detail-view");
  if (detV) detV.style.display = "none";
  if (mainC) mainC.style.display = "block";
  if (!fromPopState) {
    try { history.pushState({}, "", window.location.pathname + window.location.search); } catch (e) {}
  }
  if (!skipScroll) window.scrollTo(0, window._mainScrollY || 0);
}

async function toggleStrategyPause(sid, wantPause) {
  const res = await apiPost("/api/strategy_toggle", {strategy_id: sid, paused: wantPause});
  showToast(res.paused ? ("⏸ Стратегия " + sid + " полностью остановлена (Real Demo + Live Shadow)") : ("▶️ Стратегия " + sid + " включена (Real Demo + Live Shadow)"));
  await refreshState(true);
  if (window._activeStrategyDetail === sid) await fetchStrategyDetail(sid);
}

document.body.addEventListener("click", function(e) {
  const tog = e.target.closest("[data-toggle-strategy]");
  if (tog) {
    const sidT = tog.getAttribute("data-toggle-strategy");
    const wantP = tog.getAttribute("data-want-pause") === "1";
    if (sidT) toggleStrategyPause(sidT, wantP);
    return;
  }
  const link = e.target.closest("[data-strategy-detail]");
  if (!link) return;
  const sid = link.getAttribute("data-strategy-detail");
  if (sid) openStrategyDetail(sid);
});
const btnSdTogglePause = document.getElementById("btn-sd-toggle-pause");
if (btnSdTogglePause) {
  btnSdTogglePause.addEventListener("click", function() {
    if (window._activeStrategyDetail) toggleStrategyPause(window._activeStrategyDetail, !window._activeStrategyPaused);
  });
}
const btnSdBack = document.getElementById("btn-sd-back");
if (btnSdBack) btnSdBack.addEventListener("click", function() { closeStrategyDetail(false); });
const btnSdRef = document.getElementById("btn-sd-refresh");
if (btnSdRef) btnSdRef.addEventListener("click", function() { if (window._activeStrategyDetail) fetchStrategyDetail(window._activeStrategyDetail); });
const sdSel = document.getElementById("sd-strategy-select");
if (sdSel) {
  sdSel.addEventListener("change", function() {
    if (this.value) openStrategyDetail(this.value);
  });
}
document.addEventListener("keydown", function(e) { if (e.key === "Escape" && window._activeStrategyDetail) closeStrategyDetail(false); });
window.addEventListener("popstate", function() {
  if (window.location.hash && window.location.hash.indexOf("#strategy=") === 0) {
    const sid = decodeURIComponent(window.location.hash.slice("#strategy=".length));
    if (sid) openStrategyDetail(sid, true);
  } else if (window._activeStrategyDetail) {
    closeStrategyDetail(true);
  }
});

// Клик по логотипу KAIROS возвращает на главную страницу аналитики без дубля в history
const brandHomeLink = document.getElementById("brand-home-link");
if (brandHomeLink) {
  brandHomeLink.addEventListener("click", function(e) {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button === 1) return;
    e.preventDefault();
    const wasDetail = Boolean(window._activeStrategyDetail);
    if (wasDetail) closeStrategyDetail(true, true);
    ["drawer-env", "drawer-manual", "drawer-settings", "drawer-logs"].forEach(function(id) {
      const el = document.getElementById(id);
      if (el) el.classList.remove("open");
    });
    activateTab("ws-analytics");
    if (wasDetail || window.location.pathname !== "/" || window.location.hash) {
      try { history.pushState({}, "", "/"); } catch (err) {}
    }
    window.scrollTo({top: 0, behavior: "smooth"});
  });
}

// Проверка статуса серверной авторизации и кнопка выхода
const btnLogout = document.getElementById("btn-logout");
fetch(API_BASE + "/api/auth/status", {credentials: "same-origin"})
  .then(function(r) { return r.ok ? r.json() : null; })
  .then(function(st) {
    if (st && st.auth_enabled && btnLogout) {
      btnLogout.style.display = "inline-flex";
      btnLogout.addEventListener("click", async function() {
        try {
          await apiPost("/api/auth/logout", {});
        } catch (e) {}
        window.location.replace("/login");
      });
    }
  })
  .catch(function() {});

if (window.location.hash && window.location.hash.indexOf("#strategy=") === 0) {
  const initSid = decodeURIComponent(window.location.hash.slice("#strategy=".length));
  if (initSid) openStrategyDetail(initSid, true);
}

refreshState(true);
setInterval(function() {
  refreshState(false);
  if (window._activeStrategyDetail) fetchStrategyDetail(window._activeStrategyDetail);
}, 3500);
