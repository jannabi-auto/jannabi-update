(() => {
  const state = {
    wlZone: "J",      // "J" | "N"
    scannerZone: "J", // "J" | "N"
    nScanner: null,
    nScanning: false,
    nScannerCollapsed: true,
    lastOverview: null,
  };

  const els = {
    wlZoneTabGroup: document.getElementById("wlZoneTabGroup"),
    wlTabJCount: document.getElementById("wlTabJCount"),
    wlTabNCount: document.getElementById("wlTabNCount"),
    jzoneWatchlistWrap: document.getElementById("jzoneWatchlistWrap"),
    nzoneWatchlistWrap: document.getElementById("nzoneWatchlistWrap"),
    nzoneWatchlistTableBody: document.getElementById("nzoneWatchlistTableBody"),
    addStockBtn: document.getElementById("addStockBtn"),
    watchlistFeedback: document.getElementById("watchlistFeedback"),

    scannerZoneTabGroup: document.getElementById("scannerZoneTabGroup"),
    jzoneScannerHeaderActions: document.getElementById("jzoneScannerHeaderActions"),
    nzoneScannerHeaderActions: document.getElementById("nzoneScannerHeaderActions"),
    jzoneScannerPane: document.getElementById("jzoneScannerPane"),
    nzoneScannerPane: document.getElementById("nzoneScannerPane"),
    scannerBody: document.getElementById("scannerBody"),
    scannerSlotPill: document.getElementById("scannerSlotPill"),
    scannerMeta: document.getElementById("scannerMeta"),
    nzoneLastScanTime: document.getElementById("nzoneLastScanTime"),

    nScanAutoEnabled: document.getElementById("nScanAutoEnabled"),
    nScanAutoTimeLabel: document.getElementById("nScanAutoTimeLabel"),
    nScanAutoTag: document.getElementById("nScanAutoTag"),
    runNzoneScanBtn: document.getElementById("runNzoneScanBtn"),
    toggleNzoneScannerBodyBtn: document.getElementById("toggleNzoneScannerBodyBtn"),
    nzoneScannerConfigForm: document.getElementById("nzoneScannerConfigForm"),
    nScanMinCapEok: document.getElementById("nScanMinCapEok"),
    nScanMinChange: document.getElementById("nScanMinChange"),
    nScanMinAmount: document.getElementById("nScanMinAmount"),
    nScanMaxStocks: document.getElementById("nScanMaxStocks"),
    nScanAutoTime: document.getElementById("nScanAutoTime"),
    nScanRequireAboveMa20: document.getElementById("nScanRequireAboveMa20"),
    saveNzoneScannerConfigBtn: document.getElementById("saveNzoneScannerConfigBtn"),
    nzoneScannerFeedback: document.getElementById("nzoneScannerFeedback"),
    nzoneScannerSummaryText: document.getElementById("nzoneScannerSummaryText"),
    addAllNzoneScannedBtn: document.getElementById("addAllNzoneScannedBtn"),
    nzoneScannerResultsWrap: document.getElementById("nzoneScannerResultsWrap"),
    nzoneScannerResultsBody: document.getElementById("nzoneScannerResultsBody"),
  };

  if (!els.wlZoneTabGroup) return;

  function escapeHtml(text) {
    return String(text ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtNum(val) {
    const n = Number(val);
    if (Number.isNaN(n)) return "-";
    return Math.round(n).toLocaleString("ko-KR");
  }

  function fmtWon(val, { signed = false } = {}) {
    const n = Math.round(Number(val) || 0);
    const prefix = signed && n > 0 ? "+" : "";
    return `${prefix}${n.toLocaleString("ko-KR")}원`;
  }

  function fmtRate(val) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "-";
    const n = Number(val);
    return `${n > 0 ? "+" : ""}${n.toFixed(2)}%`;
  }

  function plClass(val) {
    const n = Number(val) || 0;
    if (n > 0) return "val-up";
    if (n < 0) return "val-down";
    return "val-flat";
  }

  function renderPriceCellHtml(currentPrice, changeRate, exchange) {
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

  function showNzoneScannerFeedback(msg, type = "success") {
    if (!els.nzoneScannerFeedback) return;
    els.nzoneScannerFeedback.textContent = msg;
    els.nzoneScannerFeedback.className = `inline-feedback ${type}`;
  }

  // ===== 관심종목 J존 / N존 탭 전환 =====
  function switchWatchlistZone(zone) {
    state.wlZone = zone === "N" ? "N" : "J";
    els.wlZoneTabGroup.querySelectorAll("[data-wl-zone]").forEach((btn) => {
      const on = btn.getAttribute("data-wl-zone") === state.wlZone;
      btn.classList.toggle("active", on);
      btn.setAttribute("aria-selected", on ? "true" : "false");
    });
    els.jzoneWatchlistWrap?.classList.toggle("hidden", state.wlZone !== "J");
    els.nzoneWatchlistWrap?.classList.toggle("hidden", state.wlZone !== "N");
    if (els.addStockBtn) {
      els.addStockBtn.textContent = state.wlZone === "N" ? "+ N존 추가" : "+ J존 추가";
    }
  }

  // ===== N존 관심종목 테이블 렌더링 =====
  function renderNzoneWatchlist(rows) {
    const list = Array.isArray(rows) ? rows : [];
    if (els.wlTabNCount) els.wlTabNCount.textContent = String(list.length);
    if (!els.nzoneWatchlistTableBody) return;

    if (!list.length) {
      els.nzoneWatchlistTableBody.innerHTML =
        '<tr><td colspan="11" class="empty-cell">등록된 N존 관심 종목이 없습니다. 위 입력창이나 하단 N존 스캐너에서 추가해 주세요.</td></tr>';
      return;
    }

    els.nzoneWatchlistTableBody.innerHTML = list
      .map((item) => {
        const refTxt = item.ref_high > 0
          ? `${item.ref_high_locked ? '<span class="nzone-lock-tag" title="포착일 고가 확정 고정">🔒 </span>' : ""}${fmtWon(item.ref_high)}`
          : "-";
        const n1Txt = item.n1_price > 0 ? fmtWon(item.n1_price) : "-";
        const n2Txt = item.n2_price > 0 ? fmtWon(item.n2_price) : "-";
        const n3Txt = item.n3_price > 0 ? fmtWon(item.n3_price) : "-";
        const n4Txt = item.n4_price > 0
          ? `<span class="sl-lock" title="포착일 고가 대비 -12% 고정 손절선">🔒 ${fmtWon(item.n4_price)}</span>`
          : "-";

        let holdTxt = "";
        if (!item.active) {
          const rpnl = Number(item.realized_pnl) || 0;
          const rpct = Number(item.realized_pnl_pct) || 0;
          const rCls = plClass(rpnl);
          const closeLabel = item.close_reason ? `종료 (${escapeHtml(item.close_reason)})` : "종료 (매매완료)";
          holdTxt = `<span class="val-flat">${closeLabel}</span><span class="sub-line tabular ${rCls}" data-field="realized_pnl"><strong>실현 ${fmtWon(rpnl, { signed: true })} (${fmtRate(rpct)})</strong></span>`;
        } else if (item.holding_qty > 0) {
          const pl =
            typeof item.eval_pl === "number"
              ? item.eval_pl
              : (item.avg_price > 0 && item.last_price > 0 ? Math.round((item.last_price - item.avg_price) * item.holding_qty) : null);
          const retHtml =
            pl !== null && typeof item.eval_return_pct === "number"
              ? `<span class="sub-line tabular ${plClass(pl)}" data-field="eval_return"><strong>${fmtWon(pl, { signed: true })} (${fmtRate(item.eval_return_pct)})</strong></span>`
              : `<span class="sub-line tabular" data-field="eval_return"></span>`;
          holdTxt = `<strong>${fmtNum(item.holding_qty)}주</strong> / 평단 ${fmtWon(item.avg_price)}${retHtml}`;
        } else {
          holdTxt = '<span class="val-flat">미보유</span>';
        }

        const priceHtml = renderPriceCellHtml(
          item.last_price,
          typeof item.change_rate === "number" ? item.change_rate : null,
          item.exchange || "KRX"
        );

        return `
          <tr
            class="${item.active ? "" : "row-inactive"}"
            data-nwl-code="${escapeHtml(item.code)}"
            data-nwl-active="${item.active ? "1" : "0"}"
            data-nwl-qty="${Number(item.holding_qty) || 0}"
            data-nwl-avg="${Number(item.avg_price) || 0}"
          >
            <td class="align-left">
              <button
                type="button"
                class="stock-chart-trigger stock-title"
                data-chart-code="${escapeHtml(item.code)}"
                data-chart-name="${escapeHtml(item.name)}"
                data-chart-zone="N"
                title="클릭하여 인터랙티브 차트 및 N1~N4 타점선 보기"
              >${escapeHtml(item.name)}</button>
              <span class="stock-code">${escapeHtml(item.code)}</span>
            </td>
            <td class="align-left">
              <strong>${escapeHtml(item.watch_status)}</strong>
              <span class="sub-line">시작 ${escapeHtml(item.watch_start)} / 삭제 ${escapeHtml(item.expire_date)}</span>
            </td>
            <td class="wl-price-cell tabular" data-field="last_price">${priceHtml}</td>
            <td>${refTxt}</td>
            <td>${n1Txt}</td>
            <td>${n2Txt}</td>
            <td>${n3Txt}</td>
            <td>${n4Txt}</td>
            <td>${holdTxt}</td>
            <td class="align-center">
              <span class="badge badge-${escapeHtml(item.stage_type)}">${escapeHtml(item.stage_badge)}</span>
            </td>
            <td class="align-center">
              <button
                type="button"
                class="btn btn-danger-outline btn-sm"
                data-nzone-delete-code="${escapeHtml(item.code)}"
                data-nzone-delete-name="${escapeHtml(item.name)}"
                data-nzone-delete-qty="${Number(item.holding_qty) || 0}"
              >삭제</button>
            </td>
          </tr>
        `;
      })
      .join("");
  }

  function applyTickToNzoneDom(tick) {
    if (!tick || !tick.code || !els.nzoneWatchlistTableBody) return;
    const row = els.nzoneWatchlistTableBody.querySelector(`tr[data-nwl-code="${tick.code}"]`);
    if (!row) return;
    if (tick.current_price > 0) {
      const pxEl = row.querySelector('[data-field="last_price"]');
      if (pxEl) {
        pxEl.innerHTML = renderPriceCellHtml(
          tick.current_price,
          typeof tick.change_rate === "number" ? tick.change_rate : null,
          tick.exchange || "KRX"
        );
      }
      const isRowActive = row.getAttribute("data-nwl-active") !== "0";
      const holdRetEl = row.querySelector('[data-field="eval_return"]');
      const qty = Number(row.getAttribute("data-nwl-qty")) || 0;
      const avg = Number(row.getAttribute("data-nwl-avg")) || 0;
      if (isRowActive && holdRetEl && qty > 0 && avg > 0) {
        const pl = Math.round((tick.current_price - avg) * qty);
        const ret = ((tick.current_price - avg) / avg) * 100;
        holdRetEl.className = `sub-line tabular ${plClass(pl)}`;
        holdRetEl.innerHTML = `<strong>${fmtWon(pl, { signed: true })} (${fmtRate(ret)})</strong>`;
      }
    }
  }

  // ===== 스캐너 J존 / N존 탭 전환 =====
  function switchScannerZone(zone) {
    state.scannerZone = zone === "N" ? "N" : "J";
    els.scannerZoneTabGroup?.querySelectorAll("[data-scanner-zone]").forEach((btn) => {
      const on = btn.getAttribute("data-scanner-zone") === state.scannerZone;
      btn.classList.toggle("active", on);
      btn.setAttribute("aria-selected", on ? "true" : "false");
    });
    els.jzoneScannerPane?.classList.toggle("hidden", state.scannerZone !== "J");
    els.nzoneScannerPane?.classList.toggle("hidden", state.scannerZone !== "N");
    els.jzoneScannerHeaderActions?.classList.toggle("hidden", state.scannerZone !== "J");
    els.nzoneScannerHeaderActions?.classList.toggle("hidden", state.scannerZone !== "N");

    if (state.scannerZone === "N") {
      fetchNzoneScannerConfig({ syncInputs: true });
    }
  }

  function renderNzoneScanner(data, { syncInputs = false } = {}) {
    if (!data) return;
    state.nScanner = data;
    const cfg = data.config || {};

    if (els.nzoneLastScanTime) {
      els.nzoneLastScanTime.textContent = data.last_scan_at || "아직 실행 전";
    }
    if (state.scannerZone === "N") {
      if (els.scannerSlotPill) {
        els.scannerSlotPill.textContent = `N존 슬롯 ${data.used_slots || 0} / ${cfg.max_stocks || 5}`;
      }
    }

    if (els.nScanAutoEnabled) {
      els.nScanAutoEnabled.checked = Boolean(cfg.auto_scan_enabled);
      els.nScanAutoTimeLabel.textContent = cfg.auto_scan_time || "15:35";
      els.nScanAutoTag.textContent = cfg.auto_scan_enabled ? "ON" : "OFF";
      els.nScanAutoTag.className = `mode-tag ${cfg.auto_scan_enabled ? "on" : "off"}`;
    }

    if (syncInputs) {
      if (els.nScanMinCapEok) els.nScanMinCapEok.value = String(cfg.min_market_cap_eok ?? 1500);
      if (els.nScanMinChange) els.nScanMinChange.value = String(cfg.min_change_rate ?? 15.0);
      if (els.nScanMinAmount) els.nScanMinAmount.value = String(cfg.min_trading_value_eok ?? 1000);
      if (els.nScanMaxStocks) els.nScanMaxStocks.value = String(cfg.max_stocks ?? 5);
      if (els.nScanAutoTime) els.nScanAutoTime.value = cfg.auto_scan_time || "15:35";
      if (els.nScanRequireAboveMa20) els.nScanRequireAboveMa20.checked = cfg.require_above_ma20 !== false;
    }

    const rows = Array.isArray(data.results) ? data.results : [];
    const canAddCnt = rows.filter((r) => r.add_status === "can_add").length;
    if (els.nzoneScannerSummaryText) {
      const liveHint = data.live_threshold?.label ? ` · 현재 적용 기준: ${data.live_threshold.label}` : "";
      els.nzoneScannerSummaryText.textContent = data.last_scan_summary
        ? `${data.last_scan_summary}${liveHint}`
        : `N존 조건: 시총 ${fmtNum(cfg.min_market_cap_eok || 1500)}억↑ · 등락률 +${cfg.min_change_rate || 15}%↑ · 거래대금 ${fmtNum(cfg.min_trading_value_eok || 1000)}억↑${liveHint}`;
    }
    if (els.addAllNzoneScannedBtn) {
      els.addAllNzoneScannedBtn.classList.toggle("hidden", canAddCnt === 0);
      els.addAllNzoneScannedBtn.textContent = `+ N존 일괄 추가 (${canAddCnt})`;
    }

    if (!rows.length) {
      els.nzoneScannerResultsWrap?.classList.add("hidden");
      return;
    }
    els.nzoneScannerResultsWrap?.classList.remove("hidden");
    els.nzoneScannerResultsBody.innerHTML = rows
      .map((item) => {
        const capTxt =
          Number(item.market_cap_eok) >= 10000
            ? `${(Number(item.market_cap_eok) / 10000).toFixed(2)}조`
            : `${fmtNum(item.market_cap_eok)}억`;
        const bullBadge = item.is_bullish
          ? '<span class="badge badge-up">양봉</span>'
          : '<span class="badge badge-muted">음봉</span>';
        const ma20Px = Number(item.ma20_price) || 0;
        const ma20Badge = item.ma20_valid
          ? (item.is_above_ma20 ? '<span class="badge badge-info">20선 위</span>' : '<span class="badge badge-muted">20선 아래</span>')
          : '<span class="badge badge-warn">20선 부족</span>';
        const ma20Sub = ma20Px > 0 ? `<span class="scanner-ma20-sub tabular">20선 ${fmtWon(ma20Px)}</span>` : "";

        let actionHtml = "";
        if (item.add_status === "can_add") {
          actionHtml = `<button type="button" class="btn btn-nzone btn-sm" data-nscan-add-code="${escapeHtml(item.code)}">+ N존 추가</button>`;
        } else if (item.add_status === "already_added") {
          actionHtml = '<span class="badge badge-info">N존 등록됨</span>';
        } else if (item.add_status === "blocked_completed_today") {
          actionHtml = '<span class="badge badge-warn">당일 청산 차단</span>';
        } else if (item.add_status === "limit_reached") {
          actionHtml = '<span class="badge badge-warn">최대 종목 도달</span>';
        } else {
          actionHtml = `<span class="badge badge-muted">${escapeHtml(item.filter_reason || "조건 미달")}</span>`;
        }

        return `
          <tr class="${item.passed_all ? "" : "row-inactive"}">
            <td class="align-left">
              <button type="button" class="stock-chart-trigger stock-title" data-chart-code="${escapeHtml(item.code)}" data-chart-name="${escapeHtml(item.name)}" data-chart-zone="N">${escapeHtml(item.name)}</button>
              <span class="stock-code">${escapeHtml(item.code)}</span>
              <span class="sub-line">${escapeHtml(item.market_name || "")}</span>
            </td>
            <td><strong>${capTxt}</strong></td>
            <td>
              <strong>${fmtWon(item.current_price)}</strong>
              <span class="sub-line ${plClass(item.change_rate)}"><strong>${fmtRate(item.change_rate)}</strong></span>
            </td>
            <td><strong>${fmtNum(item.trading_value_eok)}억</strong></td>
            <td class="align-center"><div>${bullBadge} ${ma20Badge}</div>${ma20Sub}</td>
            <td>
              <strong>${fmtWon(item.ref_high)}</strong>
              <span class="scanner-jzone-sub">N1 ${fmtNum(item.n1_price)} · N2 ${fmtNum(item.n2_price)} · N3 ${fmtNum(item.n3_price)} · N4 ${fmtNum(item.n4_price)}</span>
            </td>
            <td class="align-center">${actionHtml}</td>
          </tr>
        `;
      })
      .join("");
  }

  function buildNzoneScannerPayload() {
    return {
      min_market_cap_eok: Number(els.nScanMinCapEok?.value) || 0,
      min_change_rate: Number(els.nScanMinChange?.value) || 0,
      min_trading_value_eok: Number(els.nScanMinAmount?.value) || 0,
      require_above_ma20: els.nScanRequireAboveMa20 ? Boolean(els.nScanRequireAboveMa20.checked) : true,
      max_stocks: parseInt(els.nScanMaxStocks?.value, 10) || 5,
      auto_scan_enabled: Boolean(els.nScanAutoEnabled?.checked),
      auto_scan_time: String(els.nScanAutoTime?.value || "15:35"),
    };
  }

  async function fetchNzoneScannerConfig({ syncInputs = true } = {}) {
    try {
      const res = await fetch("/api/nzone/scanner/config", { cache: "no-store" });
      if (!res.ok) return;
      renderNzoneScanner(await res.json(), { syncInputs });
    } catch (_) {}
  }

  async function saveNzoneScannerConfig({ silentNotice = false } = {}) {
    if (els.saveNzoneScannerConfigBtn) els.saveNzoneScannerConfigBtn.disabled = true;
    try {
      const res = await fetch("/api/nzone/scanner/config", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(buildNzoneScannerPayload()),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      renderNzoneScanner(data.scanner, { syncInputs: true });
      if (!silentNotice) {
        showNzoneScannerFeedback("N존 스캐너 설정을 nzone_scanner_config.json에 영구 저장했습니다.", "success");
      }
    } catch (err) {
      showNzoneScannerFeedback(`N존 스캐너 설정 저장 실패: ${err.message}`, "error");
    } finally {
      if (els.saveNzoneScannerConfigBtn) els.saveNzoneScannerConfigBtn.disabled = false;
    }
  }

  async function runNzoneScanNow() {
    if (state.nScanning) return;
    // 접혀 있으면 스캔 결과 확인을 위해 자동 펼침
    if (els.scannerBody?.classList.contains("hidden")) {
      state.nScannerCollapsed = false;
      els.scannerBody.classList.remove("hidden");
      document.getElementById("scannerCard")?.classList.add("is-open");
      if (els.toggleNzoneScannerBodyBtn) els.toggleNzoneScannerBodyBtn.textContent = "설정 접기 ▴";
      const jToggle = document.getElementById("toggleScannerBodyBtn");
      if (jToggle) jToggle.textContent = "설정 접기 ▴";
    }
    state.nScanning = true;
    if (els.runNzoneScanBtn) {
      els.runNzoneScanBtn.disabled = true;
      els.runNzoneScanBtn.textContent = "N존 스캔 중...";
    }
    els.nzoneScannerFeedback?.classList.add("hidden");
    try {
      await fetch("/api/nzone/scanner/config", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(buildNzoneScannerPayload()),
      });
      const res = await fetch("/api/nzone/scanner/scan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ auto_add: false }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      renderNzoneScanner(data.scanner, { syncInputs: false });
      window.FzoneController?.refreshOverview?.();
      showNzoneScannerFeedback(data.result?.summary || "N존 스캔 완료", "success");
    } catch (err) {
      showNzoneScannerFeedback(`N존 스캔 오류: ${err.message}`, "error");
    } finally {
      state.nScanning = false;
      if (els.runNzoneScanBtn) {
        els.runNzoneScanBtn.disabled = false;
        els.runNzoneScanBtn.textContent = "🔍 N존 지금 스캔";
      }
    }
  }

  async function addNzoneScannedStock({ code = null, autoFill = false } = {}) {
    try {
      const res = await fetch("/api/nzone/scanner/add", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code, auto_fill: autoFill }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      renderNzoneScanner(data.scanner, { syncInputs: false });
      window.FzoneController?.refreshOverview?.();
      const added = data.result?.added || [];
      showNzoneScannerFeedback(
        `N존 관심종목 추가 완료 (${added.length}종목): ${added.map((a) => `${a.name}(${a.code})`).join(", ")}`,
        "success"
      );
    } catch (err) {
      showNzoneScannerFeedback(`N존 종목 추가 실패: ${err.message}`, "error");
    }
  }

  async function deleteNzoneWatchlistStock(code, name) {
    try {
      const res = await fetch(`/api/watchlist/${encodeURIComponent(code)}?zone=N`, { method: "DELETE" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      window.FzoneController?.refreshOverview?.();
      fetchNzoneScannerConfig({ syncInputs: false });
      window.FzoneController?.showNotice?.(`'${name}(${code})' 종목을 N존 관심목록에서 삭제했습니다.`, "info", 4000);
    } catch (err) {
      window.FzoneController?.showNotice?.(`N존 삭제 오류: ${err.message}`, "error", 5000);
    }
  }

  // ===== 이벤트 바인딩 =====
  els.wlZoneTabGroup.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-wl-zone]");
    if (!btn) return;
    switchWatchlistZone(btn.getAttribute("data-wl-zone"));
  });

  els.scannerZoneTabGroup?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-scanner-zone]");
    if (!btn) return;
    switchScannerZone(btn.getAttribute("data-scanner-zone"));
  });

  els.nzoneScannerConfigForm?.addEventListener("submit", (e) => {
    e.preventDefault();
    saveNzoneScannerConfig({ silentNotice: false });
  });
  els.nScanAutoEnabled?.addEventListener("change", () => saveNzoneScannerConfig({ silentNotice: false }));
  els.runNzoneScanBtn?.addEventListener("click", runNzoneScanNow);
  els.addAllNzoneScannedBtn?.addEventListener("click", () => addNzoneScannedStock({ autoFill: true }));
  els.toggleNzoneScannerBodyBtn?.addEventListener("click", () => {
    const willCollapse = !els.scannerBody?.classList.contains("hidden");
    state.nScannerCollapsed = willCollapse;
    els.scannerBody?.classList.toggle("hidden", willCollapse);
    document.getElementById("scannerCard")?.classList.toggle("is-open", !willCollapse);
    const lbl = willCollapse ? "설정 펼치기 ▾" : "설정 접기 ▴";
    els.toggleNzoneScannerBodyBtn.textContent = lbl;
    const jToggle = document.getElementById("toggleScannerBodyBtn");
    if (jToggle) jToggle.textContent = lbl;
  });
  els.nzoneScannerResultsBody?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-nscan-add-code]");
    if (!btn) return;
    const code = btn.getAttribute("data-nscan-add-code");
    if (!code) return;
    btn.disabled = true;
    btn.textContent = "추가중...";
    addNzoneScannedStock({ code }).finally(() => {
      btn.disabled = false;
    });
  });

  els.nzoneWatchlistTableBody?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-nzone-delete-code]");
    if (!btn) return;
    const code = btn.getAttribute("data-nzone-delete-code");
    const name = btn.getAttribute("data-nzone-delete-name") || code;
    const qty = Number(btn.getAttribute("data-nzone-delete-qty")) || 0;
    const msg =
      qty > 0
        ? `⚠️ 현재 N존에서 ${fmtNum(qty)}주 보유 중인 종목입니다!\n'${name}(${code})' 종목을 삭제하면 자동 익절·손절 감시가 중단됩니다. 삭제하시겠습니까?`
        : `'${name}(${code})' 종목을 N존 관심목록(nzone_watchlist.json)에서 삭제하시겠습니까?`;
    if (window.confirm(msg)) {
      deleteNzoneWatchlistStock(code, name);
    }
  });

  fetchNzoneScannerConfig({ syncInputs: true });

  window.FzoneNzoneUI = {
    getActiveWatchlistZone: () => state.wlZone,
    onOverview(data) {
      state.lastOverview = data;
      const jRows = Array.isArray(data?.watchlist) ? data.watchlist : [];
      const nRows = Array.isArray(data?.nzone_watchlist) ? data.nzone_watchlist : [];
      if (els.wlTabJCount) els.wlTabJCount.textContent = String(jRows.length);
      renderNzoneWatchlist(nRows);
    },
    onRealtimeTick(tick) {
      applyTickToNzoneDom(tick);
    },
    refreshNzoneScanner() {
      fetchNzoneScannerConfig({ syncInputs: false });
    },
  };
})();
