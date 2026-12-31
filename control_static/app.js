(() => {
  const OVERVIEW_POLL_MS = 3000;
  const ACCOUNT_POLL_MS = 15000;
  const WATCHLIST_AUTO_REFRESH_MS = 15000;

  const nowDate = new Date();
  const state = {
    activeTab: "control", // "control" | "calendar"
    overview: null,
    account: null,
    calYear: nowDate.getFullYear(),
    calMonth: nowDate.getMonth() + 1,
    calendarData: null,
    confirmAction: null,
    noticeTimer: null,
    refreshingWatchlist: false,
    logVisible: false,
    pnlRange: "1m", // "1w" | "1m" | "all"
    pnlMode: "both", // "both" | "daily" | "cum"
    pnlData: null,
    pnlChart: null,
    scanner: null,
    scanning: false,
    scannerCollapsed: true,
    bottomTab: "pnl",
    trading: {
      profile: "실전계좌",
      mode: "real",
      real_max_per_stock_krw: 0,
      nxt_enabled: true,
      nxt_premarket_ref_high_enabled: false,
      pyramid_mode_enabled: false,
      jzone_enabled: true,
      nzone_enabled: true,
    },
    realtime: null,
    sse: null,
    lastTickPrice: {},
    telegram: { enabled: false, has_bot_token: false, bot_token_masked: "", chat_id: "" },
    updateInfo: null,
    updatingApp: false,
  };

  const els = {
    botStatusBadge: document.getElementById("botStatusBadge"),
    botStatusText: document.getElementById("botStatusText"),
    botStoppedBanner: document.getElementById("botStoppedBanner"),
    bannerStartBotBtn: document.getElementById("bannerStartBotBtn"),
    realWarnPill: document.getElementById("realWarnPill"),
    realtimeStatusBadge: document.getElementById("realtimeStatusBadge"),
    realtimeStatusText: document.getElementById("realtimeStatusText"),
    slotStatusBadge: document.getElementById("slotStatusBadge"),
    realModeBanner: document.getElementById("realModeBanner"),
    realModeBannerCap: document.getElementById("realModeBannerCap"),
    realModeBannerSub: document.getElementById("realModeBannerSub"),
    profileSwitchGroup: document.getElementById("profileSwitchGroup"),
    realCapInput: document.getElementById("realCapInput"),
    saveRealCapBtn: document.getElementById("saveRealCapBtn"),
    maxSlotsSelect: document.getElementById("maxSlotsSelect"),
    saveMaxSlotsBtn: document.getElementById("saveMaxSlotsBtn"),
    activeExchangePill: document.getElementById("activeExchangePill"),
    watchlistExchangeBadge: document.getElementById("watchlistExchangeBadge"),
    nxtEnabledToggle: document.getElementById("nxtEnabledToggle"),
    nxtEnabledTag: document.getElementById("nxtEnabledTag"),
    nxtPremarketRefToggle: document.getElementById("nxtPremarketRefToggle"),
    nxtPremarketRefTag: document.getElementById("nxtPremarketRefTag"),
    pyramidModeToggle: document.getElementById("pyramidModeToggle"),
    pyramidModeTag: document.getElementById("pyramidModeTag"),
    jzoneEnabledToggle: document.getElementById("jzoneEnabledToggle"),
    jzoneEnabledTag: document.getElementById("jzoneEnabledTag"),
    nzoneEnabledToggle: document.getElementById("nzoneEnabledToggle"),
    nzoneEnabledTag: document.getElementById("nzoneEnabledTag"),
    tpRuleChip: document.getElementById("tpRuleChip"),
    realModeModal: document.getElementById("realModeModal"),
    realModalCapText: document.getElementById("realModalCapText"),
    realModeCheckInput: document.getElementById("realModeCheckInput"),
    realModeCloseBtn: document.getElementById("realModeCloseBtn"),
    realModeCancelBtn: document.getElementById("realModeCancelBtn"),
    realModeConfirmBtn: document.getElementById("realModeConfirmBtn"),
    openTelegramBtn: document.getElementById("openTelegramBtn"),
    tgBtnDot: document.getElementById("tgBtnDot"),
    openSettingsDrawerBtn: document.getElementById("openSettingsDrawerBtn"),
    settingsDrawerBackdrop: document.getElementById("settingsDrawerBackdrop"),
    closeSettingsDrawerBtn: document.getElementById("closeSettingsDrawerBtn"),
    headerUpdateBtn: document.getElementById("headerUpdateBtn"),
    settingsCurrentVersion: document.getElementById("settingsCurrentVersion"),
    settingsUpdateStatus: document.getElementById("settingsUpdateStatus"),
    checkUpdateBtn: document.getElementById("checkUpdateBtn"),
    settingsApplyUpdateBtn: document.getElementById("settingsApplyUpdateBtn"),
    updateModal: document.getElementById("updateModal"),
    updateModalCurVer: document.getElementById("updateModalCurVer"),
    updateModalNewVer: document.getElementById("updateModalNewVer"),
    updateModalDate: document.getElementById("updateModalDate"),
    updateModalNotes: document.getElementById("updateModalNotes"),
    updateModalFeedback: document.getElementById("updateModalFeedback"),
    updateModalCloseBtn: document.getElementById("updateModalCloseBtn"),
    updateModalCancelBtn: document.getElementById("updateModalCancelBtn"),
    applyUpdateBtn: document.getElementById("applyUpdateBtn"),
    opsModePill: document.getElementById("opsModePill"),
    opsJzonePill: document.getElementById("opsJzonePill"),
    opsNzonePill: document.getElementById("opsNzonePill"),
    opsNxtPill: document.getElementById("opsNxtPill"),
    opsPyramidPill: document.getElementById("opsPyramidPill"),
    opsTelegramPill: document.getElementById("opsTelegramPill"),
    opsTgDot: document.getElementById("opsTgDot"),
    toggleRulesPopoverBtn: document.getElementById("toggleRulesPopoverBtn"),
    rulesPopover: document.getElementById("rulesPopover"),
    closeRulesPopoverBtn: document.getElementById("closeRulesPopoverBtn"),
    budgetSlotPctTag: document.getElementById("budgetSlotPctTag"),
    slotProgressBar: document.getElementById("slotProgressBar"),
    kpiHoldCountTag: document.getElementById("kpiHoldCountTag"),
    kpiUnrealizedPl: document.getElementById("kpiUnrealizedPl"),
    kpiUnrealizedRate: document.getElementById("kpiUnrealizedRate"),
    kpiUnrealizedSub: document.getElementById("kpiUnrealizedSub"),
    kpiClosedCountTag: document.getElementById("kpiClosedCountTag"),
    kpiRealizedPl: document.getElementById("kpiRealizedPl"),
    kpiRealizedRate: document.getElementById("kpiRealizedRate"),
    kpiRealizedSub: document.getElementById("kpiRealizedSub"),
    vHoldingsEmptyLine: document.getElementById("vHoldingsEmptyLine"),
    vHoldingsSummaryInline: document.getElementById("vHoldingsSummaryInline"),
    vHoldingsTableWrap: document.getElementById("vHoldingsTableWrap"),
    rHoldingsEmptyLine: document.getElementById("rHoldingsEmptyLine"),
    rHoldingsSummaryInline: document.getElementById("rHoldingsSummaryInline"),
    rHoldingsTableWrap: document.getElementById("rHoldingsTableWrap"),
    toggleAddStockBarBtn: document.getElementById("toggleAddStockBarBtn"),
    cancelAddStockBtn: document.getElementById("cancelAddStockBtn"),
    scannerCard: document.getElementById("scannerCard"),
    bottomTabGroup: document.getElementById("bottomTabGroup"),
    bottomTabPnlBtn: document.getElementById("bottomTabPnlBtn"),
    bottomTabLogBtn: document.getElementById("bottomTabLogBtn"),
    bottomPnlToolbar: document.getElementById("bottomPnlToolbar"),
    bottomLogToolbar: document.getElementById("bottomLogToolbar"),
    dailyPnlCard: document.getElementById("dailyPnlCard"),
    telegramModal: document.getElementById("telegramModal"),
    telegramConfigForm: document.getElementById("telegramConfigForm"),
    tgCloseBtn: document.getElementById("tgCloseBtn"),
    tgCancelBtn: document.getElementById("tgCancelBtn"),
    tgEnabledToggle: document.getElementById("tgEnabledToggle"),
    tgEnabledTag: document.getElementById("tgEnabledTag"),
    tgBotToken: document.getElementById("tgBotToken"),
    tgTokenHint: document.getElementById("tgTokenHint"),
    tgChatId: document.getElementById("tgChatId"),
    tgFeedback: document.getElementById("tgFeedback"),
    tgTestBtn: document.getElementById("tgTestBtn"),
    tgSaveBtn: document.getElementById("tgSaveBtn"),
    tabControlBtn: document.getElementById("tabControlBtn"),
    tabCalendarBtn: document.getElementById("tabCalendarBtn"),
    tabDashboardBtn: document.getElementById("tabDashboardBtn"),
    panelControl: document.getElementById("panelControl"),
    panelCalendar: document.getElementById("panelCalendar"),
    panelDashboard: document.getElementById("panelDashboard"),

    testModeToggle: document.getElementById("testModeToggle"),
    testModeTag: document.getElementById("testModeTag"),
    startBotBtn: document.getElementById("startBotBtn"),
    stopBotBtn: document.getElementById("stopBotBtn"),
    globalNotice: document.getElementById("globalNotice"),

    budgetDepositLabel: document.getElementById("budgetDepositLabel"),
    budgetDeposit: document.getElementById("budgetDeposit"),
    budgetDepositSub: document.getElementById("budgetDepositSub"),
    budgetUsable: document.getElementById("budgetUsable"),
    budgetReserveCashSub: document.getElementById("budgetReserveCashSub"),
    budgetActiveCount: document.getElementById("budgetActiveCount"),
    budgetWatchCountSub: document.getElementById("budgetWatchCountSub"),
    budgetLockTag: document.getElementById("budgetLockTag"),
    budgetPerStock: document.getElementById("budgetPerStock"),
    budgetBreakdown: document.getElementById("budgetBreakdown"),

    realAccountCard: document.getElementById("realAccountCard"),
    virtualAccountCard: document.getElementById("virtualAccountCard"),
    virtualAccountMeta: document.getElementById("virtualAccountMeta"),
    vAccTotalBuy: document.getElementById("vAccTotalBuy"),
    vAccHoldCountSub: document.getElementById("vAccHoldCountSub"),
    vAccTotalEval: document.getElementById("vAccTotalEval"),
    vAccTotalAssetsSub: document.getElementById("vAccTotalAssetsSub"),
    vAccTotalPl: document.getElementById("vAccTotalPl"),
    vAccTotalReturn: document.getElementById("vAccTotalReturn"),
    vAccRealizedPl: document.getElementById("vAccRealizedPl"),
    vAccRealizedSub: document.getElementById("vAccRealizedSub"),
    vHoldingsCountText: document.getElementById("vHoldingsCountText"),
    virtualHoldingsTableBody: document.getElementById("virtualHoldingsTableBody"),

    accountMeta: document.getElementById("accountMeta"),
    refreshAccountBtn: document.getElementById("refreshAccountBtn"),
    accountErrorBanner: document.getElementById("accountErrorBanner"),
    accTotalAssets: document.getElementById("accTotalAssets"),
    accTotalAssetsSub: document.getElementById("accTotalAssetsSub"),
    accDeposit: document.getElementById("accDeposit"),
    accDepositSub: document.getElementById("accDepositSub"),
    accTotalBuy: document.getElementById("accTotalBuy"),
    accTotalEvalSub: document.getElementById("accTotalEvalSub"),
    accTotalPl: document.getElementById("accTotalPl"),
    accTotalReturn: document.getElementById("accTotalReturn"),
    holdingsCountText: document.getElementById("holdingsCountText"),
    holdingsTableBody: document.getElementById("holdingsTableBody"),

    watchlistMeta: document.getElementById("watchlistMeta"),
    watchlistCount: document.getElementById("watchlistCount"),
    refreshWatchlistBtn: document.getElementById("refreshWatchlistBtn"),

    scannerSlotPill: document.getElementById("scannerSlotPill"),
    scannerMeta: document.getElementById("scannerMeta"),
    jzoneLastScanTime: document.getElementById("jzoneLastScanTime"),
    scanAutoEnabled: document.getElementById("scanAutoEnabled"),
    scanAutoTimeLabel: document.getElementById("scanAutoTimeLabel"),
    scanAutoTag: document.getElementById("scanAutoTag"),
    runScanBtn: document.getElementById("runScanBtn"),
    toggleScannerBodyBtn: document.getElementById("toggleScannerBodyBtn"),
    scannerBody: document.getElementById("scannerBody"),
    scannerConfigForm: document.getElementById("scannerConfigForm"),
    scanMinCap: document.getElementById("scanMinCap"),
    scanMinChange: document.getElementById("scanMinChange"),
    scanMinAmount: document.getElementById("scanMinAmount"),
    scanMaxStocks: document.getElementById("scanMaxStocks"),
    scanAutoTime: document.getElementById("scanAutoTime"),
    scanRequireAboveMa20: document.getElementById("scanRequireAboveMa20"),
    scanRequire20d: document.getElementById("scanRequire20d"),
    saveScannerConfigBtn: document.getElementById("saveScannerConfigBtn"),
    scannerFeedback: document.getElementById("scannerFeedback"),
    scannerSummaryText: document.getElementById("scannerSummaryText"),
    addAllScannedBtn: document.getElementById("addAllScannedBtn"),
    scannerResultsWrap: document.getElementById("scannerResultsWrap"),
    scannerResultsBody: document.getElementById("scannerResultsBody"),
    addWatchlistForm: document.getElementById("addWatchlistForm"),
    addStockQuery: document.getElementById("addStockQuery"),
    addConfirmedDate: document.getElementById("addConfirmedDate"),
    addStockBtn: document.getElementById("addStockBtn"),
    watchlistFeedback: document.getElementById("watchlistFeedback"),
    watchlistTableBody: document.getElementById("watchlistTableBody"),

    pnlMeta: document.getElementById("pnlMeta"),
    pnlModeGroup: document.getElementById("pnlModeGroup"),
    pnlRangeGroup: document.getElementById("pnlRangeGroup"),
    refreshPnlBtn: document.getElementById("refreshPnlBtn"),
    toggleLogBtn: document.getElementById("toggleLogBtn"),
    pnlCumReturn: document.getElementById("pnlCumReturn"),
    pnlTodayReturn: document.getElementById("pnlTodayReturn"),
    pnlTodayAmt: document.getElementById("pnlTodayAmt"),
    pnlWinLoss: document.getElementById("pnlWinLoss"),
    pnlWinRate: document.getElementById("pnlWinRate"),
    pnlTodayAssets: document.getElementById("pnlTodayAssets"),
    pnlInitialCap: document.getElementById("pnlInitialCap"),
    pnlNotice: document.getElementById("pnlNotice"),
    dailyPnlChart: document.getElementById("dailyPnlChart"),
    pnlChartEmpty: document.getElementById("pnlChartEmpty"),

    logPanelCard: document.getElementById("logPanelCard"),
    logMeta: document.getElementById("logMeta"),
    autoScrollLog: document.getElementById("autoScrollLog"),
    refreshLogBtn: document.getElementById("refreshLogBtn"),
    clearLogBtn: document.getElementById("clearLogBtn"),
    hideLogBtn: document.getElementById("hideLogBtn"),
    logViewer: document.getElementById("logViewer"),

    calPrevBtn: document.getElementById("calPrevBtn"),
    calNextBtn: document.getElementById("calNextBtn"),
    calTodayBtn: document.getElementById("calTodayBtn"),
    calRefreshBtn: document.getElementById("calRefreshBtn"),
    calMonthTitle: document.getElementById("calMonthTitle"),
    calSourceMeta: document.getElementById("calSourceMeta"),
    calErrorBanner: document.getElementById("calErrorBanner"),
    calSumPl: document.getElementById("calSumPl"),
    calSumFee: document.getElementById("calSumFee"),
    calSumReturn: document.getElementById("calSumReturn"),
    calAvgReturn: document.getElementById("calAvgReturn"),
    calWinLoss: document.getElementById("calWinLoss"),
    calWinRate: document.getElementById("calWinRate"),
    calTotalTrades: document.getElementById("calTotalTrades"),
    calBuySellAmt: document.getElementById("calBuySellAmt"),
    calendarGrid: document.getElementById("calendarGrid"),

    confirmModal: document.getElementById("confirmModal"),
    confirmModalTitle: document.getElementById("confirmModalTitle"),
    confirmModalMessage: document.getElementById("confirmModalMessage"),
    confirmModalWarning: document.getElementById("confirmModalWarning"),
    confirmCloseBtn: document.getElementById("confirmCloseBtn"),
    confirmCancelBtn: document.getElementById("confirmCancelBtn"),
    confirmOkBtn: document.getElementById("confirmOkBtn"),

    dayDetailModal: document.getElementById("dayDetailModal"),
    dayDetailTitle: document.getElementById("dayDetailTitle"),
    dayDetailSummary: document.getElementById("dayDetailSummary"),
    dayDetailBody: document.getElementById("dayDetailBody"),
    dayDetailCloseBtn: document.getElementById("dayDetailCloseBtn"),
    dayDetailFooterCloseBtn: document.getElementById("dayDetailFooterCloseBtn"),
  };

  function escapeHtml(text) {
    return String(text ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtWon(val, { signed = false } = {}) {
    const num = Math.round(Number(val) || 0);
    const prefix = signed && num > 0 ? "+" : "";
    return `${prefix}${num.toLocaleString("ko-KR")}원`;
  }

  function fmtNum(val) {
    return Math.round(Number(val) || 0).toLocaleString("ko-KR");
  }

  function fmtRate(val) {
    const num = Number(val) || 0;
    const prefix = num > 0 ? "+" : "";
    return `${prefix}${num.toFixed(2)}%`;
  }

  function plClass(val) {
    const num = Number(val) || 0;
    if (num > 0) return "val-up";
    if (num < 0) return "val-down";
    return "val-flat";
  }

  function showNotice(message, type = "info", durationMs = 4500) {
    clearTimeout(state.noticeTimer);
    els.globalNotice.textContent = message;
    els.globalNotice.className = `toast-banner ${type}`;
    if (durationMs > 0) {
      state.noticeTimer = setTimeout(() => {
        els.globalNotice.classList.add("hidden");
      }, durationMs);
    }
  }

  function showWatchlistFeedback(message, type = "success") {
    els.watchlistFeedback.textContent = message;
    els.watchlistFeedback.className = `inline-feedback ${type}`;
    if (type === "success") {
      setTimeout(() => els.watchlistFeedback.classList.add("hidden"), 4000);
    }
  }

  function showScannerFeedback(message, type = "success") {
    els.scannerFeedback.textContent = message;
    els.scannerFeedback.className = `inline-feedback ${type}`;
    if (type === "success") {
      setTimeout(() => els.scannerFeedback.classList.add("hidden"), 5000);
    }
  }

  function showTgFeedback(message, type = "success") {
    els.tgFeedback.textContent = message;
    els.tgFeedback.className = `inline-feedback ${type}`;
  }

  function renderTelegramConfig(cfg, { syncInputs = true } = {}) {
    if (!cfg) return;
    state.telegram = cfg;
    const enabled = Boolean(cfg.enabled);
    const tgReady = enabled && Boolean(cfg.has_bot_token) && Boolean(cfg.chat_id);
    if (els.tgBtnDot) els.tgBtnDot.classList.toggle("on", tgReady);
    if (els.opsTgDot) els.opsTgDot.classList.toggle("on", tgReady);
    if (els.opsTelegramPill) {
      els.opsTelegramPill.className = `ops-pill ${tgReady ? "toggle-on" : "toggle-off"}`;
      els.opsTelegramPill.innerHTML = `<span class="tg-dot${tgReady ? " on" : ""}" id="opsTgDot"></span>텔레그램 <strong>${enabled ? "ON" : "OFF"}</strong>`;
      els.opsTgDot = document.getElementById("opsTgDot");
    }
    if (els.tgEnabledToggle) els.tgEnabledToggle.checked = enabled;
    if (els.tgEnabledTag) {
      els.tgEnabledTag.textContent = enabled ? "ON" : "OFF";
      els.tgEnabledTag.className = `mode-tag ${enabled ? "on" : "off"}`;
    }
    if (syncInputs) {
      if (els.tgBotToken) els.tgBotToken.value = "";
      if (els.tgChatId) els.tgChatId.value = cfg.chat_id || "";
    }
    if (els.tgTokenHint) {
      els.tgTokenHint.textContent = cfg.has_bot_token
        ? `저장된 토큰: ${cfg.bot_token_masked} (변경할 때만 새로 입력)`
        : "저장된 토큰 없음";
    }
  }

  async function fetchTelegramConfig({ syncInputs = true } = {}) {
    try {
      const res = await fetch("/api/telegram/config", { cache: "no-store" });
      if (!res.ok) return;
      renderTelegramConfig(await res.json(), { syncInputs });
    } catch (_) {}
  }

  function openTelegramModal() {
    els.tgFeedback.classList.add("hidden");
    fetchTelegramConfig({ syncInputs: true });
    els.telegramModal.classList.remove("hidden");
  }

  function closeTelegramModal() {
    els.telegramModal.classList.add("hidden");
  }

  // ===== 원클릭 자동 업데이트 (GitHub) =====
  function renderUpdateState(info) {
    if (!info) return;
    state.updateInfo = info;
    const cur = info.current_version || "1.2.0";
    const latest = info.latest_version || cur;
    const avail = Boolean(info.update_available);

    if (els.settingsCurrentVersion) {
      els.settingsCurrentVersion.textContent = `v${cur}`;
    }
    if (els.headerUpdateBtn) {
      els.headerUpdateBtn.classList.toggle("hidden", !avail);
      if (avail) {
        els.headerUpdateBtn.textContent = `🆕 v${latest} 업데이트`;
      }
    }
    if (els.settingsApplyUpdateBtn) {
      els.settingsApplyUpdateBtn.classList.toggle("hidden", !avail);
    }
    if (els.settingsUpdateStatus) {
      if (avail) {
        els.settingsUpdateStatus.textContent = `새 버전 v${latest} 사용 가능 (${info.latest_updated_at || "최신"})`;
        els.settingsUpdateStatus.className = "drawer-row-desc val-up";
      } else if (info.ok) {
        els.settingsUpdateStatus.textContent = `최신 버전입니다 (확인 ${info.checked_at ? info.checked_at.slice(11, 19) : ""})`;
        els.settingsUpdateStatus.className = "drawer-row-desc";
      } else {
        els.settingsUpdateStatus.textContent = info.error || "업데이트 서버에 연결할 수 없습니다.";
        els.settingsUpdateStatus.className = "drawer-row-desc";
      }
    }
  }

  async function checkForUpdates({ manual = false } = {}) {
    if (manual && els.checkUpdateBtn) {
      els.checkUpdateBtn.disabled = true;
      els.checkUpdateBtn.textContent = "확인 중...";
    }
    try {
      const res = await fetch("/api/update/check", { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      renderUpdateState(data);
      if (manual) {
        if (data.update_available) {
          openUpdateModal();
        } else if (data.ok) {
          showNotice(`현재 최신 버전(v${data.current_version})을 사용 중입니다.`, "success", 4500);
        } else {
          showNotice(data.error || "업데이트 확인에 실패했습니다.", "warn", 5000);
        }
      }
    } catch (err) {
      if (manual) {
        showNotice(`업데이트 확인 오류: ${err.message}`, "error", 5000);
      }
    } finally {
      if (manual && els.checkUpdateBtn) {
        els.checkUpdateBtn.disabled = false;
        els.checkUpdateBtn.textContent = "🔄 업데이트 확인";
      }
    }
  }

  function openUpdateModal() {
    const info = state.updateInfo;
    if (!info || !els.updateModal) return;
    if (els.updateModalCurVer) els.updateModalCurVer.textContent = `v${info.current_version || "1.2.0"}`;
    if (els.updateModalNewVer) els.updateModalNewVer.textContent = `v${info.latest_version || info.current_version || "1.2.0"}`;
    if (els.updateModalDate) els.updateModalDate.textContent = info.latest_updated_at || "";
    if (els.updateModalNotes) els.updateModalNotes.textContent = info.latest_notes || "최신 버그 수정 및 기능 개선";
    if (els.updateModalFeedback) els.updateModalFeedback.classList.add("hidden");
    if (els.applyUpdateBtn) {
      els.applyUpdateBtn.disabled = state.updatingApp;
      els.applyUpdateBtn.textContent = "⬇️ 지금 업데이트";
    }
    els.updateModal.classList.remove("hidden");
  }

  function closeUpdateModal() {
    if (state.updatingApp) return;
    els.updateModal?.classList.add("hidden");
  }

  async function applyAppUpdate() {
    if (state.updatingApp) return;
    state.updatingApp = true;
    if (els.applyUpdateBtn) {
      els.applyUpdateBtn.disabled = true;
      els.applyUpdateBtn.textContent = "업데이트 적용 중...";
    }
    if (els.updateModalFeedback) {
      els.updateModalFeedback.textContent = "GitHub에서 최신 코드를 받아 적용하고 있습니다. 창을 닫지 마세요...";
      els.updateModalFeedback.className = "inline-feedback success";
    }
    try {
      const res = await fetch("/api/update/apply", { method: "POST" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);

      if (els.updateModalFeedback) {
        els.updateModalFeedback.textContent =
          `✅ v${data.result?.new_version || ""} 적용 완료 (${data.result?.updated_count || 0}개 파일)! 서버 재시작 후 자동으로 새로고침됩니다...`;
        els.updateModalFeedback.className = "inline-feedback success";
      }
      // 서버가 재시작될 때까지 1.5초 간격으로 헬스체크 후 자동 새로고침
      let attempts = 0;
      const pollRestart = setInterval(async () => {
        attempts += 1;
        if (attempts < 2) return;
        try {
          const h = await fetch("/api/health", { cache: "no-store" });
          if (h.ok) {
            clearInterval(pollRestart);
            window.location.reload();
          }
        } catch (_) {
          if (attempts >= 25) {
            clearInterval(pollRestart);
            state.updatingApp = false;
            if (els.updateModalFeedback) {
              els.updateModalFeedback.textContent = "서버 재시작을 기다리는 중입니다. 잠시 후 F5로 새로고침해 주세요.";
              els.updateModalFeedback.className = "inline-feedback error";
            }
          }
        }
      }, 1500);
    } catch (err) {
      state.updatingApp = false;
      if (els.applyUpdateBtn) {
        els.applyUpdateBtn.disabled = false;
        els.applyUpdateBtn.textContent = "⬇️ 지금 업데이트";
      }
      if (els.updateModalFeedback) {
        els.updateModalFeedback.textContent = `업데이트 실패: ${err.message}`;
        els.updateModalFeedback.className = "inline-feedback error";
      }
    }
  }

  async function saveTelegramSettings(e) {
    if (e) e.preventDefault();
    els.tgSaveBtn.disabled = true;
    try {
      const payload = {
        enabled: Boolean(els.tgEnabledToggle.checked),
        bot_token: els.tgBotToken.value.trim() || null,
        chat_id: els.tgChatId.value.trim(),
      };
      const res = await fetch("/api/telegram/config", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      renderTelegramConfig(data.telegram, { syncInputs: true });
      fetchLogs();
      showTgFeedback("텔레그램 알림 설정을 fzone_telegram_config.json에 영구 저장했습니다.", "success");
    } catch (err) {
      showTgFeedback(`설정 저장 실패: ${err.message}`, "error");
    } finally {
      els.tgSaveBtn.disabled = false;
    }
  }

  async function sendTelegramTest() {
    els.tgTestBtn.disabled = true;
    els.tgTestBtn.textContent = "발송 중...";
    els.tgFeedback.classList.add("hidden");
    try {
      const payload = {
        bot_token: els.tgBotToken.value.trim() || null,
        chat_id: els.tgChatId.value.trim() || null,
      };
      const res = await fetch("/api/telegram/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      fetchLogs();
      showTgFeedback(`테스트 알림 발송 완료: "${data.sent_text}"`, "success");
    } catch (err) {
      showTgFeedback(`테스트 발송 실패: ${err.message}`, "error");
    } finally {
      els.tgTestBtn.disabled = false;
      els.tgTestBtn.textContent = "📨 테스트 알림 발송";
    }
  }

  // ===== 확인 모달 =====
  function openConfirmModal({ title, message, warning = "", okText = "확인", danger = true, onConfirm }) {
    els.confirmModalTitle.textContent = title;
    els.confirmModalMessage.textContent = message;
    if (warning) {
      els.confirmModalWarning.textContent = warning;
      els.confirmModalWarning.classList.remove("hidden");
    } else {
      els.confirmModalWarning.classList.add("hidden");
    }
    els.confirmOkBtn.textContent = okText;
    els.confirmOkBtn.className = `btn ${danger ? "btn-danger" : "btn-primary"}`;
    state.confirmAction = onConfirm;
    els.confirmModal.classList.remove("hidden");
  }

  function closeConfirmModal() {
    state.confirmAction = null;
    els.confirmModal.classList.add("hidden");
  }

  // ===== 탭 전환 =====
  function switchTab(tabName) {
    state.activeTab = tabName;
    const isControl = tabName === "control";
    const isCalendar = tabName === "calendar";
    const isDashboard = tabName === "dashboard";
    els.tabControlBtn.classList.toggle("active", isControl);
    els.tabCalendarBtn.classList.toggle("active", isCalendar);
    if (els.tabDashboardBtn) els.tabDashboardBtn.classList.toggle("active", isDashboard);
    els.tabControlBtn.setAttribute("aria-selected", isControl ? "true" : "false");
    els.tabCalendarBtn.setAttribute("aria-selected", isCalendar ? "true" : "false");
    if (els.tabDashboardBtn) els.tabDashboardBtn.setAttribute("aria-selected", isDashboard ? "true" : "false");
    els.panelControl.classList.toggle("hidden", !isControl);
    els.panelCalendar.classList.toggle("hidden", !isCalendar);
    if (els.panelDashboard) els.panelDashboard.classList.toggle("hidden", !isDashboard);
    if (isCalendar) {
      fetchCalendar({ force: false });
    }
    window.FzoneDashboard?.setActive?.(isDashboard);
  }

  // ===== 실시간 WebSocket 상태 및 계좌 프로필 테마 렌더링 =====
  function renderRealtimeStatus(rt) {
    if (!rt) return;
    state.realtime = rt;
    const ex = rt.exchange || "KRX";
    const exCls = ex === "NXT" ? "nxt" : "krx";
    const subCnt = Number(rt.subscribed_total) || 0;

    if (els.activeExchangePill) {
      els.activeExchangePill.className = `exchange-pill ${exCls}`;
      els.activeExchangePill.textContent = `현재 시세: ${ex} (${rt.session_label || "KRX 정규장"})`;
    }
    if (els.watchlistExchangeBadge) {
      els.watchlistExchangeBadge.className = `exchange-pill ${exCls}`;
      els.watchlistExchangeBadge.textContent = ex;
    }

    if (rt.connected && rt.transport === "ws") {
      els.realtimeStatusBadge.className = "rt-pill connected";
      els.realtimeStatusText.textContent = `🟢 실시간 연결됨 (${ex} · ${subCnt}종목)`;
    } else if (rt.transport === "rest_fallback" || rt.transport === "reconnecting") {
      els.realtimeStatusBadge.className = "rt-pill fallback";
      els.realtimeStatusText.textContent = `🟡 REST 폴백 감시 (${ex})`;
    } else if (!rt.tradable) {
      els.realtimeStatusBadge.className = "rt-pill idle";
      els.realtimeStatusText.textContent = `⚪ ${rt.session_label || "장외 대기"}`;
    } else {
      els.realtimeStatusBadge.className = "rt-pill idle";
      els.realtimeStatusText.textContent = `⚪ 실시간 준비 (${ex})`;
    }
  }

  function parseRealCapInput() {
    const raw = (els.realCapInput?.value ?? "").trim();
    if (raw === "") return 0;
    const parsed = parseInt(raw, 10);
    if (Number.isNaN(parsed)) return -1;
    return parsed;
  }

  function parseMaxSlotsInput() {
    const raw = (els.maxSlotsSelect?.value ?? "").trim();
    const parsed = parseInt(raw, 10);
    if (Number.isNaN(parsed) || parsed < 1 || parsed > 10) return -1;
    return parsed;
  }

  function formatSlotPct(maxSlots) {
    const n = Math.min(10, Math.max(1, Number(maxSlots) || 4));
    const pct = 95 / n;
    return String(Number(pct.toFixed(2)));
  }

  function formatCapLabel(capVal) {
    const cap = Number(capVal) || 0;
    return cap > 0 ? fmtWon(cap) : "한도 제한 없음 (균등 배분)";
  }

  function openSettingsDrawer() {
    if (!els.settingsDrawerBackdrop) return;
    // 설정 패널을 열 때마다 서버 최신 상태에 맞춰 모든 토글 스위치의 checked/배지 즉시 동기화
    if (state.trading) {
      renderTradingMode(state.trading, { syncCapInput: true });
    }
    if (state.overview?.bot && els.testModeToggle) {
      const tm = Boolean(state.overview.bot.test_mode);
      els.testModeToggle.checked = tm;
      if (els.testModeTag) {
        els.testModeTag.textContent = tm ? "ON" : "OFF (실전 주문!)";
        els.testModeTag.className = `mode-tag ${tm ? "on" : "off"}`;
      }
    } else {
      fetchOverview();
    }
    els.settingsDrawerBackdrop.classList.remove("hidden");
    els.openSettingsDrawerBtn?.setAttribute("aria-expanded", "true");
  }

  function closeSettingsDrawer() {
    if (!els.settingsDrawerBackdrop) return;
    els.settingsDrawerBackdrop.classList.add("hidden");
    els.openSettingsDrawerBtn?.setAttribute("aria-expanded", "false");
  }

  function updateOpsSummaryBar() {
    const tr = state.trading || {};
    const testMode = Boolean(state.overview?.bot?.test_mode ?? els.testModeToggle?.checked);
    const jOn = tr.jzone_enabled !== false;
    const nOn = tr.nzone_enabled !== false;
    const nxtOn = tr.nxt_enabled !== false;
    const pyrOn = Boolean(tr.pyramid_mode_enabled);

    if (els.opsModePill) {
      if (testMode) {
        els.opsModePill.className = "ops-pill mode-test";
        els.opsModePill.textContent = "연습 모드 1,000만";
      } else {
        const cap = Number(tr.real_max_per_stock_krw || 0);
        els.opsModePill.className = "ops-pill mode-real";
        els.opsModePill.textContent = cap > 0 ? `🔴 실전 모드 (한도 ${fmtNum(Math.round(cap / 10000))}만)` : "🔴 실전 모드";
      }
    }
    if (els.opsJzonePill) {
      els.opsJzonePill.className = `ops-pill ${jOn ? "toggle-on" : "toggle-off"}`;
      els.opsJzonePill.innerHTML = `<span class="ops-dot"></span>J존 <strong>${jOn ? "ON" : "OFF"}</strong>`;
    }
    if (els.opsNzonePill) {
      els.opsNzonePill.className = `ops-pill ${nOn ? "toggle-on" : "toggle-off"}`;
      els.opsNzonePill.innerHTML = `<span class="ops-dot"></span>N존 <strong>${nOn ? "ON" : "OFF"}</strong>`;
    }
    if (els.opsNxtPill) {
      els.opsNxtPill.className = `ops-pill ${nxtOn ? "toggle-on" : "toggle-off"}`;
      els.opsNxtPill.innerHTML = `NXT <strong>${nxtOn ? "ON" : "OFF"}</strong>`;
    }
    if (els.opsPyramidPill) {
      els.opsPyramidPill.className = `ops-pill ${pyrOn ? "pyramid-active" : "toggle-off"}`;
      els.opsPyramidPill.innerHTML = `${pyrOn ? "🔥 " : ""}불타기 <strong>${pyrOn ? "ON" : "OFF"}</strong>`;
    }
  }

  function updateHeroUnrealizedKpi({ totalPl = 0, returnRate = 0, holdCount = 0, subText = "" } = {}) {
    const cls = plClass(totalPl);
    if (els.kpiHoldCountTag) els.kpiHoldCountTag.textContent = `보유 ${holdCount}종목`;
    if (els.kpiUnrealizedPl) {
      els.kpiUnrealizedPl.textContent = fmtWon(totalPl, { signed: true });
      els.kpiUnrealizedPl.className = `kpi-val tabular ${cls}`;
    }
    if (els.kpiUnrealizedRate) {
      els.kpiUnrealizedRate.textContent = fmtRate(returnRate);
      els.kpiUnrealizedRate.className = cls;
    }
    if (els.kpiUnrealizedSub) {
      els.kpiUnrealizedSub.textContent = subText || (holdCount > 0 ? `현재 보유 ${holdCount}종목 실시간 평가 합계` : "현재 보유 종목 없음");
    }
  }

  function updateHeroRealizedKpi(data) {
    const testMode = Boolean(data?.bot?.test_mode);
    const jRows = Array.isArray(data?.watchlist) ? data.watchlist : [];
    const nRows = Array.isArray(data?.nzone_watchlist) ? data.nzone_watchlist : [];
    const closedRows = [...jRows, ...nRows].filter((r) => !r.active);
    const vp = data?.virtual_portfolio || {};

    let realizedPl = 0;
    let closedCount = closedRows.length;
    if (testMode && vp.today_realized_pnl != null) {
      realizedPl = Number(vp.today_realized_pnl) || 0;
      closedCount = Math.max(closedCount, Number(vp.today_sell_count) || 0);
    } else {
      realizedPl = closedRows.reduce((acc, r) => acc + (Number(r.realized_pnl) || 0), 0);
    }

    const baseCap = Number(data?.budget?.base_capital || (testMode ? 10000000 : state.account?.total_assets || 0));
    const realizedPct = baseCap > 0 ? (realizedPl / baseCap) * 100 : 0;
    const cls = plClass(realizedPl);

    if (els.kpiClosedCountTag) els.kpiClosedCountTag.textContent = `청산 ${closedCount}건`;
    if (els.kpiRealizedPl) {
      els.kpiRealizedPl.textContent = fmtWon(realizedPl, { signed: true });
      els.kpiRealizedPl.className = `kpi-val tabular ${cls}`;
    }
    if (els.kpiRealizedRate) {
      els.kpiRealizedRate.textContent = fmtRate(realizedPct);
      els.kpiRealizedRate.className = cls;
    }
    if (els.kpiRealizedSub) {
      els.kpiRealizedSub.textContent =
        closedCount > 0 ? `당일 종료·청산 누적 실현손익 (${closedCount}건)` : "오늘 종료된 매매 없음";
    }
  }

  function renderTradingMode(trading, { syncCapInput = false } = {}) {
    if (!trading) return;
    state.trading = trading;
    const isReal = trading.mode === "real";
    const cap = trading.real_max_per_stock_krw == null ? 0 : Math.max(0, Number(trading.real_max_per_stock_krw) || 0);
    const maxSlots = Math.min(10, Math.max(1, parseInt(trading.max_slots ?? 4, 10) || 4));
    const slotPctStr = formatSlotPct(maxSlots);
    const nxtOn = trading.nxt_enabled !== false;
    const preRefOn = Boolean(trading.nxt_premarket_ref_high_enabled);
    const pyramidOn = Boolean(trading.pyramid_mode_enabled);
    const jzoneOn = trading.jzone_enabled !== false;
    const nzoneOn = trading.nzone_enabled !== false;

    document.body.classList.toggle("mode-real", isReal);
    els.realModeBanner.classList.toggle("hidden", !isReal);
    if (els.realWarnPill) {
      els.realWarnPill.classList.toggle("hidden", !isReal);
      els.realWarnPill.textContent = cap > 0 ? `🔴 실전 한도 ${fmtWon(cap)}` : "🔴 실전 · 균등 배분";
    }
    els.realModeBannerCap.textContent = formatCapLabel(cap);
    if (els.realModeBannerSub) {
      els.realModeBannerSub.textContent =
        cap > 0
          ? `(min(1슬롯 ${slotPctStr}% 예산, 최대 한도) 적용 · 선착순 통합 ${maxSlots}슬롯 · 예비비 5% 유보)`
          : `(예비비 5% 제외 · 선착순 통합 ${maxSlots}슬롯 기준 95% ÷ ${maxSlots} · 종목당 ${slotPctStr}%)`;
    }
    document.title = isReal ? "🔴 🐵 잔나비" : "🐵 잔나비";

    if (els.profileSwitchGroup) {
      els.profileSwitchGroup.querySelectorAll(".profile-btn").forEach((btn) => {
        const p = btn.getAttribute("data-profile");
        btn.classList.toggle("active", p === trading.profile);
      });
    }

    if (els.nxtEnabledToggle) {
      els.nxtEnabledToggle.checked = nxtOn;
      els.nxtEnabledTag.textContent = nxtOn ? "ON" : "OFF";
      els.nxtEnabledTag.className = `mode-tag ${nxtOn ? "on" : "off"}`;
    }
    if (els.nxtPremarketRefToggle) {
      els.nxtPremarketRefToggle.checked = preRefOn;
      els.nxtPremarketRefTag.textContent = preRefOn ? "ON" : "OFF";
      els.nxtPremarketRefTag.className = `mode-tag ${preRefOn ? "on" : "off"}`;
    }
    if (els.pyramidModeToggle) {
      els.pyramidModeToggle.checked = pyramidOn;
      els.pyramidModeTag.textContent = pyramidOn ? "ON" : "OFF";
      els.pyramidModeTag.className = `mode-tag ${pyramidOn ? "on" : "off"}`;
    }
    if (els.jzoneEnabledToggle) {
      els.jzoneEnabledToggle.checked = jzoneOn;
      els.jzoneEnabledTag.textContent = jzoneOn ? "ON" : "OFF";
      els.jzoneEnabledTag.className = `mode-tag ${jzoneOn ? "on" : "off"}`;
    }
    if (els.nzoneEnabledToggle) {
      els.nzoneEnabledToggle.checked = nzoneOn;
      els.nzoneEnabledTag.textContent = nzoneOn ? "ON" : "OFF";
      els.nzoneEnabledTag.className = `mode-tag ${nzoneOn ? "on" : "off"}`;
    }
    if (els.tpRuleChip) {
      if (pyramidOn) {
        els.tpRuleChip.className = "rule-chip pyramid-on";
        els.tpRuleChip.textContent = "🔥 불타기(+2%) ON · 익절 +3.5%(50%) · +4.5%(25%) · +5.5%(잔량)";
      } else {
        els.tpRuleChip.className = "rule-chip up";
        els.tpRuleChip.textContent = "익절 +4%(50%) · +5%(25%) · +6%(잔량) · 익절후 본절청산";
      }
    }

    if (syncCapInput || document.activeElement !== els.realCapInput) {
      els.realCapInput.value = cap > 0 ? String(cap) : "";
    }
    if (els.maxSlotsSelect && (syncCapInput || document.activeElement !== els.maxSlotsSelect)) {
      els.maxSlotsSelect.value = String(maxSlots);
    }
    updateOpsSummaryBar();
  }

  function renderWatchlistPriceCellHtml(currentPrice, changeRate, exchange) {
    const px = Number(currentPrice) || 0;
    if (px <= 0) return '<span class="val-flat">-</span>';
    const exVal = exchange || "KRX";
    const exTag = `<span class="ex-tag ${exVal === "NXT" ? "nxt" : "krx"}">${escapeHtml(exVal)}</span>`;
    const hasRate = typeof changeRate === "number" && !Number.isNaN(changeRate);
    const rateHtml = hasRate
      ? `<span class="wl-price-rate ${plClass(changeRate)}">${fmtRate(changeRate)}</span>`
      : '<span class="wl-price-rate val-flat">-</span>';
    return `<div class="wl-price-main">${exTag}<strong class="wl-cur-price">${fmtWon(px)}</strong></div>${rateHtml}`;
  }

  // ===== 실시간 SSE 틱 즉각 DOM 패치 (새로고침 없이 0.1초 단위 갱신) =====
  function applyRealtimeTickToDom(tick) {
    if (!tick || !tick.code) return;
    const code = tick.code;
    const prevPx = state.lastTickPrice[code];
    state.lastTickPrice[code] = tick.current_price;

    // 1) 관심종목 표 해당 행 즉각 갱신
    const row = els.watchlistTableBody.querySelector(`tr[data-wl-code="${code}"]`);
    if (row) {
      const pxEl = row.querySelector('[data-field="last_price"]');
      if (pxEl && tick.current_price > 0) {
        pxEl.innerHTML = renderWatchlistPriceCellHtml(
          tick.current_price,
          typeof tick.change_rate === "number" ? tick.change_rate : null,
          tick.exchange || "KRX"
        );
      }
      const refEl = row.querySelector('[data-field="ref_high"]');
      if (refEl && tick.ref_high > 0) refEl.textContent = fmtWon(tick.ref_high);
      const b1El = row.querySelector('[data-field="b1_price"]');
      if (b1El && tick.b1_price > 0) b1El.textContent = fmtWon(tick.b1_price);
      const b2El = row.querySelector('[data-field="b2_price"]');
      if (b2El && tick.b2_price > 0) b2El.textContent = fmtWon(tick.b2_price);
      const slEl = row.querySelector('[data-field="effective_sl"]');
      if (slEl && tick.effective_stop_loss > 0) {
        slEl.innerHTML = tick.sl_locked
          ? `<span class="sl-lock" title="매수 시점 J3 고정 손절선">🔒 ${fmtWon(tick.effective_stop_loss)}</span>`
          : fmtWon(tick.effective_stop_loss);
      }
      const isRowActive = row.getAttribute("data-wl-active") !== "0";
      const holdRetEl = row.querySelector('[data-field="eval_return"]');
      const wlQty = Number(tick.holding_qty || row.getAttribute("data-wl-qty")) || 0;
      const wlAvg = Number(tick.avg_price || row.getAttribute("data-wl-avg")) || 0;
      // 종료 상태인 종목의 누적 실현손익은 실시간 틱으로 절대 덮어쓰지 않고 고정 유지
      if (isRowActive && holdRetEl && wlQty > 0 && wlAvg > 0 && tick.current_price > 0) {
        const wlPl = Math.round((tick.current_price - wlAvg) * wlQty);
        const wlRet = ((tick.current_price - wlAvg) / wlAvg) * 100;
        const wlCls = plClass(wlPl);
        holdRetEl.className = `sub-line tabular ${wlCls}`;
        holdRetEl.innerHTML = `<strong>${fmtWon(wlPl, { signed: true })} (${fmtRate(wlRet)})</strong>`;
      }
      if (prevPx && prevPx !== tick.current_price) {
        row.classList.remove("tick-flash-up", "tick-flash-down");
        void row.offsetWidth;
        row.classList.add(tick.current_price > prevPx ? "tick-flash-up" : "tick-flash-down");
      }
    }

    // 2) 보유 종목 표 해당 행도 즉각 갱신 (실전계좌)
    const hRow = els.holdingsTableBody.querySelector(`tr[data-hold-code="${code}"]`);
    if (hRow && tick.current_price > 0) {
      const qty = Number(hRow.getAttribute("data-hold-qty")) || 0;
      const avg = Number(hRow.getAttribute("data-hold-avg")) || 0;
      const curEl = hRow.querySelector('[data-hfield="current_price"]');
      const evalEl = hRow.querySelector('[data-hfield="eval_amount"]');
      const plEl = hRow.querySelector('[data-hfield="eval_pl"]');
      const rtEl = hRow.querySelector('[data-hfield="return_rate"]');
      if (curEl) curEl.textContent = fmtWon(tick.current_price);
      if (qty > 0 && avg > 0) {
        const evalAmt = tick.current_price * qty;
        const evalPl = (tick.current_price - avg) * qty;
        const retPct = ((tick.current_price - avg) / avg) * 100;
        const cls = plClass(evalPl);
        if (evalEl) evalEl.textContent = fmtWon(evalAmt);
        if (plEl) {
          plEl.className = cls;
          plEl.innerHTML = `<strong>${fmtWon(evalPl, { signed: true })}</strong>`;
        }
        if (rtEl) {
          rtEl.className = cls;
          rtEl.innerHTML = `<strong>${fmtRate(retPct)}</strong>`;
        }
      }
    }

    // 3) 가상 보유 현황 표 해당 행 및 합계 요약 카드도 즉각 재계산 (연습 모드)
    if (els.virtualHoldingsTableBody && tick.current_price > 0) {
      const vRow = els.virtualHoldingsTableBody.querySelector(`tr[data-vhold-code="${code}"]`);
      if (vRow) {
        const vQty = Number(vRow.getAttribute("data-vhold-qty")) || 0;
        const vAvg = Number(vRow.getAttribute("data-vhold-avg")) || 0;
        vRow.setAttribute("data-vhold-cur", String(tick.current_price));
        const curEl = vRow.querySelector('[data-vfield="current_price"]');
        const evalEl = vRow.querySelector('[data-vfield="eval_amount"]');
        const plEl = vRow.querySelector('[data-vfield="eval_pl"]');
        const rtEl = vRow.querySelector('[data-vfield="return_rate"]');
        if (curEl) curEl.textContent = fmtWon(tick.current_price);
        if (vQty > 0 && vAvg > 0) {
          const evalAmt = tick.current_price * vQty;
          const evalPl = Math.round((tick.current_price - vAvg) * vQty);
          const retPct = ((tick.current_price - vAvg) / vAvg) * 100;
          const cls = plClass(evalPl);
          if (evalEl) evalEl.textContent = fmtWon(evalAmt);
          if (plEl) {
            plEl.className = cls;
            plEl.innerHTML = `<strong>${fmtWon(evalPl, { signed: true })}</strong>`;
          }
          if (rtEl) {
            rtEl.className = cls;
            rtEl.innerHTML = `<strong>${fmtRate(retPct)}</strong>`;
          }
        }
        recomputeVirtualSummaryCards();
      }
    }

    // 4) 개별 종목 차트 모달 및 N존 관심종목 표 즉각 반영
    window.FzoneNzoneUI?.onRealtimeTick?.(tick);
    window.FzoneStockChartModal?.onRealtimeTick?.(tick);
  }

  function recomputeVirtualSummaryCards() {
    if (!els.virtualHoldingsTableBody) return;
    const vRows = els.virtualHoldingsTableBody.querySelectorAll("tr[data-vhold-code]");
    let totBuy = 0;
    let totEval = 0;
    vRows.forEach((tr) => {
      const q = Number(tr.getAttribute("data-vhold-qty")) || 0;
      const a = Number(tr.getAttribute("data-vhold-avg")) || 0;
      const c = Number(tr.getAttribute("data-vhold-cur")) || a;
      if (q > 0 && a > 0) {
        totBuy += a * q;
        totEval += c * q;
      }
    });
    const totPl = totEval - totBuy;
    const totRet = totBuy > 0 ? (totPl / totBuy) * 100 : 0;
    const vp = state.overview?.virtual_portfolio || {};
    const vCap = Number(vp.virtual_capital_krw || 10000000);
    const realizedPl = Number(vp.today_realized_pnl || 0);
    const vCash = Math.max(0, vCap + realizedPl - totBuy);
    const plCls = plClass(totPl);

    if (els.vAccTotalBuy) els.vAccTotalBuy.textContent = fmtWon(totBuy);
    if (els.vAccTotalEval) els.vAccTotalEval.textContent = fmtWon(totEval);
    if (els.vAccTotalAssetsSub) els.vAccTotalAssetsSub.textContent = `가상 총자산 ${fmtWon(vCash + totEval)}`;
    if (els.vAccTotalPl) {
      els.vAccTotalPl.textContent = fmtWon(totPl, { signed: true });
      els.vAccTotalPl.className = `tabular ${plCls}`;
    }
    if (els.vAccTotalReturn) {
      els.vAccTotalReturn.textContent = fmtRate(totRet);
      els.vAccTotalReturn.className = `tabular ${plCls}`;
    }
    updateHeroUnrealizedKpi({
      totalPl: totPl,
      returnRate: totRet,
      holdCount: vRows.length,
      subText: vRows.length > 0 ? `가상 매입 ${fmtWon(totBuy)} · 평가 ${fmtWon(totEval)}` : "현재 가상 보유 종목 없음",
    });
  }

  function renderVirtualPortfolio(vp, { testMode }) {
    const showVirtual = Boolean(testMode);
    if (els.virtualAccountCard) els.virtualAccountCard.classList.toggle("hidden", !showVirtual);
    if (els.realAccountCard) els.realAccountCard.classList.toggle("hidden", showVirtual);
    if (!showVirtual || !vp) return;

    if (els.virtualAccountMeta) {
      els.virtualAccountMeta.textContent = `실시간 WebSocket 평가손익 연동 · 갱신 ${vp.updated_at || "--:--:--"}`;
    }
    const holdings = Array.isArray(vp.holdings) ? vp.holdings : [];
    if (els.vAccTotalBuy) els.vAccTotalBuy.textContent = fmtWon(vp.total_buy_amount);
    if (els.vAccHoldCountSub) els.vAccHoldCountSub.textContent = `가상 보유 ${holdings.length}종목`;
    if (els.vAccTotalEval) els.vAccTotalEval.textContent = fmtWon(vp.total_eval_amount);
    if (els.vAccTotalAssetsSub) els.vAccTotalAssetsSub.textContent = `가상 총자산 ${fmtWon(vp.total_assets)}`;

    const plCls = plClass(vp.total_eval_pl);
    if (els.vAccTotalPl) {
      els.vAccTotalPl.textContent = fmtWon(vp.total_eval_pl, { signed: true });
      els.vAccTotalPl.className = `tabular ${plCls}`;
    }
    if (els.vAccTotalReturn) {
      els.vAccTotalReturn.textContent = fmtRate(vp.total_return_rate);
      els.vAccTotalReturn.className = `tabular ${plCls}`;
    }

    const rPl = Number(vp.today_realized_pnl) || 0;
    const rCls = plClass(rPl);
    if (els.vAccRealizedPl) {
      els.vAccRealizedPl.textContent = fmtWon(rPl, { signed: true });
      els.vAccRealizedPl.className = `tabular ${rCls}`;
    }
    if (els.vAccRealizedSub) {
      els.vAccRealizedSub.textContent = `당일 가상 청산 ${fmtNum(vp.today_sell_count || 0)}건`;
    }

    if (els.vHoldingsCountText) els.vHoldingsCountText.textContent = String(holdings.length);
    const hasHoldings = holdings.length > 0;
    if (els.virtualAccountCard) els.virtualAccountCard.classList.toggle("compact-empty", !hasHoldings);
    if (els.vHoldingsEmptyLine) els.vHoldingsEmptyLine.classList.toggle("hidden", hasHoldings);
    if (els.vHoldingsSummaryInline) els.vHoldingsSummaryInline.classList.toggle("hidden", !hasHoldings);
    if (els.vHoldingsTableWrap) els.vHoldingsTableWrap.classList.toggle("hidden", !hasHoldings);
    updateHeroUnrealizedKpi({
      totalPl: Number(vp.total_eval_pl) || 0,
      returnRate: Number(vp.total_return_rate) || 0,
      holdCount: holdings.length,
      subText: hasHoldings
        ? `가상 매입 ${fmtWon(vp.total_buy_amount)} · 평가 ${fmtWon(vp.total_eval_amount)}`
        : "현재 가상 보유 중인 종목이 없습니다.",
    });
    if (!els.virtualHoldingsTableBody) return;

    if (!holdings.length) {
      els.virtualHoldingsTableBody.innerHTML =
        '<tr><td colspan="8" class="empty-cell">현재 가상 보유 중인 종목이 없습니다.</td></tr>';
      return;
    }

    els.virtualHoldingsTableBody.innerHTML = holdings
      .map((h) => {
        const cls = plClass(h.eval_pl);
        return `
          <tr
            data-vhold-code="${escapeHtml(h.code)}"
            data-vhold-qty="${Number(h.qty) || 0}"
            data-vhold-avg="${Number(h.avg_price) || 0}"
            data-vhold-cur="${Number(h.current_price) || 0}"
          >
            <td class="align-left">
              <button
                type="button"
                class="stock-chart-trigger stock-title"
                data-chart-code="${escapeHtml(h.code)}"
                data-chart-name="${escapeHtml(h.name)}"
                title="클릭하여 인터랙티브 차트 및 J존 타점선 보기"
              >${escapeHtml(h.name)}</button>
              <span class="stock-code">${escapeHtml(h.code)}</span>
            </td>
            <td>${fmtNum(h.qty)}주</td>
            <td>${fmtWon(h.avg_price)}</td>
            <td data-vfield="current_price">${fmtWon(h.current_price)}</td>
            <td data-vfield="eval_amount">${fmtWon(h.eval_amount)}</td>
            <td class="${cls}" data-vfield="eval_pl"><strong>${fmtWon(h.eval_pl, { signed: true })}</strong></td>
            <td class="${cls}" data-vfield="return_rate"><strong>${fmtRate(h.return_rate)}</strong></td>
            <td class="align-center">
              <span class="badge badge-${escapeHtml(h.stage_type || "buy")}">${escapeHtml(h.stage_badge || "보유중")}</span>
            </td>
          </tr>
        `;
      })
      .join("");
  }

  function connectRealtimeSSE() {
    if (typeof window.EventSource === "undefined") return;
    if (state.sse) {
      try { state.sse.close(); } catch (_) {}
      state.sse = null;
    }
    const es = new EventSource("/api/stream");
    state.sse = es;

    es.addEventListener("status", (ev) => {
      try {
        const payload = JSON.parse(ev.data);
        if (payload.realtime) {
          renderRealtimeStatus(payload.realtime);
          window.FzoneDashboard?.onRealtimeStatus?.(payload.realtime);
        }
        if (payload.ticks && typeof payload.ticks === "object") {
          Object.values(payload.ticks).forEach((t) => applyRealtimeTickToDom(t));
        }
      } catch (_) {}
    });

    es.addEventListener("tick", (ev) => {
      try {
        applyRealtimeTickToDom(JSON.parse(ev.data));
      } catch (_) {}
    });

    es.addEventListener("watchlist_sync", () => {
      if (state.activeTab === "control") {
        fetchOverview();
      }
    });

    es.addEventListener("dashboard_tick", (ev) => {
      try {
        window.FzoneDashboard?.onRealtimeTick?.(JSON.parse(ev.data));
      } catch (_) {}
    });

    es.onerror = () => {
      // 브라우저 EventSource가 자동 재연결합니다
    };
  }

  // ===== 상단 봇 상태 & 예산 & 관심종목 렌더링 =====
  function renderOverview(data) {
    if (!data) return;
    state.overview = data;

    // 기본 확정일 세팅 (최초 1회)
    if (!els.addConfirmedDate.value && data.today) {
      els.addConfirmedDate.value = data.today;
    }

    const bot = data.bot || {};
    if (data.trading) renderTradingMode(data.trading);
    if (data.realtime) renderRealtimeStatus(data.realtime);
    const running = Boolean(bot.running);
    els.botStatusBadge.className = `status-pill ${running ? "running" : "stopped"}`;
    els.botStatusText.textContent = running
      ? `🟢 실행 중 (PID ${bot.pid || "-"})`
      : "⚠️ 정지됨";
    if (els.botStoppedBanner) {
      els.botStoppedBanner.classList.toggle("hidden", running);
    }
    if (els.bannerStartBotBtn) {
      els.bannerStartBotBtn.disabled = running;
    }
    els.startBotBtn.disabled = running;
    els.stopBotBtn.disabled = !running;

    const testMode = Boolean(bot.test_mode);
    els.testModeToggle.checked = testMode;
    els.testModeTag.textContent = testMode ? "ON" : "OFF (실전 주문!)";
    els.testModeTag.className = `mode-tag ${testMode ? "on" : "off"}`;

    // 연습 모드(TEST_MODE ON) 가상 보유 현황 요약 vs 실전계좌 현황 전환 표시
    renderVirtualPortfolio(data.virtual_portfolio, { testMode });

    // 예산 요약 (예비비 5% 제외 + 95% ÷ 사용자 설정 max_slots 선착순 통합 슬롯 — J존·N존 통합 공유)
    const b = data.budget || {};
    const rowsForHold = Array.isArray(data.watchlist) ? data.watchlist : [];
    const nRowsForHold = Array.isArray(data.nzone_watchlist) ? data.nzone_watchlist : [];
    const allHoldRows = [...rowsForHold, ...nRowsForHold];
    const inferredHeldBuy = allHoldRows.reduce((acc, r) => {
      const q = Number(r.holding_qty) || 0;
      const avg = Number(r.avg_price) || 0;
      return q > 0 && avg > 0 ? acc + Math.round(q * avg) : acc;
    }, 0);
    const inferredUsedSlots = new Set(
      allHoldRows.filter((r) => (Number(r.holding_qty) || 0) > 0).map((r) => r.code)
    ).size;

    const isVirtualBudget = Boolean(b.virtual_mode || testMode);
    const liveAccDeposit = Number(state.account?.deposit || 0);
    const ordDep = isVirtualBudget
      ? Number(b.orderable_deposit != null ? b.orderable_deposit : Math.max(0, 10000000 - inferredHeldBuy))
      : Number(b.orderable_deposit || liveAccDeposit || b.total_deposit || 0);
    const heldBuy = b.held_buy_amount != null ? Number(b.held_buy_amount) : inferredHeldBuy;
    const baseCap = isVirtualBudget
      ? Number(b.base_capital || 10000000)
      : (
          b.base_capital != null && Number(b.base_capital) > 0
            ? Number(b.base_capital)
            : (ordDep > 0 || heldBuy > 0 ? ordDep + heldBuy : Number(b.total_deposit || 0))
        );

    const maxSlots = Math.min(
      10,
      Math.max(1, parseInt(b.max_slots ?? data.trading?.max_slots ?? state.trading?.max_slots ?? 4, 10) || 4)
    );
    const slotPctStr = formatSlotPct(maxSlots);
    const usableTotal = baseCap > 0 ? Math.floor(baseCap * 0.95) : 0;
    const resCash = baseCap > 0 ? Math.max(0, baseCap - usableTotal) : 0;
    const resPct = 5;
    const rawSlotBudget = usableTotal > 0 ? Math.floor(usableTotal / maxSlots) : 0;
    const realCapVal = b.real_max_per_stock_krw == null ? 0 : Math.max(0, Number(b.real_max_per_stock_krw) || 0);
    const realCapApplied = (!isVirtualBudget) && realCapVal > 0 && rawSlotBudget > realCapVal;
    const slotBudget = realCapApplied ? realCapVal : rawSlotBudget;
    const b1Budget = Math.floor(slotBudget * 0.45);
    const b2Budget = Math.floor(slotBudget * 0.45);
    const n1Budget = Math.floor(slotBudget * 0.33);
    const n3Budget = Math.floor(slotBudget * 0.34);
    const reserveBudget = Math.max(0, slotBudget - b1Budget - b2Budget);

    const usedSlots = b.used_slots != null ? Number(b.used_slots) : inferredUsedSlots;
    const slotsFull = usedSlots >= maxSlots;
    const slotText = slotsFull
      ? `${usedSlots} / ${maxSlots} 마감`
      : `${usedSlots} / ${maxSlots} 사용 중`;

    if (els.budgetSlotPctTag) {
      els.budgetSlotPctTag.textContent = `슬롯당 배정금 ${slotPctStr}%`;
    }
    if (els.slotProgressBar) {
      els.slotProgressBar.setAttribute("aria-label", `통합 ${maxSlots}슬롯 사용 현황`);
      let segs = "";
      for (let i = 0; i < maxSlots; i += 1) {
        const filled = i < usedSlots;
        segs += `<span class="slot-seg${filled ? " filled" : ""}${slotsFull && filled ? " full" : ""}"></span>`;
      }
      els.slotProgressBar.innerHTML = segs;
    }

    if (els.slotStatusBadge) {
      els.slotStatusBadge.textContent = `매수 슬롯: ${slotText}`;
      els.slotStatusBadge.className = `slot-pill${slotsFull ? " full" : ""}`;
    }

    if (els.budgetDepositLabel) {
      els.budgetDepositLabel.textContent = isVirtualBudget
        ? "기준 자금 (연습 1,000만)"
        : "기준 자금 (실전 예수금)";
    }
    els.budgetDeposit.textContent = baseCap > 0 ? fmtWon(baseCap) : "조회 대기";
    if (els.budgetDepositSub) {
      if (isVirtualBudget) {
        els.budgetDepositSub.textContent =
          heldBuy > 0
            ? `가상 주문가능 ${fmtWon(ordDep)} + 보유매입 ${fmtWon(heldBuy)}`
            : "연습 전용 가상 자금 (실전계좌 분리)";
      } else {
        els.budgetDepositSub.textContent =
          heldBuy > 0
            ? `주문가능 ${fmtWon(ordDep)} + 보유매입 ${fmtWon(heldBuy)}`
            : (ordDep > 0 ? "실전 주문가능 예수금 기준" : "계좌 조회 대기");
      }
    }
    els.budgetUsable.textContent = usableTotal > 0 ? fmtWon(usableTotal) : "-";
    if (els.budgetReserveCashSub) {
      els.budgetReserveCashSub.textContent =
        resCash > 0 ? `예비비(${resPct}%) ${fmtWon(resCash)} 유보` : `예비비(${resPct}%) 유보`;
    }
    els.budgetActiveCount.textContent = slotText;
    els.budgetActiveCount.className = `kpi-val tabular${slotsFull ? " val-up" : ""}`;
    if (els.budgetWatchCountSub) {
      els.budgetWatchCountSub.textContent = `감시 관심종목 ${b.active_count || rowsForHold.length}종목 (선착순 ${maxSlots}종목 진입)`;
    }
    els.budgetLockTag.textContent = isVirtualBudget
      ? "연습 가상 배분"
      : (
          realCapVal <= 0
            ? "한도 제한 없음"
            : realCapApplied
              ? `한도 ${fmtWon(realCapVal)}`
              : `한도 ${fmtWon(realCapVal)}`
        );
    els.budgetPerStock.textContent = slotBudget > 0 ? fmtWon(slotBudget) : "-";
    els.budgetBreakdown.textContent =
      slotBudget > 0
        ? `선착순 통합 ${maxSlots}슬롯 기준 (95% ÷ ${maxSlots} · ${slotPctStr}%) · J ${fmtWon(b1Budget)}/${fmtWon(b2Budget)} · N ${fmtWon(n1Budget)}/${fmtWon(n1Budget)}/${fmtWon(n3Budget)}`
        : `선착순 통합 ${maxSlots}슬롯 기준 (95% ÷ ${maxSlots} · 종목당 ${slotPctStr}%)`;

    updateOpsSummaryBar();
    updateHeroRealizedKpi(data);

    // 관심종목 테이블 (J존 + N존)
    const rows = Array.isArray(data.watchlist) ? data.watchlist : [];
    const nRows = Array.isArray(data.nzone_watchlist) ? data.nzone_watchlist : [];
    const activeJzoneCodes = rows.filter((r) => r.active || (Number(r.holding_qty) || 0) > 0).map((r) => r.code);
    const activeNzoneCodes = nRows.filter((r) => r.active || (Number(r.holding_qty) || 0) > 0).map((r) => r.code);
    window.FzoneDashboard?.syncJzoneCodes?.(activeJzoneCodes, activeNzoneCodes);
    window.FzoneNzoneUI?.onOverview?.(data);
    const refreshedAt = data.watchlist_refreshed_at || "--:--:--";
    const syncLabel = running ? "봇 실시간 연동" : "15초 자동 고점갱신";
    if (els.watchlistMeta) {
      els.watchlistMeta.innerHTML = `J존 ${rows.length} · N존 ${nRows.length} · ${escapeHtml(syncLabel)} · 갱신 ${escapeHtml(refreshedAt)} · 총 <strong id="watchlistCount">${rows.length + nRows.length}</strong>종목`;
    } else if (els.watchlistCount) {
      els.watchlistCount.textContent = String(rows.length + nRows.length);
    }

    if (!rows.length) {
      els.watchlistTableBody.innerHTML =
        '<tr><td colspan="10" class="empty-cell">등록된 관심 종목이 없습니다. 위 입력창에서 종목을 추가해 주세요.</td></tr>';
      return;
    }

    els.watchlistTableBody.innerHTML = rows
      .map((item) => {
        const refHighTxt = item.ref_high > 0 ? fmtWon(item.ref_high) : "-";
        const b1Txt = item.b1_price > 0 ? fmtWon(item.b1_price) : "-";
        const b2Txt = item.b2_price > 0 ? fmtWon(item.b2_price) : "-";
        const slTxt =
          item.effective_stop_loss > 0
            ? item.sl_locked
              ? `<span class="sl-lock" title="매수 시점 J3 고정 손절선">🔒 ${fmtWon(item.effective_stop_loss)}</span>`
              : fmtWon(item.effective_stop_loss)
            : "-";
        const holdPl =
          item.holding_qty > 0 && item.avg_price > 0 && item.last_price > 0
            ? (typeof item.eval_pl === "number"
                ? item.eval_pl
                : Math.round((item.last_price - item.avg_price) * item.holding_qty))
            : null;
        const holdRetHtml =
          item.holding_qty > 0 && typeof item.eval_return_pct === "number" && holdPl !== null
            ? `<span class="sub-line tabular ${plClass(holdPl)}" data-field="eval_return"><strong>${fmtWon(holdPl, { signed: true })} (${fmtRate(item.eval_return_pct)})</strong></span>`
            : `<span class="sub-line tabular" data-field="eval_return"></span>`;
        let holdTxt = "";
        if (!item.active) {
          const rpnl = Number(item.realized_pnl) || 0;
          const rpct = Number(item.realized_pnl_pct) || 0;
          const rCls = plClass(rpnl);
          const closeLabel = item.close_reason ? `종료 (${escapeHtml(item.close_reason)})` : "종료 (매매완료)";
          holdTxt = `<span class="val-flat">${closeLabel}</span><span class="sub-line tabular ${rCls}" data-field="realized_pnl"><strong>실현 ${fmtWon(rpnl, { signed: true })} (${fmtRate(rpct)})</strong></span>`;
        } else if (item.holding_qty > 0) {
          holdTxt = `<strong>${fmtNum(item.holding_qty)}주</strong> / 평단 ${fmtWon(item.avg_price)}${holdRetHtml}`;
        } else {
          holdTxt = '<span class="val-flat">미보유</span>';
        }
        const livePriceCellHtml = renderWatchlistPriceCellHtml(
          item.last_price,
          typeof item.change_rate === "number" ? item.change_rate : null,
          item.exchange || "KRX"
        );

        const rowClasses = [item.active ? "" : "row-inactive", item.is_20_high ? "row-20d-high" : ""].filter(Boolean).join(" ");
        const chartNameBtn = `<button type="button" class="stock-chart-trigger stock-title" data-chart-code="${escapeHtml(item.code)}" data-chart-name="${escapeHtml(item.name)}" title="클릭하여 인터랙티브 차트 및 J존 타점선 보기">${escapeHtml(item.name)}</button>`;
        const titleBlock = item.is_20_high
          ? `<div class="stock-20d-box">
               <div class="stock-20d-title-row">
                 ${chartNameBtn}
                 <span class="stock-code">${escapeHtml(item.code)}</span>
                 <span class="badge badge-20d-high">★ 20봉 신고종가</span>
               </div>
             </div>`
          : `${chartNameBtn}
             <span class="stock-code">${escapeHtml(item.code)}</span>`;

        return `
          <tr
            class="${rowClasses}"
            data-wl-code="${escapeHtml(item.code)}"
            data-wl-active="${item.active ? "1" : "0"}"
            data-wl-qty="${Number(item.holding_qty) || 0}"
            data-wl-avg="${Number(item.avg_price) || 0}"
          >
            <td class="align-left">
              ${titleBlock}
            </td>
            <td class="align-left">
              <strong>${escapeHtml(item.watch_status)}</strong>
              <span class="sub-line">시작 ${escapeHtml(item.watch_start)} / 삭제 ${escapeHtml(item.expire_date)}</span>
            </td>
            <td class="wl-price-cell tabular" data-field="last_price">${livePriceCellHtml}</td>
            <td data-field="ref_high">${refHighTxt}</td>
            <td data-field="b1_price">${b1Txt}</td>
            <td data-field="b2_price">${b2Txt}</td>
            <td data-field="effective_sl">${slTxt}</td>
            <td>${holdTxt}</td>
            <td class="align-center">
              <span class="badge badge-${escapeHtml(item.stage_type)}">${escapeHtml(item.stage_badge)}</span>
            </td>
            <td class="align-center">
              <button
                type="button"
                class="btn btn-danger-outline btn-sm"
                data-delete-code="${escapeHtml(item.code)}"
                data-delete-name="${escapeHtml(item.name)}"
                data-delete-qty="${Number(item.holding_qty) || 0}"
              >삭제</button>
            </td>
          </tr>
        `;
      })
      .join("");
  }

  // ===== 실전계좌 현황 렌더링 =====
  function renderAccount(data) {
    if (!data) return;
    state.account = data;

    if (data.error) {
      els.accountErrorBanner.textContent = `계좌 조회 알림: ${data.error}`;
      els.accountErrorBanner.classList.remove("hidden");
    } else {
      els.accountErrorBanner.classList.add("hidden");
    }

    els.accountMeta.textContent = `15초 간격 자동 갱신 · 갱신 ${data.updated_at || "--:--:--"} (${data.profile || "실전계좌"})`;
    els.accTotalAssets.textContent = fmtWon(data.total_assets);
    els.accTotalAssetsSub.textContent = `예수금 + 평가금액 기준`;

    els.accDeposit.textContent = fmtWon(data.deposit);
    els.accDepositSub.textContent = `D+2 추정 ${fmtWon(data.d2_entra || data.deposit)}`;

    els.accTotalBuy.textContent = fmtWon(data.total_buy_amount);
    els.accTotalEvalSub.textContent = `총 평가금액 ${fmtWon(data.total_eval_amount)}`;

    const plCls = plClass(data.total_eval_pl);
    els.accTotalPl.textContent = fmtWon(data.total_eval_pl, { signed: true });
    els.accTotalPl.className = `tabular ${plCls}`;
    els.accTotalReturn.textContent = fmtRate(data.total_return_rate);
    els.accTotalReturn.className = `tabular ${plCls}`;

    const holdings = Array.isArray(data.holdings) ? data.holdings : [];
    els.holdingsCountText.textContent = String(holdings.length);
    const hasHoldings = holdings.length > 0;
    if (els.realAccountCard) els.realAccountCard.classList.toggle("compact-empty", !hasHoldings);
    if (els.rHoldingsEmptyLine) els.rHoldingsEmptyLine.classList.toggle("hidden", hasHoldings);
    if (els.rHoldingsSummaryInline) els.rHoldingsSummaryInline.classList.toggle("hidden", !hasHoldings);
    if (els.rHoldingsTableWrap) els.rHoldingsTableWrap.classList.toggle("hidden", !hasHoldings);

    if (!Boolean(state.overview?.bot?.test_mode)) {
      updateHeroUnrealizedKpi({
        totalPl: Number(data.total_eval_pl) || 0,
        returnRate: Number(data.total_return_rate) || 0,
        holdCount: holdings.length,
        subText: hasHoldings
          ? `실전 매입 ${fmtWon(data.total_buy_amount)} · 평가 ${fmtWon(data.total_eval_amount)}`
          : "현재 보유 중인 종목이 없습니다.",
      });
    }

    if (!holdings.length) {
      els.holdingsTableBody.innerHTML =
        '<tr><td colspan="7" class="empty-cell">현재 보유 중인 종목이 없습니다.</td></tr>';
      return;
    }

    els.holdingsTableBody.innerHTML = holdings
      .map((h) => {
        const cls = plClass(h.eval_pl);
        return `
          <tr data-hold-code="${escapeHtml(h.code)}" data-hold-qty="${Number(h.qty) || 0}" data-hold-avg="${Number(h.avg_price) || 0}">
            <td class="align-left">
              <button
                type="button"
                class="stock-chart-trigger stock-title"
                data-chart-code="${escapeHtml(h.code)}"
                data-chart-name="${escapeHtml(h.name)}"
                title="클릭하여 인터랙티브 차트 보기"
              >${escapeHtml(h.name)}</button>
              <span class="stock-code">${escapeHtml(h.code)}</span>
            </td>
            <td>${fmtNum(h.qty)}주</td>
            <td>${fmtWon(h.avg_price)}</td>
            <td data-hfield="current_price">${fmtWon(h.current_price)}</td>
            <td data-hfield="eval_amount">${fmtWon(h.eval_amount)}</td>
            <td class="${cls}" data-hfield="eval_pl"><strong>${fmtWon(h.eval_pl, { signed: true })}</strong></td>
            <td class="${cls}" data-hfield="return_rate"><strong>${fmtRate(h.return_rate)}</strong></td>
          </tr>
        `;
      })
      .join("");
  }

  // ===== F존+ 자동 스캐너 렌더링 =====
  function renderScanner(data, { syncInputs = true } = {}) {
    if (!data) return;
    state.scanner = data;
    const cfg = data.config || {};
    const used = Number(data.used_slots) || 0;
    const maxN = Number(cfg.max_stocks) || 5;
    const rem = Math.max(0, maxN - used);

    els.scannerSlotPill.textContent = `감시 슬롯 ${used} / ${maxN} (잔여 ${rem})`;
    els.scannerSlotPill.className = `scanner-slot-pill tabular ${rem === 0 ? "full" : ""}`;
    if (els.jzoneLastScanTime) {
      els.jzoneLastScanTime.textContent = data.last_scan_at || "아직 실행 전";
    }

    if (syncInputs) {
      els.scanMinCap.value = String(cfg.min_market_cap_jo ?? 1.0);
      els.scanMinChange.value = String(cfg.min_change_rate ?? 5.0);
      els.scanMinAmount.value = String(cfg.min_trading_value_eok ?? 1500);
      els.scanMaxStocks.value = String(maxN);
      els.scanAutoTime.value = String(cfg.auto_scan_time || "15:35");
      if (els.scanRequireAboveMa20) {
        els.scanRequireAboveMa20.checked = cfg.require_above_ma20 !== false;
      }
      els.scanRequire20d.checked = Boolean(cfg.require_20d_high);
    }

    const autoOn = Boolean(cfg.auto_scan_enabled);
    els.scanAutoEnabled.checked = autoOn;
    els.scanAutoTimeLabel.textContent = String(cfg.auto_scan_time || "15:35");
    els.scanAutoTag.textContent = autoOn ? "ON" : "OFF";
    els.scanAutoTag.className = `mode-tag ${autoOn ? "on" : "off"}`;

    if (data.last_scan_summary) {
      els.scannerSummaryText.textContent = data.last_scan_summary;
    }

    const rows = Array.isArray(data.results) ? data.results : [];
    const addableCount = rows.filter((r) => r.add_status === "can_add").length;
    if (addableCount > 0 && rem > 0) {
      els.addAllScannedBtn.textContent = `+ 조건 충족 일괄 추가 (${Math.min(addableCount, rem)}종목)`;
      els.addAllScannedBtn.classList.remove("hidden");
    } else {
      els.addAllScannedBtn.classList.add("hidden");
    }

    if (!rows.length) {
      els.scannerResultsWrap.classList.add("hidden");
      return;
    }

    els.scannerResultsWrap.classList.remove("hidden");
    els.scannerResultsBody.innerHTML = rows
      .map((item) => {
        const capTxt =
          Number(item.market_cap_jo) >= 1
            ? `${Number(item.market_cap_jo).toFixed(2)}조`
            : `${fmtNum(item.market_cap_eok)}억`;
        const chgCls = plClass(item.change_rate);
        const bullBadge = item.is_bullish
          ? '<span class="badge badge-up">양봉</span>'
          : '<span class="badge badge-muted">음봉</span>';
        const ma20Px = Number(item.ma20_price) || 0;
        const ma20Bars = Number(item.ma20_bar_count) || 0;
        const ma20Valid = item.ma20_valid !== false && ma20Px > 0;
        const ma20Badge = ma20Valid
          ? item.is_above_ma20
            ? `<span class="badge badge-info" title="일봉 20MA: ${fmtWon(ma20Px)}">20선 위</span>`
            : `<span class="badge badge-muted" title="일봉 20MA: ${fmtWon(ma20Px)}">20선 아래</span>`
          : (ma20Bars > 0 && ma20Bars < 20
              ? `<span class="badge badge-warn" title="일봉 ${ma20Bars}개(20봉 미만)">20선 부족</span>`
              : "");
        const ma20SubLine = ma20Px > 0
          ? `<span class="scanner-ma20-sub tabular">20선 ${fmtWon(ma20Px)}${
              item.current_price > 0
                ? ` (${fmtRate(((item.current_price - ma20Px) / ma20Px) * 100)})`
                : ""
            }</span>`
          : "";
        const high20Badge = item.is_20d_high
          ? '<span class="badge badge-20d-high">★ 20봉 신고종가</span>'
          : '<span class="badge badge-muted">일반</span>';

        let actionHtml = "";
        if (item.add_status === "can_add") {
          actionHtml = `<button type="button" class="btn btn-primary btn-sm" data-scan-add-code="${escapeHtml(item.code)}" data-scan-add-name="${escapeHtml(item.name)}">+ 관심종목 추가</button>`;
        } else if (item.add_status === "already_added") {
          actionHtml = '<span class="badge badge-info">이미 등록됨</span>';
        } else if (item.add_status === "blocked_completed_today") {
          actionHtml = '<span class="badge badge-warn">당일 청산 차단</span>';
        } else if (item.add_status === "limit_reached") {
          actionHtml = '<span class="badge badge-warn">최대 종목 도달</span>';
        } else {
          actionHtml = `<span class="badge badge-muted">${escapeHtml(item.filter_reason || "조건 미달")}</span>`;
        }

        const trCls = [item.passed_all ? "" : "row-inactive", item.is_20d_high ? "row-20d-high" : ""].filter(Boolean).join(" ");
        const scanChartBtn = `<button type="button" class="stock-chart-trigger stock-title" data-chart-code="${escapeHtml(item.code)}" data-chart-name="${escapeHtml(item.name)}" title="클릭하여 인터랙티브 차트 보기">${escapeHtml(item.name)}</button>`;
        const stockCellHtml = item.is_20d_high
          ? `<div class="stock-20d-box">
               <div class="stock-20d-title-row">
                 ${scanChartBtn}
                 <span class="stock-code">${escapeHtml(item.code)}</span>
               </div>
               <span class="sub-line">${escapeHtml(item.market_name || "")} · ★ 20봉 신고종가</span>
             </div>`
          : `${scanChartBtn}
             <span class="stock-code">${escapeHtml(item.code)}</span>
             <span class="sub-line">${escapeHtml(item.market_name || "")}</span>`;
        const exScopeTag = item.exchange_scope ? `<span class="tv-exchange-tag">${escapeHtml(item.exchange_scope)}</span>` : "";

        return `
          <tr class="${trCls}">
            <td class="align-left">
              ${stockCellHtml}
            </td>
            <td><strong>${capTxt}</strong><span class="sub-line">${fmtNum(item.market_cap_eok)}억</span></td>
            <td>
              <strong>${fmtWon(item.current_price)}</strong>
              <span class="sub-line ${chgCls}"><strong>${fmtRate(item.change_rate)}</strong></span>
            </td>
            <td><strong>${fmtNum(item.trading_value_eok)}억</strong><span class="sub-line">${exScopeTag}</span></td>
            <td class="align-center">
              <div>${bullBadge} ${ma20Badge} ${high20Badge}</div>
              ${ma20SubLine}
            </td>
            <td>
              <strong>${fmtWon(item.ref_high)}</strong>
              <span class="scanner-jzone-sub">J1 ${fmtNum(item.b1_price)} · J2 ${fmtNum(item.b2_price)} · J3 ${fmtNum(item.b3_price)}</span>
            </td>
            <td class="align-center">${actionHtml}</td>
          </tr>
        `;
      })
      .join("");
  }

  // ===== 일별 수익률 그래프 렌더링 (Chart.js) =====
  function renderDailyPnl(data) {
    if (!data) return;
    state.pnlData = data;

    const srcHint = data.backfilled_from_api ? "실전계좌 실현손익 + 일별 평가자산 누적" : "fzone_daily_pnl.json 자동 누적";
    els.pnlMeta.textContent = `${srcHint} · 갱신 ${data.updated_at || "--:--:--"}`;

    const s = data.summary || {};
    const cumCls = plClass(s.cum_return_pct);
    els.pnlCumReturn.textContent = fmtRate(s.cum_return_pct);
    els.pnlCumReturn.className = `pnl-badge-val tabular ${cumCls}`;

    const todayCls = plClass(s.today_pnl);
    els.pnlTodayReturn.textContent = fmtRate(s.today_return_pct);
    els.pnlTodayReturn.className = `pnl-badge-val tabular ${todayCls}`;
    els.pnlTodayAmt.textContent = fmtWon(s.today_pnl, { signed: true });
    els.pnlTodayAmt.className = `pnl-badge-sub tabular ${todayCls}`;

    els.pnlWinLoss.innerHTML = `<span class="val-up">${s.win_days || 0}일</span> / <span class="val-down">${s.loss_days || 0}일</span>`;
    els.pnlWinRate.textContent = `승률 ${(Number(s.win_rate) || 0).toFixed(1)}% (보합 ${s.flat_days || 0}일)`;

    els.pnlTodayAssets.textContent = s.today_assets > 0 ? fmtWon(s.today_assets) : "-";
    els.pnlInitialCap.textContent =
      data.initial_capital > 0 ? `기준원금 ${fmtWon(data.initial_capital)}` : "기준원금 산정 대기";

    if (data.notice) {
      els.pnlNotice.textContent = data.notice;
      els.pnlNotice.classList.remove("hidden");
    } else {
      els.pnlNotice.classList.add("hidden");
    }

    const records = Array.isArray(data.records) ? data.records : [];
    if (!records.length) {
      if (state.pnlChart) {
        state.pnlChart.destroy();
        state.pnlChart = null;
      }
      els.pnlChartEmpty.textContent =
        "아직 기록된 일별 수익률 데이터가 없습니다. 실전계좌 현황이 조회되면 오늘 날짜부터 자동 누적됩니다.";
      els.pnlChartEmpty.classList.remove("hidden");
      return;
    }

    if (typeof window.Chart === "undefined") {
      els.pnlChartEmpty.textContent = "차트 라이브러리(Chart.js)를 불러오지 못했습니다. 네트워크 연결을 확인해 주세요.";
      els.pnlChartEmpty.classList.remove("hidden");
      return;
    }
    els.pnlChartEmpty.classList.add("hidden");

    const labels = records.map((r) => String(r.date || "").slice(5)); // MM-DD
    const dailyRates = records.map((r) => Number(r.daily_return_pct) || 0);
    const cumRates = records.map((r) => Number(r.cum_return_pct) || 0);
    const barBgColors = dailyRates.map((v) =>
      v > 0 ? "rgba(255, 91, 98, 0.78)" : v < 0 ? "rgba(76, 154, 255, 0.78)" : "rgba(139, 149, 165, 0.55)"
    );
    const barBorderColors = dailyRates.map((v) => (v > 0 ? "#ff5b62" : v < 0 ? "#4c9aff" : "#8b95a5"));

    const datasets = [];
    if (state.pnlMode === "both" || state.pnlMode === "daily") {
      datasets.push({
        type: "bar",
        label: "일별 수익률 (%)",
        data: dailyRates,
        backgroundColor: barBgColors,
        borderColor: barBorderColors,
        borderWidth: 1,
        borderRadius: 5,
        maxBarThickness: 36,
        order: 2,
      });
    }
    if (state.pnlMode === "both" || state.pnlMode === "cum") {
      datasets.push({
        type: "line",
        label: "누적 수익률 (%)",
        data: cumRates,
        borderColor: "#fbbf24",
        backgroundColor: "rgba(251, 191, 36, 0.14)",
        borderWidth: 2.2,
        pointRadius: records.length <= 15 ? 4 : 2.5,
        pointHoverRadius: 6,
        pointBackgroundColor: "#fbbf24",
        pointBorderColor: "#0d121b",
        pointBorderWidth: 1.5,
        tension: 0.25,
        fill: state.pnlMode === "cum",
        order: 1,
      });
    }

    if (state.pnlChart) {
      state.pnlChart.destroy();
      state.pnlChart = null;
    }

    const ctx = els.dailyPnlChart.getContext("2d");
    state.pnlChart = new window.Chart(ctx, {
      data: { labels, datasets },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: { duration: 220 },
        interaction: { mode: "index", intersect: false },
        plugins: {
          legend: {
            display: true,
            position: "top",
            align: "end",
            labels: {
              color: "#9aa6b8",
              boxWidth: 12,
              boxHeight: 12,
              padding: 14,
              font: { size: 11.5, weight: "600" },
            },
          },
          tooltip: {
            backgroundColor: "rgba(15, 21, 33, 0.96)",
            borderColor: "#2e3b52",
            borderWidth: 1,
            titleColor: "#eef2f7",
            bodyColor: "#cbd5e1",
            padding: 11,
            displayColors: true,
            callbacks: {
              title: (items) => {
                const idx = items?.[0]?.dataIndex ?? -1;
                return idx >= 0 && records[idx] ? records[idx].date : "";
              },
              label: () => null,
              afterBody: (items) => {
                const idx = items?.[0]?.dataIndex ?? -1;
                const r = records[idx];
                if (!r) return [];
                return [
                  `일별 수익률: ${fmtRate(r.daily_return_pct)}`,
                  `당일 손익: ${fmtWon(r.daily_pnl, { signed: true })}`,
                  `누적 수익률: ${fmtRate(r.cum_return_pct)}`,
                  `총 평가자산: ${fmtWon(r.total_assets)}`,
                ];
              },
            },
          },
        },
        scales: {
          x: {
            grid: { color: "rgba(255, 255, 255, 0.04)" },
            ticks: { color: "#9aa6b8", font: { size: 11.5 } },
          },
          y: {
            grid: {
              color: (ctxTick) =>
                ctxTick.tick && ctxTick.tick.value === 0
                  ? "rgba(255, 255, 255, 0.24)"
                  : "rgba(255, 255, 255, 0.055)",
            },
            ticks: {
              color: "#9aa6b8",
              font: { size: 11.5 },
              callback: (v) => `${Number(v) > 0 ? "+" : ""}${Number(v).toFixed(1)}%`,
            },
          },
        },
      },
    });
  }

  // ===== 하단 [일별 수익률 | 실시간 로그] 통합 탭 전환 =====
  function setLogVisibility(visible) {
    state.logVisible = Boolean(visible);
    state.bottomTab = state.logVisible ? "log" : "pnl";
    els.logPanelCard?.classList.toggle("hidden", !state.logVisible);
    els.dailyPnlCard?.classList.toggle("hidden", state.logVisible);
    els.bottomLogToolbar?.classList.toggle("hidden", !state.logVisible);
    els.bottomPnlToolbar?.classList.toggle("hidden", state.logVisible);
    els.logMeta?.classList.toggle("hidden", !state.logVisible);
    els.pnlMeta?.classList.toggle("hidden", state.logVisible);
    els.bottomTabPnlBtn?.classList.toggle("active", !state.logVisible);
    els.bottomTabPnlBtn?.setAttribute("aria-selected", !state.logVisible ? "true" : "false");
    els.bottomTabLogBtn?.classList.toggle("active", state.logVisible);
    els.bottomTabLogBtn?.setAttribute("aria-selected", state.logVisible ? "true" : "false");
    if (state.logVisible) {
      fetchLogs({ force: true });
    }
  }

  // ===== 로그 뷰어 렌더링 =====
  function classifyLogLine(line) {
    if (line.includes("[ERROR]")) return "error";
    if (line.includes("[TRADE]")) return "trade";
    if (line.includes("[JZONE]") || line.includes("[FZONE]") || line.includes("[고점갱신]")) return "fzone";
    if (line.includes("[BUDGET]")) return "budget";
    if (line.includes("[WARN]")) return "warn";
    return "";
  }

  function renderLogs(data) {
    if (!data) return;
    const lines = Array.isArray(data.lines) ? data.lines : [];
    els.logMeta.textContent = `fzone_log.txt 최근 ${lines.length}줄 (전체 ${fmtNum(data.total_lines)}줄) · 갱신 ${data.updated_at || "--:--:--"}`;

    if (!lines.length) {
      els.logViewer.innerHTML = '<div class="log-line">표시할 로그가 없습니다.</div>';
      return;
    }

    els.logViewer.innerHTML = lines
      .map((line) => `<div class="log-line ${classifyLogLine(line)}">${escapeHtml(line)}</div>`)
      .join("");

    if (els.autoScrollLog.checked) {
      els.logViewer.scrollTop = els.logViewer.scrollHeight;
    }
  }

  // ===== 매매 달력 렌더링 =====
  function renderCalendar(data) {
    if (!data) return;
    state.calendarData = data;
    els.calMonthTitle.textContent = `${data.year}년 ${data.month}월`;

    const srcLabel =
      data.data_source === "kiwoom_api"
        ? "키움 실전계좌 API(ka10074/ka10073) + 봇 매매이력"
        : data.data_source === "future_month"
        ? "미래 월"
        : "로컬 봇 매매이력(fzone_history.json)";
    els.calSourceMeta.textContent = `${srcLabel} · 갱신 ${data.updated_at || "--:--:--"}`;

    if (data.api_error) {
      els.calErrorBanner.textContent = `키움 실현손익 API 참고: ${data.api_error} (로컬 fzone_history.json 기준으로 표시 중)`;
      els.calErrorBanner.classList.remove("hidden");
    } else {
      els.calErrorBanner.classList.add("hidden");
    }

    const s = data.summary || {};
    const plCls = plClass(s.realized_pl);
    els.calSumPl.textContent = fmtWon(s.realized_pl, { signed: true });
    els.calSumPl.className = `summary-value tabular ${plCls}`;
    els.calSumFee.textContent = `제비용(수수료·세금) ${fmtWon(s.commission_tax)}`;

    const retCls = plClass(s.cum_return_rate);
    els.calSumReturn.textContent = fmtRate(s.cum_return_rate);
    els.calSumReturn.className = `summary-value tabular ${retCls}`;
    els.calAvgReturn.textContent = `일평균 수익률 ${fmtRate(s.avg_daily_return_rate)}`;

    els.calWinLoss.innerHTML = `<span class="val-up">${s.win_days || 0}승</span> / <span class="val-down">${s.loss_days || 0}패</span>`;
    els.calWinRate.textContent = `승률 ${(Number(s.win_rate) || 0).toFixed(1)}%`;

    els.calTotalTrades.textContent = `${fmtNum(s.total_trades)}건`;
    els.calBuySellAmt.textContent = `매수 ${fmtWon(s.buy_amt)} / 매도 ${fmtWon(s.sell_amt)}`;

    // 달력 셀 구성 (일=0 ~ 토=6)
    const firstWeekday = new Date(data.year, data.month - 1, 1).getDay();
    const daysInMonth = new Date(data.year, data.month, 0).getDate();
    const daysMap = data.days || {};
    const cells = [];

    for (let i = 0; i < firstWeekday; i += 1) {
      cells.push('<div class="cal-cell empty" aria-hidden="true"></div>');
    }

    for (let day = 1; day <= daysInMonth; day += 1) {
      const iso = `${data.year}-${String(data.month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
      const dow = (firstWeekday + day - 1) % 7;
      const isWeekend = dow === 0 || dow === 6;
      const isToday = iso === data.today;
      const info = daysMap[iso];

      const classes = ["cal-cell"];
      if (dow === 0) classes.push("sun");
      if (dow === 6) classes.push("sat");
      if (isWeekend) classes.push("weekend");
      if (isToday) classes.push("today");

      let metricsHtml = "";
      let badgeHtml = "";
      if (info && (info.has_realized || info.trade_count > 0)) {
        if (info.has_realized) {
          if (info.realized_pl > 0) classes.push("day-profit");
          else if (info.realized_pl < 0) classes.push("day-loss");
          const c = plClass(info.realized_pl);
          metricsHtml = `
            <div class="cal-cell-metrics">
              <span class="cal-pl ${c}">${fmtWon(info.realized_pl, { signed: true })}</span>
              <span class="cal-ret ${c}">${fmtRate(info.return_rate)}</span>
            </div>
          `;
        } else {
          metricsHtml = `<div class="cal-cell-metrics"><span class="cal-ret val-flat">매수 ${info.trade_count}건</span></div>`;
        }
        badgeHtml = `<span class="cal-trade-cnt">${info.trade_count}건</span>`;
      }

      cells.push(`
        <button type="button" class="${classes.join(" ")}" data-cal-date="${iso}">
          <div class="cal-cell-top">
            <span class="cal-day-num">${day}</span>
            ${badgeHtml}
          </div>
          ${metricsHtml}
        </button>
      `);
    }

    els.calendarGrid.innerHTML = cells.join("");
  }

  function openDayDetailModal(isoDate) {
    const info = state.calendarData?.days?.[isoDate];
    els.dayDetailTitle.textContent = `${isoDate} 매매 상세 내역`;

    if (!info || (!info.has_realized && !(info.bot_executions || []).length && !(info.realized_stocks || []).length)) {
      els.dayDetailSummary.innerHTML = "<span>해당 날짜에 매매 내역이 없습니다.</span>";
      els.dayDetailBody.innerHTML = '<div class="empty-cell">매매 체결 및 실현손익 기록이 없습니다.</div>';
      els.dayDetailModal.classList.remove("hidden");
      return;
    }

    const c = plClass(info.realized_pl);
    els.dayDetailSummary.innerHTML = `
      <span>실현손익 <strong class="${c}">${fmtWon(info.realized_pl, { signed: true })}</strong></span>
      <span>수익률 <strong class="${c}">${fmtRate(info.return_rate)}</strong></span>
      <span>매수 ${fmtWon(info.buy_amt)}</span>
      <span>매도 ${fmtWon(info.sell_amt)}</span>
      <span>제비용 ${fmtWon(info.commission_tax)}</span>
    `;

    const parts = [];
    const realizedStocks = Array.isArray(info.realized_stocks) ? info.realized_stocks : [];
    if (realizedStocks.length) {
      const rows = realizedStocks
        .map((st) => {
          const sc = plClass(st.realized_pl);
          return `
            <tr>
              <td class="align-left">
                <span class="stock-title">${escapeHtml(st.name)}</span>
                <span class="stock-code">${escapeHtml(st.code)}</span>
              </td>
              <td class="align-center"><span class="badge badge-muted">${escapeHtml(st.label)}</span></td>
              <td>${fmtNum(st.qty)}주</td>
              <td>${fmtWon(st.avg_price)}</td>
              <td>${fmtWon(st.exec_price)}</td>
              <td class="${sc}"><strong>${fmtWon(st.realized_pl, { signed: true })}</strong></td>
              <td class="${sc}"><strong>${fmtRate(st.return_rate)}</strong></td>
            </tr>
          `;
        })
        .join("");

      parts.push(`
        <div class="detail-section-label">종목별 실현손익 (키움 실전계좌 공식 집계)</div>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th class="align-left">종목명(코드)</th>
                <th class="align-center">구분</th>
                <th>수량</th>
                <th>매입평단가</th>
                <th>매도평단가</th>
                <th>실현손익(원)</th>
                <th>수익률(%)</th>
              </tr>
            </thead>
            <tbody>${rows}</tbody>
          </table>
        </div>
      `);
    }

    const botExecs = Array.isArray(info.bot_executions) ? info.bot_executions : [];
    if (botExecs.length) {
      const rows = botExecs
        .map((ex) => {
          const isBuy = ex.side === "buy";
          const sideBadge = isBuy
            ? `<span class="badge badge-buy">${escapeHtml(ex.label || "매수")}</span>`
            : `<span class="badge badge-info">${escapeHtml(ex.label || "매도")}</span>`;
          const sc = isBuy ? "val-flat" : plClass(ex.realized_pl);
          const plTxt = isBuy ? "-" : fmtWon(ex.realized_pl, { signed: true });
          const rtTxt = isBuy || ex.return_rate === null || ex.return_rate === undefined ? "-" : fmtRate(ex.return_rate);
          const timeStr = (ex.timestamp || "").slice(11, 19) || "-";
          return `
            <tr>
              <td class="align-center">${escapeHtml(timeStr)}</td>
              <td class="align-left">
                <span class="stock-title">${escapeHtml(ex.name)}</span>
                <span class="stock-code">${escapeHtml(ex.code)}</span>
              </td>
              <td class="align-center">${sideBadge}</td>
              <td>${fmtNum(ex.qty)}주</td>
              <td>${fmtWon(ex.avg_price)} / ${fmtWon(ex.exec_price)}</td>
              <td class="${sc}">${plTxt}</td>
              <td class="${sc}">${rtTxt}</td>
            </tr>
          `;
        })
        .join("");

      parts.push(`
        <div class="detail-section-label">J존 봇 상세 체결 이력 (fzone_history.json)</div>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th class="align-center">시각</th>
                <th class="align-left">종목명(코드)</th>
                <th class="align-center">매수/매도 구분</th>
                <th>수량</th>
                <th>평단가 / 체결가</th>
                <th>추정손익</th>
                <th>수익률</th>
              </tr>
            </thead>
            <tbody>${rows}</tbody>
          </table>
        </div>
      `);
    }

    els.dayDetailBody.innerHTML = parts.join("");
    els.dayDetailModal.classList.remove("hidden");
  }

  function closeDayDetailModal() {
    els.dayDetailModal.classList.add("hidden");
  }

  // ===== API 호출 =====
  async function fetchOverview() {
    try {
      const res = await fetch("/api/overview", { cache: "no-store" });
      if (!res.ok) return;
      renderOverview(await res.json());
    } catch (_) {}
  }

  async function fetchLogs({ force = false } = {}) {
    if (!state.logVisible && !force) return;
    try {
      const res = await fetch("/api/logs?lines=100", { cache: "no-store" });
      if (!res.ok) return;
      renderLogs(await res.json());
    } catch (_) {}
  }

  async function fetchScannerConfig({ syncInputs = true } = {}) {
    try {
      const res = await fetch("/api/scanner/config", { cache: "no-store" });
      if (!res.ok) return;
      renderScanner(await res.json(), { syncInputs });
    } catch (_) {}
  }

  function buildScannerConfigPayload() {
    return {
      min_market_cap_jo: Number(els.scanMinCap.value) || 0,
      min_change_rate: Number(els.scanMinChange.value) || 0,
      min_trading_value_eok: Number(els.scanMinAmount.value) || 0,
      require_20d_high: Boolean(els.scanRequire20d.checked),
      require_above_ma20: els.scanRequireAboveMa20 ? Boolean(els.scanRequireAboveMa20.checked) : true,
      max_stocks: parseInt(els.scanMaxStocks.value, 10) || 5,
      auto_scan_enabled: Boolean(els.scanAutoEnabled.checked),
      auto_scan_time: String(els.scanAutoTime.value || "15:35"),
    };
  }

  async function saveScannerConfig({ silentNotice = false } = {}) {
    els.saveScannerConfigBtn.disabled = true;
    try {
      const res = await fetch("/api/scanner/config", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(buildScannerConfigPayload()),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      renderScanner(data.scanner, { syncInputs: true });
      fetchLogs();
      if (!silentNotice) {
        showScannerFeedback("F존+ 자동 스캐너 설정을 fzone_scanner_config.json에 영구 저장했습니다.", "success");
      }
    } catch (err) {
      showScannerFeedback(`스캐너 설정 저장 실패: ${err.message}`, "error");
      fetchScannerConfig({ syncInputs: true });
    } finally {
      els.saveScannerConfigBtn.disabled = false;
    }
  }

  async function runScannerNow() {
    if (state.scanning) return;
    // 접혀 있으면 스캔 결과 확인을 위해 자동 펼침
    if (state.scannerCollapsed) {
      state.scannerCollapsed = false;
      els.scannerBody?.classList.remove("hidden");
      els.scannerCard?.classList.add("is-open");
      if (els.toggleScannerBodyBtn) els.toggleScannerBodyBtn.textContent = "설정 접기 ▴";
      const nToggle = document.getElementById("toggleNzoneScannerBodyBtn");
      if (nToggle) nToggle.textContent = "설정 접기 ▴";
    }
    state.scanning = true;
    els.runScanBtn.disabled = true;
    els.runScanBtn.textContent = "스캔 중...";
    els.scannerFeedback.classList.add("hidden");

    try {
      // [🔍 지금 스캔] 클릭 시 현재 UI 입력값·체크박스(20선 위 필터 등)를 먼저 백엔드에 자동 저장해 불일치 방지
      const cfgRes = await fetch("/api/scanner/config", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(buildScannerConfigPayload()),
      });
      if (!cfgRes.ok) {
        const cfgErr = await cfgRes.json().catch(() => ({}));
        throw new Error(cfgErr.detail || `스캐너 설정 동기화 실패 (HTTP ${cfgRes.status})`);
      }

      const res = await fetch("/api/scanner/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ auto_add: false }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      renderScanner(data.scanner, { syncInputs: false });
      renderOverview(data.overview);
      fetchLogs();
      const r = data.result || {};
      if (r.passed_count > 0) {
        showScannerFeedback(
          `${r.summary} — 아래 표에서 [+ 관심종목 추가] 또는 [+ 조건 충족 일괄 추가]로 등록할 수 있습니다.`,
          "success"
        );
      } else {
        showScannerFeedback(
          `${r.summary} — 현재 설정 조건을 모두 충족하는 종목이 없습니다.`,
          "success"
        );
      }
    } catch (err) {
      showScannerFeedback(`F존+ 스캔 오류: ${err.message}`, "error");
    } finally {
      state.scanning = false;
      els.runScanBtn.disabled = false;
      els.runScanBtn.textContent = "🔍 지금 스캔";
    }
  }

  async function addScannedStock({ code = null, autoFill = false } = {}) {
    try {
      const res = await fetch("/api/scanner/add", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code, auto_fill: autoFill }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      renderScanner(data.scanner, { syncInputs: false });
      renderOverview(data.overview);
      fetchLogs();
      const added = data.result?.added || [];
      const names = added.map((a) => `${a.name}(${a.code})`).join(", ");
      showScannerFeedback(
        `관심종목 추가 완료 (${added.length}종목): ${names} — 당일 고가 기준 J1/J2/J3 자동 계산 반영`,
        "success"
      );
    } catch (err) {
      showScannerFeedback(`관심종목 추가 실패: ${err.message}`, "error");
    }
  }

  async function fetchDailyPnl({ force = false } = {}) {
    if (force) {
      els.refreshPnlBtn.disabled = true;
      els.refreshPnlBtn.textContent = "...";
    }
    try {
      const res = await fetch(
        `/api/daily-pnl?range=${encodeURIComponent(state.pnlRange)}&force=${force ? "true" : "false"}`,
        { cache: "no-store" }
      );
      if (!res.ok) return;
      renderDailyPnl(await res.json());
    } catch (_) {
    } finally {
      if (force) {
        els.refreshPnlBtn.disabled = false;
        els.refreshPnlBtn.textContent = "↻";
      }
    }
  }

  async function fetchAccount({ force = false } = {}) {
    if (force) {
      els.refreshAccountBtn.disabled = true;
      els.refreshAccountBtn.textContent = "조회 중...";
    }
    try {
      const res = await fetch(`/api/account?force=${force ? "true" : "false"}`, { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      renderAccount(data);
      // 계좌 예수금 갱신 후 상단 예산 요약 및 일별 수익률 그래프 즉시 반영
      fetchOverview();
      fetchDailyPnl({ force: false });
    } catch (_) {
    } finally {
      if (force) {
        els.refreshAccountBtn.disabled = false;
        els.refreshAccountBtn.textContent = "↻ 계좌 새로고침";
      }
    }
  }

  async function fetchCalendar({ force = false } = {}) {
    if (force) {
      els.calRefreshBtn.disabled = true;
      els.calRefreshBtn.textContent = "조회 중...";
    }
    try {
      const res = await fetch(
        `/api/calendar?year=${state.calYear}&month=${state.calMonth}&force=${force ? "true" : "false"}`,
        { cache: "no-store" }
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      renderCalendar(await res.json());
    } catch (err) {
      els.calErrorBanner.textContent = `달력 데이터 조회 오류: ${err.message}`;
      els.calErrorBanner.classList.remove("hidden");
    } finally {
      if (force) {
        els.calRefreshBtn.disabled = false;
        els.calRefreshBtn.textContent = "↻ 내역 새로고침";
      }
    }
  }

  async function startBot() {
    els.startBotBtn.disabled = true;
    try {
      const res = await fetch("/api/bot/start", { method: "POST" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      renderOverview(data.overview);
      fetchLogs();
      showNotice("🐵 잔나비 봇을 실행했습니다.", "success");
    } catch (err) {
      showNotice(`봇 실행 실패: ${err.message}`, "error", 7000);
      fetchOverview();
    }
  }

  async function stopBot() {
    els.stopBotBtn.disabled = true;
    try {
      const res = await fetch("/api/bot/stop", { method: "POST" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      renderOverview(data.overview);
      fetchLogs();
      showNotice("🐵 잔나비 봇을 중지했습니다.", "warn");
    } catch (err) {
      showNotice(`봇 중지 실패: ${err.message}`, "error");
      fetchOverview();
    }
  }

  async function applyTradingConfig({
    profile,
    realMaxCap,
    maxSlots = els.maxSlotsSelect ? parseMaxSlotsInput() : (Number(state.trading?.max_slots) || 4),
    nxtEnabled = els.nxtEnabledToggle ? Boolean(els.nxtEnabledToggle.checked) : true,
    nxtPremarketRef = els.nxtPremarketRefToggle ? Boolean(els.nxtPremarketRefToggle.checked) : false,
    pyramidMode = els.pyramidModeToggle ? Boolean(els.pyramidModeToggle.checked) : false,
    jzoneEnabled = els.jzoneEnabledToggle ? Boolean(els.jzoneEnabledToggle.checked) : true,
    nzoneEnabled = els.nzoneEnabledToggle ? Boolean(els.nzoneEnabledToggle.checked) : true,
    confirmedReal = false,
  }) {
    const safeSlots = maxSlots >= 1 && maxSlots <= 10 ? maxSlots : (Number(state.trading?.max_slots) || 4);
    try {
      const res = await fetch("/api/trading-config", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          profile,
          real_max_per_stock_krw: realMaxCap,
          max_slots: safeSlots,
          nxt_enabled: nxtEnabled,
          nxt_premarket_ref_high_enabled: nxtPremarketRef,
          pyramid_mode_enabled: pyramidMode,
          jzone_enabled: jzoneEnabled,
          nzone_enabled: nzoneEnabled,
          confirmed_real: confirmedReal,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      renderTradingMode(data.trading, { syncCapInput: true });
      renderOverview(data.overview);
      fetchAccount({ force: true });
      fetchLogs();
      const capText = formatCapLabel(data.trading.real_max_per_stock_krw);
      const savedSlots = Number(data.trading.max_slots) || 4;
      const savedPct = formatSlotPct(savedSlots);
      const pyramidText = data.trading.pyramid_mode_enabled
        ? "🔥 불타기(+2%) ON"
        : "불타기 OFF";
      const zoneText = `J존 ${data.trading.jzone_enabled !== false ? "ON" : "OFF"} · N존 ${data.trading.nzone_enabled !== false ? "ON" : "OFF"}`;
      showNotice(
        data.trading.mode === "real"
          ? `🔴 실전(real) 설정 적용 · 통합 ${savedSlots}슬롯(${savedPct}%) · ${zoneText} · ${pyramidText} · 한도: ${capText} · NXT ${data.trading.nxt_enabled ? "ON" : "OFF"}`
          : `계좌/전략 설정 저장 완료: 통합 ${savedSlots}슬롯(${savedPct}%) · ${zoneText} · ${pyramidText} · 한도: ${capText} · NXT ${data.trading.nxt_enabled ? "ON" : "OFF"}`,
        data.trading.mode === "real" ? "info" : "success",
        6000
      );
    } catch (err) {
      showNotice(`계좌/전략 설정 변경 실패: ${err.message}`, "error", 7000);
      fetchOverview();
    }
  }

  function openRealModeModal() {
    const cap = Math.max(0, parseRealCapInput());
    els.realModalCapText.textContent = formatCapLabel(cap);
    els.realModeCheckInput.checked = false;
    els.realModeConfirmBtn.disabled = true;
    els.realModeModal.classList.remove("hidden");
  }

  function closeRealModeModal() {
    els.realModeModal.classList.add("hidden");
  }

  async function applyTestMode(nextValue) {
    try {
      const res = await fetch("/api/bot/test-mode", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ test_mode: nextValue }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      renderOverview(data.overview);
      fetchLogs();
      const restartHint = data.result?.restart_needed
        ? " (실행 중인 봇에 반영하려면 중지 후 다시 실행해 주세요.)"
        : "";
      showNotice(
        nextValue
          ? `연습 모드(TEST_MODE=ON)로 전환했습니다.${restartHint}`
          : `실제 실전주문 모드(TEST_MODE=OFF)로 전환했습니다.${restartHint}`,
        nextValue ? "info" : "warn",
        6000
      );
    } catch (err) {
      showNotice(`TEST_MODE 변경 오류: ${err.message}`, "error");
      fetchOverview();
    }
  }

  async function handleAddWatchlist(e) {
    e.preventDefault();
    const query = els.addStockQuery.value.trim();
    const cdate = els.addConfirmedDate.value;
    const activeZone = window.FzoneNzoneUI?.getActiveWatchlistZone?.() || "J";
    if (!query) return;

    els.addStockBtn.disabled = true;
    els.addStockBtn.textContent = "추가 중...";
    els.watchlistFeedback.classList.add("hidden");

    try {
      const res = await fetch("/api/watchlist", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query, confirmed_date: cdate, zone: activeZone }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      els.addStockQuery.value = "";
      renderOverview(data.overview);
      fetchScannerConfig({ syncInputs: false });
      fetchLogs();
      const r = data.result;
      const zoneLabel = r.zone === "N" ? "N존" : "J존";
      showWatchlistFeedback(
        `[${zoneLabel}] '${r.name}(${r.code})' 추가 완료 (감시 시작: ${r.watch_start} / 자동 삭제 예정: ${r.expire_date})`,
        "success"
      );
    } catch (err) {
      showWatchlistFeedback(`종목 추가 실패: ${err.message}`, "error");
    } finally {
      els.addStockBtn.disabled = false;
      const curZone = window.FzoneNzoneUI?.getActiveWatchlistZone?.() || "J";
      els.addStockBtn.textContent = curZone === "N" ? "+ N존 추가" : "+ J존 추가";
    }
  }

  async function deleteWatchlistStock(code) {
    try {
      const res = await fetch(`/api/watchlist/${encodeURIComponent(code)}`, { method: "DELETE" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      renderOverview(data.overview);
      fetchScannerConfig({ syncInputs: false });
      fetchLogs();
      showWatchlistFeedback(`'${data.result?.name || code}(${code})' 종목을 관심목록에서 삭제했습니다.`, "success");
    } catch (err) {
      showWatchlistFeedback(`삭제 오류: ${err.message}`, "error");
    }
  }

  async function refreshWatchlistPrices({ auto = false } = {}) {
    if (state.refreshingWatchlist) return;
    state.refreshingWatchlist = true;
    if (!auto) {
      els.refreshWatchlistBtn.disabled = true;
      els.refreshWatchlistBtn.textContent = "가격 조회 중...";
      els.watchlistFeedback.classList.add("hidden");
    }

    try {
      const res = await fetch(`/api/watchlist/refresh?auto=${auto ? "true" : "false"}`, { method: "POST" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      renderOverview(data.overview);
      const r = data.result || {};
      const updatedCnt = Number(r.updated_count) || 0;
      const failedCnt = Number(r.failed_count) || 0;
      const changedCnt = Number(r.ref_high_changed_count) || 0;
      const updatedAt = r.updated_at ? ` (${r.updated_at})` : "";

      if (!auto || changedCnt > 0 || failedCnt > 0) {
        fetchLogs();
      }

      if (!auto) {
        if (failedCnt > 0) {
          const firstErr = Array.isArray(r.errors) && r.errors.length ? ` · ${r.errors[0]}` : "";
          showWatchlistFeedback(
            `${updatedCnt}종목 최신 가격·J존 갱신 완료 / ${failedCnt}종목 실패${updatedAt}${firstErr}`,
            "error"
          );
        } else if (updatedCnt > 0) {
          const changeTxt = changedCnt > 0 ? ` (기준고점 갱신 ${changedCnt}종목)` : "";
          showWatchlistFeedback(
            `${updatedCnt}개 관심 종목의 현재가·당일 고가·기준고점(J1/J2/J3)을 최신으로 갱신했습니다.${changeTxt}${updatedAt}`,
            "success"
          );
        } else {
          showWatchlistFeedback("갱신할 활성 관심 종목이 없습니다.", "success");
        }
      } else if (changedCnt > 0) {
        showNotice(`당일 고점 돌파로 ${changedCnt}개 종목의 기준고점(ref_high) 및 J1/J2/J3가 자동 갱신되었습니다.${updatedAt}`, "info", 5000);
      }
    } catch (err) {
      if (!auto) {
        showWatchlistFeedback(`가격 새로고침 실패: ${err.message}`, "error");
      }
    } finally {
      state.refreshingWatchlist = false;
      if (!auto) {
        els.refreshWatchlistBtn.disabled = false;
        els.refreshWatchlistBtn.textContent = "↻ 가격 새로고침";
      }
    }
  }

  async function clearLogs() {
    try {
      const res = await fetch("/api/logs", { method: "DELETE" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      renderLogs(data.logs);
      showNotice("실행 로그를 지웠습니다. (과거 매매 이력은 매매 달력에 안전하게 보존됩니다.)", "info");
    } catch (err) {
      showNotice(`로그 지우기 오류: ${err.message}`, "error");
    }
  }

  // ===== 이벤트 바인딩 =====
  els.tabControlBtn.addEventListener("click", () => switchTab("control"));
  els.tabCalendarBtn.addEventListener("click", () => switchTab("calendar"));
  if (els.tabDashboardBtn) els.tabDashboardBtn.addEventListener("click", () => switchTab("dashboard"));

  window.FzoneController = {
    refreshOverview: () => fetchOverview(),
    showNotice,
  };

  els.startBotBtn.addEventListener("click", startBot);
  if (els.bannerStartBotBtn) els.bannerStartBotBtn.addEventListener("click", startBot);
  els.stopBotBtn.addEventListener("click", stopBot);

  els.profileSwitchGroup.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-profile]");
    if (!btn) return;
    const targetProfile = btn.getAttribute("data-profile");
    const targetMode = btn.getAttribute("data-mode");
    if (!targetProfile || targetProfile === state.trading.profile) return;
    if (state.overview?.bot?.running) {
      showNotice("계좌 프로필을 변경하려면 먼저 [⏹ 봇 중지]를 눌러 실행 중인 봇을 중지해 주세요.", "warn", 6000);
      return;
    }
    if (targetMode === "real") {
      openRealModeModal();
    } else {
      const cap = Math.max(0, parseRealCapInput());
      applyTradingConfig({ profile: targetProfile, realMaxCap: cap, confirmedReal: false });
    }
  });

  els.saveRealCapBtn.addEventListener("click", () => {
    const cap = parseRealCapInput();
    if (cap < 0) {
      showNotice("실전 한도는 0(한도 제한 없음) 또는 0보다 큰 금액을 입력해 주세요.", "error");
      return;
    }
    applyTradingConfig({
      profile: state.trading.profile,
      realMaxCap: cap,
      confirmedReal: state.trading.mode === "real",
    });
  });

  if (els.saveMaxSlotsBtn) {
    els.saveMaxSlotsBtn.addEventListener("click", () => {
      const slots = parseMaxSlotsInput();
      if (slots < 1 || slots > 10) {
        showNotice("최대 매수 슬롯 수는 1~10 사이의 정수로 선택해 주세요.", "error");
        return;
      }
      const cap = Math.max(0, parseRealCapInput());
      applyTradingConfig({
        profile: state.trading.profile,
        realMaxCap: cap,
        maxSlots: slots,
        confirmedReal: state.trading.mode === "real",
      });
    });
  }

  if (els.nxtEnabledToggle) {
    els.nxtEnabledToggle.addEventListener("change", () => {
      const cap = Math.max(0, parseRealCapInput());
      applyTradingConfig({
        profile: state.trading.profile,
        realMaxCap: cap,
        nxtEnabled: Boolean(els.nxtEnabledToggle.checked),
        nxtPremarketRef: Boolean(els.nxtPremarketRefToggle?.checked),
        confirmedReal: state.trading.mode === "real",
      });
    });
  }

  if (els.nxtPremarketRefToggle) {
    els.nxtPremarketRefToggle.addEventListener("change", () => {
      const cap = Math.max(0, parseRealCapInput());
      applyTradingConfig({
        profile: state.trading.profile,
        realMaxCap: cap,
        nxtEnabled: Boolean(els.nxtEnabledToggle?.checked),
        nxtPremarketRef: Boolean(els.nxtPremarketRefToggle.checked),
        pyramidMode: Boolean(els.pyramidModeToggle?.checked),
        confirmedReal: state.trading.mode === "real",
      });
    });
  }

  if (els.pyramidModeToggle) {
    els.pyramidModeToggle.addEventListener("change", () => {
      const cap = Math.max(0, parseRealCapInput());
      applyTradingConfig({
        profile: state.trading.profile,
        realMaxCap: cap,
        nxtEnabled: Boolean(els.nxtEnabledToggle?.checked),
        nxtPremarketRef: Boolean(els.nxtPremarketRefToggle?.checked),
        pyramidMode: Boolean(els.pyramidModeToggle.checked),
        jzoneEnabled: els.jzoneEnabledToggle ? Boolean(els.jzoneEnabledToggle.checked) : true,
        nzoneEnabled: els.nzoneEnabledToggle ? Boolean(els.nzoneEnabledToggle.checked) : true,
        confirmedReal: state.trading.mode === "real",
      });
    });
  }

  if (els.jzoneEnabledToggle) {
    els.jzoneEnabledToggle.addEventListener("change", () => {
      const cap = Math.max(0, parseRealCapInput());
      applyTradingConfig({
        profile: state.trading.profile,
        realMaxCap: cap,
        nxtEnabled: Boolean(els.nxtEnabledToggle?.checked),
        nxtPremarketRef: Boolean(els.nxtPremarketRefToggle?.checked),
        pyramidMode: Boolean(els.pyramidModeToggle?.checked),
        jzoneEnabled: Boolean(els.jzoneEnabledToggle.checked),
        nzoneEnabled: els.nzoneEnabledToggle ? Boolean(els.nzoneEnabledToggle.checked) : true,
        confirmedReal: state.trading.mode === "real",
      });
    });
  }

  if (els.nzoneEnabledToggle) {
    els.nzoneEnabledToggle.addEventListener("change", () => {
      const cap = Math.max(0, parseRealCapInput());
      applyTradingConfig({
        profile: state.trading.profile,
        realMaxCap: cap,
        nxtEnabled: Boolean(els.nxtEnabledToggle?.checked),
        nxtPremarketRef: Boolean(els.nxtPremarketRefToggle?.checked),
        pyramidMode: Boolean(els.pyramidModeToggle?.checked),
        jzoneEnabled: els.jzoneEnabledToggle ? Boolean(els.jzoneEnabledToggle.checked) : true,
        nzoneEnabled: Boolean(els.nzoneEnabledToggle.checked),
        confirmedReal: state.trading.mode === "real",
      });
    });
  }

  els.realModeCheckInput.addEventListener("change", () => {
    els.realModeConfirmBtn.disabled = !els.realModeCheckInput.checked;
  });
  els.realModeCloseBtn.addEventListener("click", closeRealModeModal);
  els.realModeCancelBtn.addEventListener("click", closeRealModeModal);
  els.realModeModal.addEventListener("click", (e) => {
    if (e.target === els.realModeModal) closeRealModeModal();
  });
  els.realModeConfirmBtn.addEventListener("click", async () => {
    if (!els.realModeCheckInput.checked) return;
    const cap = Math.max(0, parseRealCapInput());
    closeRealModeModal();
    await applyTradingConfig({ profile: "실전계좌", realMaxCap: cap, confirmedReal: true });
  });

  if (els.openTelegramBtn) els.openTelegramBtn.addEventListener("click", openTelegramModal);
  if (els.tgCloseBtn) els.tgCloseBtn.addEventListener("click", closeTelegramModal);
  if (els.tgCancelBtn) els.tgCancelBtn.addEventListener("click", closeTelegramModal);
  if (els.telegramModal) {
    els.telegramModal.addEventListener("click", (e) => {
      if (e.target === els.telegramModal) closeTelegramModal();
    });
  }
  if (els.tgEnabledToggle) {
    els.tgEnabledToggle.addEventListener("change", () => {
      const on = Boolean(els.tgEnabledToggle.checked);
      els.tgEnabledTag.textContent = on ? "ON" : "OFF";
      els.tgEnabledTag.className = `mode-tag ${on ? "on" : "off"}`;
    });
  }
  if (els.telegramConfigForm) els.telegramConfigForm.addEventListener("submit", saveTelegramSettings);
  if (els.tgTestBtn) els.tgTestBtn.addEventListener("click", sendTelegramTest);

  els.testModeToggle.addEventListener("change", (e) => {
    const nextEnabled = Boolean(e.target.checked);
    if (!nextEnabled) {
      // 즉시 되돌린 뒤 확인 팝업 승인 시에만 OFF 전환
      e.target.checked = true;
      openConfirmModal({
        title: "실제 실전주문 모드 전환 확인",
        message: "연습 모드(TEST_MODE)를 해제하고 실제 실전주문 전송 모드로 전환하시겠습니까?",
        warning: `⚠️ 실제 실전계좌 자금으로 주문이 전송됩니다. (실전 1종목 한도: ${formatCapLabel(state.trading.real_max_per_stock_krw)} · --confirm 활성화)`,
        okText: "실제 실전주문으로 전환",
        danger: true,
        onConfirm: () => applyTestMode(false),
      });
    } else {
      applyTestMode(true);
    }
  });

  els.refreshAccountBtn.addEventListener("click", () => fetchAccount({ force: true }));
  els.refreshWatchlistBtn.addEventListener("click", () => refreshWatchlistPrices({ auto: false }));
  els.addWatchlistForm.addEventListener("submit", handleAddWatchlist);

  els.scannerConfigForm.addEventListener("submit", (e) => {
    e.preventDefault();
    saveScannerConfig({ silentNotice: false });
  });
  els.scanAutoEnabled.addEventListener("change", () => {
    saveScannerConfig({ silentNotice: false });
  });
  // ===== 설정 드로어 · 운영 상태 바 · 전략 규칙 팝오버 · 인라인 추가 바 · 하단 탭 =====
  els.openSettingsDrawerBtn?.addEventListener("click", openSettingsDrawer);
  els.closeSettingsDrawerBtn?.addEventListener("click", closeSettingsDrawer);
  els.settingsDrawerBackdrop?.addEventListener("click", (e) => {
    if (e.target === els.settingsDrawerBackdrop) closeSettingsDrawer();
  });

  els.headerUpdateBtn?.addEventListener("click", openUpdateModal);
  els.settingsApplyUpdateBtn?.addEventListener("click", () => {
    closeSettingsDrawer();
    openUpdateModal();
  });
  els.checkUpdateBtn?.addEventListener("click", () => checkForUpdates({ manual: true }));
  els.updateModalCloseBtn?.addEventListener("click", closeUpdateModal);
  els.updateModalCancelBtn?.addEventListener("click", closeUpdateModal);
  els.updateModal?.addEventListener("click", (e) => {
    if (e.target === els.updateModal) closeUpdateModal();
  });
  els.applyUpdateBtn?.addEventListener("click", applyAppUpdate);

  document.querySelectorAll("[data-open-settings]").forEach((btn) => {
    btn.addEventListener("click", openSettingsDrawer);
  });
  els.opsJzonePill?.addEventListener("click", () => {
    if (!els.jzoneEnabledToggle) return;
    els.jzoneEnabledToggle.checked = !els.jzoneEnabledToggle.checked;
    els.jzoneEnabledToggle.dispatchEvent(new Event("change"));
  });
  els.opsNzonePill?.addEventListener("click", () => {
    if (!els.nzoneEnabledToggle) return;
    els.nzoneEnabledToggle.checked = !els.nzoneEnabledToggle.checked;
    els.nzoneEnabledToggle.dispatchEvent(new Event("change"));
  });
  els.opsTelegramPill?.addEventListener("click", openTelegramModal);

  els.toggleRulesPopoverBtn?.addEventListener("click", (e) => {
    e.stopPropagation();
    const isHidden = els.rulesPopover?.classList.toggle("hidden");
    els.toggleRulesPopoverBtn.setAttribute("aria-expanded", isHidden ? "false" : "true");
  });
  els.closeRulesPopoverBtn?.addEventListener("click", () => {
    els.rulesPopover?.classList.add("hidden");
    els.toggleRulesPopoverBtn?.setAttribute("aria-expanded", "false");
  });
  document.addEventListener("click", (e) => {
    if (els.rulesPopover && !els.rulesPopover.classList.contains("hidden")) {
      if (!e.target.closest(".rules-popover-wrap")) {
        els.rulesPopover.classList.add("hidden");
        els.toggleRulesPopoverBtn?.setAttribute("aria-expanded", "false");
      }
    }
  });

  els.toggleAddStockBarBtn?.addEventListener("click", () => {
    const nowHidden = els.addWatchlistForm?.classList.toggle("hidden");
    els.toggleAddStockBarBtn.setAttribute("aria-expanded", nowHidden ? "false" : "true");
    if (!nowHidden) {
      els.addStockQuery?.focus();
    }
  });
  els.cancelAddStockBtn?.addEventListener("click", () => {
    els.addWatchlistForm?.classList.add("hidden");
    els.toggleAddStockBarBtn?.setAttribute("aria-expanded", "false");
  });

  els.bottomTabGroup?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-bottom-tab]");
    if (!btn) return;
    setLogVisibility(btn.getAttribute("data-bottom-tab") === "log");
  });

  els.runScanBtn.addEventListener("click", runScannerNow);
  els.addAllScannedBtn.addEventListener("click", () => addScannedStock({ autoFill: true }));
  els.toggleScannerBodyBtn.addEventListener("click", () => {
    state.scannerCollapsed = !state.scannerCollapsed;
    els.scannerBody.classList.toggle("hidden", state.scannerCollapsed);
    els.scannerCard?.classList.toggle("is-open", !state.scannerCollapsed);
    const lbl = state.scannerCollapsed ? "설정 펼치기 ▾" : "설정 접기 ▴";
    els.toggleScannerBodyBtn.textContent = lbl;
    const nToggle = document.getElementById("toggleNzoneScannerBodyBtn");
    if (nToggle) nToggle.textContent = lbl;
  });
  els.scannerResultsBody.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-scan-add-code]");
    if (!btn) return;
    const code = btn.getAttribute("data-scan-add-code");
    if (!code) return;
    btn.disabled = true;
    btn.textContent = "추가 중...";
    addScannedStock({ code }).finally(() => {
      btn.disabled = false;
    });
  });

  els.watchlistTableBody.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-delete-code]");
    if (!btn) return;
    const code = btn.getAttribute("data-delete-code");
    const name = btn.getAttribute("data-delete-name");
    const qty = Number(btn.getAttribute("data-delete-qty")) || 0;
    const holdWarning =
      qty > 0
        ? `⚠️ 현재 ${fmtNum(qty)}주 보유 중인 종목입니다!\n삭제하면 자동 익절·손절·20선 감시가 즉시 중단됩니다.`
        : "";
    openConfirmModal({
      title: "관심 종목 삭제",
      message: `'${name}(${code})' 종목을 관심목록(fzone_watchlist.json)과 상태 파일에서 삭제하시겠습니까?`,
      warning: holdWarning,
      okText: "삭제",
      danger: true,
      onConfirm: () => deleteWatchlistStock(code),
    });
  });

  els.refreshLogBtn.addEventListener("click", () => fetchLogs({ force: true }));
  els.hideLogBtn.addEventListener("click", () => setLogVisibility(false));
  els.toggleLogBtn.addEventListener("click", () => setLogVisibility(!state.logVisible));

  els.pnlModeGroup.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-pnl-mode]");
    if (!btn) return;
    const mode = btn.getAttribute("data-pnl-mode");
    if (!mode || mode === state.pnlMode) return;
    state.pnlMode = mode;
    els.pnlModeGroup.querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
    if (state.pnlData) renderDailyPnl(state.pnlData);
  });

  els.pnlRangeGroup.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-pnl-range]");
    if (!btn) return;
    const range = btn.getAttribute("data-pnl-range");
    if (!range || range === state.pnlRange) return;
    state.pnlRange = range;
    els.pnlRangeGroup.querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
    fetchDailyPnl({ force: false });
  });

  els.refreshPnlBtn.addEventListener("click", () => fetchDailyPnl({ force: true }));

  els.clearLogBtn.addEventListener("click", () => {
    openConfirmModal({
      title: "실행 로그 지우기",
      message: "fzone_log.txt의 내용을 모두 비우시겠습니까?\n(체결 이력은 fzone_history.json에 보존되므로 매매 달력은 유지됩니다.)",
      okText: "로그 지우기",
      danger: true,
      onConfirm: clearLogs,
    });
  });

  // 달력 이동 & 상세 팝업
  els.calPrevBtn.addEventListener("click", () => {
    state.calMonth -= 1;
    if (state.calMonth < 1) {
      state.calMonth = 12;
      state.calYear -= 1;
    }
    fetchCalendar({ force: false });
  });

  els.calNextBtn.addEventListener("click", () => {
    state.calMonth += 1;
    if (state.calMonth > 12) {
      state.calMonth = 1;
      state.calYear += 1;
    }
    fetchCalendar({ force: false });
  });

  els.calTodayBtn.addEventListener("click", () => {
    const d = new Date();
    state.calYear = d.getFullYear();
    state.calMonth = d.getMonth() + 1;
    fetchCalendar({ force: false });
  });

  els.calRefreshBtn.addEventListener("click", () => fetchCalendar({ force: true }));

  els.calendarGrid.addEventListener("click", (e) => {
    const cell = e.target.closest("[data-cal-date]");
    if (!cell) return;
    openDayDetailModal(cell.getAttribute("data-cal-date"));
  });

  // 모달 닫기
  els.confirmCloseBtn.addEventListener("click", closeConfirmModal);
  els.confirmCancelBtn.addEventListener("click", closeConfirmModal);
  els.confirmModal.addEventListener("click", (e) => {
    if (e.target === els.confirmModal) closeConfirmModal();
  });
  els.confirmOkBtn.addEventListener("click", async () => {
    const fn = state.confirmAction;
    closeConfirmModal();
    if (typeof fn === "function") await fn();
  });

  els.dayDetailCloseBtn.addEventListener("click", closeDayDetailModal);
  els.dayDetailFooterCloseBtn.addEventListener("click", closeDayDetailModal);
  els.dayDetailModal.addEventListener("click", (e) => {
    if (e.target === els.dayDetailModal) closeDayDetailModal();
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (!els.confirmModal.classList.contains("hidden")) closeConfirmModal();
      else if (!els.dayDetailModal.classList.contains("hidden")) closeDayDetailModal();
      else if (els.realModeModal && !els.realModeModal.classList.contains("hidden")) closeRealModeModal();
      else if (els.telegramModal && !els.telegramModal.classList.contains("hidden")) closeTelegramModal();
      else if (els.updateModal && !els.updateModal.classList.contains("hidden")) closeUpdateModal();
      else if (els.settingsDrawerBackdrop && !els.settingsDrawerBackdrop.classList.contains("hidden")) closeSettingsDrawer();
      else if (els.rulesPopover && !els.rulesPopover.classList.contains("hidden")) {
        els.rulesPopover.classList.add("hidden");
        els.toggleRulesPopoverBtn?.setAttribute("aria-expanded", "false");
      }
    }
  });

  // ===== 초기화 및 폴링 =====
  fetchOverview();
  fetchAccount({ force: false });
  fetchDailyPnl({ force: false });
  fetchScannerConfig({ syncInputs: true });
  fetchTelegramConfig({ syncInputs: true });
  connectRealtimeSSE();
  setTimeout(() => {
    checkForUpdates({ manual: false });
  }, 1500);
  setTimeout(() => {
    if (state.activeTab === "control" && !document.hidden && !state.realtime?.connected) {
      refreshWatchlistPrices({ auto: true });
    }
  }, 1500);

  setInterval(() => {
    if (state.activeTab === "control") {
      fetchOverview();
      if (state.logVisible) {
        fetchLogs();
      }
    }
  }, OVERVIEW_POLL_MS);

  setInterval(() => {
    if (state.activeTab === "control" && !document.hidden) {
      fetchAccount({ force: false });
    }
  }, ACCOUNT_POLL_MS);

  setInterval(() => {
    if (state.activeTab === "control" && !document.hidden && !state.realtime?.connected) {
      refreshWatchlistPrices({ auto: true });
    }
  }, WATCHLIST_AUTO_REFRESH_MS);

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && state.activeTab === "control") {
      fetchOverview();
      if (!state.realtime?.connected) {
        refreshWatchlistPrices({ auto: true });
      }
    }
  });
})();
