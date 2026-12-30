(() => {
  const BACKUP_POLL_MS = 20000;
  const INITIAL_POLL_MS = 2500;
  const RENDER_THROTTLE_MS = 320;
  const TOP_STOCKS_PER_CARD = 4;

  const state = {
    active: false,
    sort: "change",
    displayLimit: 0,
    minTradingValueEok: 0,
    lockSectors: true,
    sectors: [],
    hiddenThemes: [],
    stockMemos: {},
    jzoneCodes: new Set(),
    nzoneCodes: new Set(),
    openSectorCode: null,
    editingSectorCode: null,
    hiddenModalOpen: false,
    createModalOpen: false,
    kiwoomPickerOpen: false,
    memoModalStock: null,
    isFetching: false,
    initialWarmupDone: false,
    realtime: null,
    tickDirty: false,
    renderTimer: null,
    backupTimer: null,
    warmupTimer: null,
    noticeTimer: null,
    searchQuery: "",
    searchResults: [],
    searchActiveIdx: -1,
    searchTimer: null,
    searchReqSeq: 0,
  };

  const els = {
    liveDot: document.getElementById("mdLiveDot"),
    wsBadge: document.getElementById("mdWsBadge"),
    updatedTime: document.getElementById("mdUpdatedTime"),
    sortChangeBtn: document.getElementById("mdSortChangeBtn"),
    sortAmountBtn: document.getElementById("mdSortAmountBtn"),
    minAmountWrap: document.getElementById("mdMinAmountWrap"),
    minAmountSelect: document.getElementById("mdMinAmountSelect"),
    limitGroup: document.getElementById("mdLimitGroup"),
    lockSectorsBtn: document.getElementById("mdLockSectorsBtn"),
    lockSectorsText: document.getElementById("mdLockSectorsText"),
    openKiwoomPickerBtn: document.getElementById("mdOpenKiwoomPickerBtn"),
    openCreateSectorBtn: document.getElementById("mdOpenCreateSectorBtn"),
    hiddenSectorsBtn: document.getElementById("mdHiddenSectorsBtn"),
    hiddenCountBadge: document.getElementById("mdHiddenCountBadge"),
    manageMenuBtn: document.getElementById("mdManageMenuBtn"),
    manageMenuPopover: document.getElementById("mdManageMenuPopover"),
    menuIpoCheckBtn: document.getElementById("mdMenuIpoCheckBtn"),
    globalSearchWrap: document.getElementById("mdGlobalSearchWrap"),
    globalSearchInput: document.getElementById("mdGlobalSearchInput"),
    globalSearchClearBtn: document.getElementById("mdGlobalSearchClearBtn"),
    searchDropdown: document.getElementById("mdSearchDropdown"),
    refreshBtn: document.getElementById("mdRefreshBtn"),
    notice: document.getElementById("mdNotice"),
    grid: document.getElementById("mdCardGrid"),

    // 전체 종목 모달
    modal: document.getElementById("mdSectorModal"),
    modalTitle: document.getElementById("mdModalTitle"),
    modalCount: document.getElementById("mdModalCount"),
    modalCustomPill: document.getElementById("mdModalCustomPill"),
    modalOrigWrap: document.getElementById("mdModalOrigWrap"),
    modalOrigName: document.getElementById("mdModalOrigName"),
    modalResetNameBtn: document.getElementById("mdModalResetNameBtn"),
    modalSummary: document.getElementById("mdModalSummary"),
    deleteCustomSectorBtn: document.getElementById("mdDeleteCustomSectorBtn"),
    modalCloseBtn: document.getElementById("mdModalCloseBtn"),
    addStockForm: document.getElementById("mdAddStockForm"),
    addStockInput: document.getElementById("mdAddStockInput"),
    addStockSubmitBtn: document.getElementById("mdAddStockSubmitBtn"),
    addStockFeedback: document.getElementById("mdAddStockFeedback"),
    modalTableBody: document.getElementById("mdModalTableBody"),
    modalExcludedFooter: document.getElementById("mdModalExcludedFooter"),
    modalExcludedCount: document.getElementById("mdModalExcludedCount"),
    modalExcludedList: document.getElementById("mdModalExcludedList"),

    // 숨긴 섹터 모달
    hiddenModal: document.getElementById("mdHiddenModal"),
    hiddenModalCloseBtn: document.getElementById("mdHiddenModalCloseBtn"),
    restoreAllBtn: document.getElementById("mdRestoreAllBtn"),
    hiddenList: document.getElementById("mdHiddenList"),

    // 내 섹터 추가 모달
    createSectorModal: document.getElementById("mdCreateSectorModal"),
    createModalCloseBtn: document.getElementById("mdCreateModalCloseBtn"),
    createModalCancelBtn: document.getElementById("mdCreateModalCancelBtn"),
    createSectorForm: document.getElementById("mdCreateSectorForm"),
    createSectorNameInput: document.getElementById("mdCreateSectorNameInput"),
    createSectorStocksInput: document.getElementById("mdCreateSectorStocksInput"),
    createSectorPinnedCheck: document.getElementById("mdCreateSectorPinnedCheck"),
    createSectorFeedback: document.getElementById("mdCreateSectorFeedback"),
    createSectorSubmitBtn: document.getElementById("mdCreateSectorSubmitBtn"),

    // 키움 테마 불러오기 모달
    kiwoomPickerModal: document.getElementById("mdKiwoomPickerModal"),
    kiwoomPickerCloseBtn: document.getElementById("mdKiwoomPickerCloseBtn"),
    kiwoomSearchForm: document.getElementById("mdKiwoomSearchForm"),
    kiwoomSearchInput: document.getElementById("mdKiwoomSearchInput"),
    kiwoomRemoteBtn: document.getElementById("mdKiwoomRemoteBtn"),
    kiwoomPickerFeedback: document.getElementById("mdKiwoomPickerFeedback"),
    kiwoomThemeList: document.getElementById("mdKiwoomThemeList"),

    // 종목 메모 모달 + 단일 툴팁
    stockMemoModal: document.getElementById("mdStockMemoModal"),
    memoModalTitle: document.getElementById("mdMemoModalTitle"),
    memoModalCode: document.getElementById("mdMemoModalCode"),
    memoUpdatedAt: document.getElementById("mdMemoUpdatedAt"),
    memoModalCloseBtn: document.getElementById("mdMemoModalCloseBtn"),
    stockMemoForm: document.getElementById("mdStockMemoForm"),
    stockMemoTextarea: document.getElementById("mdStockMemoTextarea"),
    stockMemoFeedback: document.getElementById("mdStockMemoFeedback"),
    memoDeleteBtn: document.getElementById("mdMemoDeleteBtn"),
    memoCancelBtn: document.getElementById("mdMemoCancelBtn"),
    memoSaveBtn: document.getElementById("mdMemoSaveBtn"),
    memoTooltip: document.getElementById("mdMemoTooltip"),
  };

  if (!els.grid) return;

  function escapeHtml(text) {
    return String(text ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatPrice(val) {
    const num = Math.round(Number(val) || 0);
    return num > 0 ? num.toLocaleString("ko-KR") : "-";
  }

  function formatRate(val) {
    const num = Number(val) || 0;
    const prefix = num > 0 ? "+" : "";
    return `${prefix}${num.toFixed(2)}%`;
  }

  function formatAmountEok(val) {
    const num = Number(val) || 0;
    if (num >= 10000) return `${(num / 10000).toFixed(1)}조`;
    if (num >= 100) return `${Math.round(num).toLocaleString("ko-KR")}억`;
    if (num >= 1) return `${num.toFixed(1)}억`;
    if (num > 0) return `${Math.round(num * 100)}백만`;
    return "-";
  }

  function rateClass(val) {
    const num = Number(val) || 0;
    if (num > 0) return "val-up";
    if (num < 0) return "val-down";
    return "val-flat";
  }

  function showNotice(msg, type = "info", durationMs = 0) {
    clearTimeout(state.noticeTimer);
    if (!msg) {
      els.notice.classList.add("hidden");
      return;
    }
    els.notice.textContent = msg;
    els.notice.className = `md-notice${type === "error" ? " error" : type === "success" ? " success" : ""}`;
    if (durationMs > 0) {
      state.noticeTimer = setTimeout(() => els.notice.classList.add("hidden"), durationMs);
    }
  }

  function getStockMemo(code) {
    if (!code) return null;
    return state.stockMemos[String(code).toUpperCase()] || null;
  }

  // ===== 메모 단일 다크모드 툴팁 =====
  function hideMemoTooltip() {
    if (!els.memoTooltip) return;
    els.memoTooltip.classList.add("hidden");
    els.memoTooltip.innerHTML = "";
  }

  function showMemoTooltip(anchorEl, code, name) {
    const memo = getStockMemo(code);
    if (!memo || !memo.text || !els.memoTooltip) {
      hideMemoTooltip();
      return;
    }
    els.memoTooltip.innerHTML = `
      <div class="md-memo-tooltip-header">
        <span class="md-memo-tooltip-title">${escapeHtml(name || memo.name || code)} (${escapeHtml(code)})</span>
        <span class="md-memo-tooltip-time">${escapeHtml(memo.updated_at || "")}</span>
      </div>
      <div class="md-memo-tooltip-body">${escapeHtml(memo.text)}</div>
    `;
    els.memoTooltip.classList.remove("hidden");

    const rect = anchorEl.getBoundingClientRect();
    const tipRect = els.memoTooltip.getBoundingClientRect();
    let left = rect.left;
    let top = rect.bottom + 8;
    if (left + tipRect.width > window.innerWidth - 12) {
      left = Math.max(12, window.innerWidth - tipRect.width - 12);
    }
    if (top + tipRect.height > window.innerHeight - 12) {
      top = Math.max(12, rect.top - tipRect.height - 8);
    }
    els.memoTooltip.style.left = `${Math.round(left)}px`;
    els.memoTooltip.style.top = `${Math.round(top)}px`;
  }

  // ===== 잔나비 원클릭 추가 버튼 HTML =====
  function renderJzoneAction(stock) {
    const code = String(stock.code || "").toUpperCase();
    const name = stock.name || code;
    if (state.jzoneCodes.has(code) || stock.in_jzone) {
      return '<span class="md-jzone-watching" title="이미 잔나비 관심목록에서 감시 중입니다">감시중</span>';
    }
    return `<button type="button" class="md-jzone-btn" data-md-add-jzone="${escapeHtml(code)}" data-md-add-name="${escapeHtml(name)}" title="오늘 확정일·당일 고가 기준으로 잔나비 감시목록에 즉시 추가">+ 잔나비</button>`;
  }

  // ===== 실시간 연결 배지 =====
  function renderRealtimeBadge(rt) {
    if (!rt || !els.wsBadge) return;
    state.realtime = rt;
    const ex = rt.exchange || "KRX";
    const wsDash = Number(rt.ws_dashboard_count ?? rt.subscribed_normal ?? 0);
    const over = Number(rt.overflow_rest_count ?? 0);
    const overTxt = over > 0 ? ` · 백업 ${over}` : "";

    if (rt.connected && rt.transport === "ws") {
      els.wsBadge.className = "md-ws-pill";
      els.wsBadge.textContent = `🟢 실시간 ${ex} (${wsDash}종목${overTxt})`;
    } else if (rt.transport === "rest_fallback" || rt.transport === "reconnecting") {
      els.wsBadge.className = "md-ws-pill fallback";
      els.wsBadge.textContent = `🟡 REST 백업 (${ex})`;
    } else {
      els.wsBadge.className = "md-ws-pill idle";
      els.wsBadge.textContent = `⚪ ${rt.session_label || "장외 대기"}`;
    }
  }

  // ===== 섹터 내 종목 및 카드 재정렬/렌더링 =====
  function resortSectorsInMemory() {
    const minTv = state.minTradingValueEok || 0;
    for (const sec of state.sectors) {
      const all = Array.isArray(sec.all_stocks) ? sec.all_stocks : [];
      all.sort((a, b) => {
        if (state.sort === "amount") {
          return (b.trading_value_eok - a.trading_value_eok) || (b.change_rate - a.change_rate);
        }
        return (b.change_rate - a.change_rate) || (b.trading_value_eok - a.trading_value_eok);
      });
      const filtered = minTv > 0 ? all.filter((s) => (Number(s.trading_value_eok) || 0) >= minTv) : all;
      sec.filtered_stock_count = filtered.length;
      sec.top_stocks = filtered.slice(0, TOP_STOCKS_PER_CARD);
      sec.top4_trading_value_eok = Number(
        sec.top_stocks.reduce((acc, s) => acc + (Number(s.trading_value_eok) || 0), 0).toFixed(1)
      );
      sec.top4_avg_change_rate = sec.top_stocks.length
        ? Number((sec.top_stocks.reduce((acc, s) => acc + (Number(s.change_rate) || 0), 0) / sec.top_stocks.length).toFixed(2))
        : 0;
    }

    state.sectors.sort((a, b) => {
      if (Boolean(a.is_pinned) !== Boolean(b.is_pinned)) return a.is_pinned ? -1 : 1;
      if (a.is_pinned && b.is_pinned) return 0;
      if (state.sort === "amount") {
        return (b.top4_trading_value_eok - a.top4_trading_value_eok) || (b.top4_avg_change_rate - a.top4_avg_change_rate);
      }
      return (b.top4_avg_change_rate - a.top4_avg_change_rate) || (b.top4_trading_value_eok - a.top4_trading_value_eok);
    });
  }

  function renderSkeletons(count = 12) {
    els.grid.innerHTML = Array.from({ length: count })
      .map(
        () => `
        <div class="md-skeleton-card">
          <div class="md-skeleton-bar" style="height:18px;width:68%"></div>
          <div class="md-skeleton-bar"></div>
          <div class="md-skeleton-bar"></div>
          <div class="md-skeleton-bar" style="width:74%"></div>
        </div>`
      )
      .join("");
  }

  function getStockZones(stock) {
    const code = String(stock?.code || "").toUpperCase();
    const out = [];
    const inJ = state.jzoneCodes.has(code) || Boolean(stock?.in_jzone);
    const inN = state.nzoneCodes.has(code) || Boolean(stock?.in_nzone);
    if (inJ) out.push("J존");
    if (inN) out.push("N존");
    if (Array.isArray(stock?.zones)) {
      for (const z of stock.zones) {
        if (z !== "J존" && z !== "N존" && !out.includes(z)) out.push(z);
      }
    }
    return out;
  }

  function getZoneBadgeClass(zone) {
    const z = String(zone || "").trim().toUpperCase();
    if (z.startsWith("J")) return "md-zone-badge zone-j";
    if (z.startsWith("N")) return "md-zone-badge zone-n";
    if (z.startsWith("B")) return "md-zone-badge zone-b";
    return "md-zone-badge";
  }

  function renderZoneBadgesHtml(zones) {
    if (!Array.isArray(zones) || !zones.length) return "";
    return zones
      .map((z) => `<span class="${getZoneBadgeClass(z)}">${escapeHtml(z)}</span>`)
      .join("");
  }

  function renderMiniCandleSvg(openPx, highPx, lowPx, closePx, changeRate = 0) {
    const o = Number(openPx) || 0;
    const h = Number(highPx) || 0;
    const l = Number(lowPx) || 0;
    const c = Number(closePx) || 0;
    if (o <= 0 || h <= 0 || l <= 0 || c <= 0) {
      return '<span class="val-flat">-</span>';
    }
    const maxP = Math.max(o, h, l, c);
    const minP = Math.min(o, h, l, c);
    const span = maxP - minP;
    const isDoji = c === o;
    const color = c > o ? "#ff5b62" : c < o ? "#4c9aff" : (Number(changeRate) > 0 ? "#ff5b62" : Number(changeRate) < 0 ? "#4c9aff" : "#cbd5e1");

    const W = 16;
    const H = 22;
    const padY = 2;
    const drawH = H - padY * 2;
    const toY = (px) => (span <= 0 ? H / 2 : padY + ((maxP - px) / span) * drawH);

    const yHigh = toY(maxP);
    const yLow = toY(minP);
    const yOpen = toY(o);
    const yClose = toY(c);
    const bodyTop = isDoji ? yClose - 0.8 : Math.min(yOpen, yClose);
    const bodyH = isDoji ? 1.6 : Math.max(2, Math.abs(yClose - yOpen));
    const cx = W / 2;

    const tip = `시가 ${o.toLocaleString("ko-KR")} / 고가 ${h.toLocaleString("ko-KR")} / 저가 ${l.toLocaleString("ko-KR")} / 현재 ${c.toLocaleString("ko-KR")}`;
    return `
      <svg class="md-candle-svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" aria-label="${escapeHtml(tip)}">
        <title>${escapeHtml(tip)}</title>
        <line x1="${cx}" y1="${yHigh.toFixed(1)}" x2="${cx}" y2="${yLow.toFixed(1)}" stroke="${color}" stroke-width="1.4" stroke-linecap="round" />
        <rect x="4" y="${bodyTop.toFixed(1)}" width="8" height="${bodyH.toFixed(1)}" rx="0.8" fill="${color}" />
      </svg>
    `;
  }

  function matchesQuery(text, normQ) {
    if (!normQ) return false;
    return String(text || "").toLowerCase().replace(/\s+/g, "").includes(normQ);
  }

  function renderStockRowHtml(stock, { isSearchMatch = false } = {}) {
    const code = String(stock.code || "").toUpperCase();
    const name = stock.name || code;
    const memo = getStockMemo(code);
    const hasMemo = Boolean(memo && memo.text);
    const zones = getStockZones(stock);
    const isWatched = zones.length > 0;
    const isLimit = Boolean(stock.is_upper_limit);
    const limitBadge = isLimit ? '<span class="md-zone-badge zone-limit">상한</span>' : "";
    const zoneBadges = renderZoneBadgesHtml(zones);
    const memoBtn = hasMemo
      ? `<button type="button" class="md-memo-icon-btn" data-md-memo-trigger="${escapeHtml(code)}" data-md-memo-name="${escapeHtml(name)}" title="종목 메모 보기/수정">📝</button>`
      : "";
    const rowCls = [isLimit ? "md-row-limit" : "", isSearchMatch ? "md-row-search-match" : ""].filter(Boolean).join(" ");
    const nameBtnCls = [
      "md-stock-name-btn",
      hasMemo ? "has-memo" : "",
      isWatched ? "md-stock-watched" : "",
      isLimit ? "md-stock-limit" : "",
    ]
      .filter(Boolean)
      .join(" ");

    return `
      <tr class="${rowCls}" data-md-stock="${escapeHtml(code)}">
        <td>
          <div class="md-name-cell">
            <button type="button" class="${nameBtnCls}" data-md-open-chart="${escapeHtml(code)}" data-md-chart-name="${escapeHtml(name)}" data-md-memo-code="${escapeHtml(code)}" data-md-memo-name="${escapeHtml(name)}" title="클릭하여 차트 및 J존 추가 보기">
              <span class="md-stock-name">${escapeHtml(name)}</span>
            </button>
            ${memoBtn}
            ${limitBadge}
            ${zoneBadges}
          </div>
        </td>
        <td class="md-price-cell tabular">${formatPrice(stock.price)}</td>
        <td class="md-rate-cell tabular ${rateClass(stock.change_rate)}">${formatRate(stock.change_rate)}</td>
        <td class="md-amount-cell tabular">${formatAmountEok(stock.trading_value_eok)}</td>
        <td class="md-candle-cell">${renderMiniCandleSvg(stock.open_price, stock.high_price, stock.low_price, stock.price, stock.change_rate)}</td>
      </tr>
    `;
  }

  function renderGrid({ focusEditInput = false } = {}) {
    els.grid.classList.toggle("md-grid-cols-3", state.displayLimit === 6);

    const rawQ = String(state.searchQuery || "").trim();
    const normQ = rawQ.toLowerCase().replace(/\s+/g, "");

    if (!state.sectors.length) {
      els.grid.innerHTML = `
        <div class="md-grid-empty">
          <div>표시할 섹터가 없습니다.</div>
          ${state.hiddenThemes.length ? '<button type="button" class="md-btn md-btn-primary" data-md-open-hidden>숨긴 섹터 복원하기</button>' : ""}
        </div>`;
      return;
    }

    const filteredEntries = state.sectors
      .map((sec) => {
        if (!normQ) {
          return { sec, sectorMatched: false, displayStocks: sec.top_stocks || [], matchedCodes: new Set() };
        }
        const sectorMatched = matchesQuery(sec.name, normQ) || matchesQuery(sec.original_name, normQ);
        const allStocks = Array.isArray(sec.stocks) ? sec.stocks : (sec.top_stocks || []);
        const matchedStocks = allStocks.filter(
          (st) => matchesQuery(st.name, normQ) || matchesQuery(st.code, normQ)
        );
        if (!sectorMatched && !matchedStocks.length) return null;

        const matchedCodes = new Set(matchedStocks.map((s) => String(s.code || "").toUpperCase()));
        let displayStocks = [];
        if (matchedStocks.length) {
          const rest = (sec.top_stocks || []).filter(
            (s) => !matchedCodes.has(String(s.code || "").toUpperCase())
          );
          displayStocks = [...matchedStocks, ...rest].slice(0, Math.max(TOP_STOCKS_PER_CARD, matchedStocks.length));
        } else {
          displayStocks = sec.top_stocks || [];
        }
        return { sec, sectorMatched, displayStocks, matchedCodes };
      })
      .filter(Boolean);

    if (normQ && !filteredEntries.length) {
      els.grid.innerHTML = `
        <div class="md-grid-empty">
          <div><strong>"${escapeHtml(rawQ)}"</strong>와 일치하는 대시보드 섹터·종목이 없습니다. (상단 드롭다운에서 전체 상장 종목을 선택해 차트를 열 수 있습니다)</div>
          <button type="button" class="md-btn md-btn-primary" data-md-clear-search>검색 초기화</button>
        </div>`;
      return;
    }

    els.grid.innerHTML = filteredEntries
      .map(({ sec, sectorMatched, displayStocks, matchedCodes }) => {
        const isEditing = state.editingSectorCode === sec.code;
        const headerHtml = isEditing
          ? `
            <div class="md-card-header editing">
              <form class="md-rename-form" data-md-rename-form="${escapeHtml(sec.code)}">
                <input type="text" class="md-rename-input" value="${escapeHtml(sec.name)}" maxlength="40" required />
                <button type="submit" class="md-rename-btn primary">저장</button>
                ${sec.is_renamed ? `<button type="button" class="md-rename-btn reset" data-md-reset-sector="${escapeHtml(sec.code)}">복원</button>` : ""}
                <button type="button" class="md-rename-btn" data-md-cancel-rename>취소</button>
              </form>
            </div>`
          : `
            <div class="md-card-header" role="button" tabindex="0" data-md-open-sector="${escapeHtml(sec.code)}">
              <div class="md-card-title-wrap">
                <button type="button" class="md-icon-btn md-pin-btn${sec.is_pinned ? " active" : ""}" data-md-pin-sector="${escapeHtml(sec.code)}" title="${sec.is_pinned ? "상단 고정 해제" : "상단 고정"}">📌</button>
                <span class="md-card-title" title="${escapeHtml(sec.name)}">${escapeHtml(sec.name)}</span>
                <button type="button" class="md-icon-btn" data-md-edit-sector="${escapeHtml(sec.code)}" title="섹터 이름 수정">✏️</button>
                <span class="md-card-count tabular">${sec.stock_count}</span>
                ${
                  sec.name === "신규주" || sec.original_name === "신규주"
                    ? '<button type="button" class="md-ipo-check-btn" data-md-ipo-check title="오늘 날짜 신규상장주(스팩·ETF·ETN·리츠 제외) 즉시 조회 및 자동 등록">신규주 체크</button>'
                    : ""
                }
              </div>
              <div class="md-card-metrics tabular">
                <span class="md-card-amount">${formatAmountEok(sec.top4_trading_value_eok)}</span>
                <span class="md-card-rate ${rateClass(sec.top4_avg_change_rate)}">${formatRate(sec.top4_avg_change_rate)}</span>
                <button type="button" class="md-icon-btn md-hide-btn" data-md-hide-sector="${escapeHtml(sec.code)}" title="섹터 숨기기">✕</button>
              </div>
            </div>`;

        const rowsHtml = displayStocks && displayStocks.length
          ? displayStocks
              .map((st) =>
                renderStockRowHtml(st, {
                  isSearchMatch: matchedCodes.has(String(st.code || "").toUpperCase()),
                })
              )
              .join("")
          : `<tr class="md-empty-filter-row"><td colspan="5">${
              state.minTradingValueEok > 0
                ? `최소 거래대금 ${state.minTradingValueEok.toLocaleString("ko-KR")}억 이상 종목 없음`
                : "종목 시세를 불러오는 중..."
            }</td></tr>`;

        const cardCls = [
          "md-sector-card",
          sec.is_pinned ? "pinned" : "",
          sectorMatched ? "md-card-search-match" : "",
        ]
          .filter(Boolean)
          .join(" ");

        return `
          <article class="${cardCls}" data-md-sector="${escapeHtml(sec.code)}">
            ${headerHtml}
            <div class="md-card-body">
              <table class="md-stock-table">
                <thead>
                  <tr>
                    <th>종목명</th>
                    <th>현재가</th>
                    <th>등락률</th>
                    <th title="KRX + NXT 통합 합산 거래대금">거래대금(통합)</th>
                    <th>일봉</th>
                  </tr>
                </thead>
                <tbody>${rowsHtml}</tbody>
              </table>
            </div>
          </article>`;
      })
      .join("");

    if (focusEditInput && state.editingSectorCode) {
      const inp = els.grid.querySelector(".md-rename-input");
      if (inp) {
        inp.focus();
        inp.select();
      }
    }
  }

  function renderModalContent() {
    if (!state.openSectorCode) return;
    const sec = state.sectors.find((s) => s.code === state.openSectorCode);
    if (!sec) {
      closeModal();
      return;
    }

    els.modalTitle.textContent = sec.name;
    els.modalCount.textContent = `${sec.stock_count}종목`;
    els.modalCustomPill.classList.toggle("hidden", !sec.is_custom_sector);
    els.deleteCustomSectorBtn.classList.toggle("hidden", !sec.is_custom_sector);

    if (sec.is_renamed && sec.original_name && sec.original_name !== sec.name) {
      els.modalOrigName.textContent = `원본: ${sec.original_name}`;
      els.modalOrigWrap.classList.remove("hidden");
    } else {
      els.modalOrigWrap.classList.add("hidden");
    }

    els.modalSummary.innerHTML = `
      <span>상위4 통합거래대금 <strong>${formatAmountEok(sec.top4_trading_value_eok)}</strong></span>
      <span>상위4 평균 <strong class="${rateClass(sec.top4_avg_change_rate)}">${formatRate(sec.top4_avg_change_rate)}</strong></span>
      <span>전체 통합합계 <strong>${formatAmountEok(sec.total_trading_value_eok)}</strong></span>
      <span>전체 평균 <strong class="${rateClass(sec.avg_change_rate)}">${formatRate(sec.avg_change_rate)}</strong></span>
    `;

    const minTv = state.minTradingValueEok || 0;
    const allStocks = sec.all_stocks || [];
    els.modalTableBody.innerHTML = allStocks
      .map((st, idx) => {
        const code = String(st.code || "").toUpperCase();
        const memo = getStockMemo(code);
        const hasMemo = Boolean(memo && memo.text);
        const dimmed = minTv > 0 && (Number(st.trading_value_eok) || 0) < minTv;
        const clsList = [st.is_upper_limit ? "md-row-limit" : "", dimmed ? "md-row-dimmed" : ""].filter(Boolean).join(" ");
        return `
          <tr class="${clsList}">
            <td class="col-rank">${idx + 1}</td>
            <td class="col-name">
              <div class="md-modal-stock-name">
                <button type="button" class="md-stock-name-btn${hasMemo ? " has-memo" : ""}" data-md-memo-code="${escapeHtml(code)}" data-md-memo-name="${escapeHtml(st.name || code)}">
                  <span class="md-stock-name">${escapeHtml(st.name || code)}</span>
                  ${hasMemo ? '<span class="md-memo-icon">📝</span>' : ""}
                </button>
                <span class="md-stock-code">${escapeHtml(code)}</span>
                ${st.is_upper_limit ? '<span class="md-limit-badge">상한</span>' : ""}
                ${st.is_custom ? '<span class="md-custom-badge">추가</span>' : ""}
              </div>
            </td>
            <td>${formatPrice(st.price)}</td>
            <td class="md-rate-cell ${rateClass(st.change_rate)}">${formatRate(st.change_rate)}</td>
            <td>${formatAmountEok(st.trading_value_eok)}</td>
            <td class="col-jzone">${renderJzoneAction(st)}</td>
            <td class="col-action">
              <button type="button" class="md-delete-stock-btn" data-md-remove-stock="${escapeHtml(code)}" title="종목 삭제/제외">✕</button>
            </td>
          </tr>`;
      })
      .join("");

    const excluded = sec.excluded_stocks || [];
    if (excluded.length) {
      els.modalExcludedFooter.classList.remove("hidden");
      els.modalExcludedCount.textContent = String(excluded.length);
      els.modalExcludedList.innerHTML = excluded
        .map(
          (ex) => `
          <button type="button" class="md-restore-chip" data-md-restore-stock="${escapeHtml(ex.code)}">
            <span>↺ ${escapeHtml(ex.name || ex.code)}</span>
          </button>`
        )
        .join("");
    } else {
      els.modalExcludedFooter.classList.add("hidden");
    }
  }

  function renderHiddenList() {
    const list = state.hiddenThemes || [];
    els.restoreAllBtn.disabled = list.length === 0;
    if (!list.length) {
      els.hiddenList.innerHTML = '<div style="padding:28px;text-align:center;color:#9aa5b6;">숨긴 섹터가 없습니다.</div>';
      return;
    }
    els.hiddenList.innerHTML = list
      .map(
        (item) => `
        <div class="md-list-item">
          <div>
            <div class="md-list-item-name">${escapeHtml(item.name)}</div>
            <div class="md-list-item-sub">코드 ${escapeHtml(item.code)}</div>
          </div>
          <button type="button" class="md-btn" data-md-unhide-sector="${escapeHtml(item.code)}">다시 보이기</button>
        </div>`
      )
      .join("");
  }

  function syncToolbarControls() {
    els.sortChangeBtn.classList.toggle("active", state.sort === "change");
    els.sortAmountBtn.classList.toggle("active", state.sort === "amount");
    els.minAmountSelect.value = String(state.minTradingValueEok || 0);
    els.minAmountWrap.classList.toggle("active", (state.minTradingValueEok || 0) > 0);
    els.limitGroup.querySelectorAll("[data-md-limit]").forEach((btn) => {
      btn.classList.toggle("active", Number(btn.getAttribute("data-md-limit")) === state.displayLimit);
    });
    els.lockSectorsBtn.classList.toggle("locked", state.lockSectors);
    els.lockSectorsText.textContent = state.lockSectors ? "내 섹터 고정 ON" : "내 섹터 고정 OFF";
    const hCnt = state.hiddenThemes.length;
    els.hiddenCountBadge.textContent = String(hCnt);
    els.hiddenSectorsBtn.classList.toggle("has-hidden", hCnt > 0);
  }

  function applySnapshot(payload, { skipGridIfEditing = true } = {}) {
    if (!payload) return;
    state.displayLimit = Number(payload.display_limit) || 0;
    state.minTradingValueEok = Number(payload.min_trading_value_eok) || 0;
    state.lockSectors = payload.lock_sectors !== false;
    state.sectors = Array.isArray(payload.sectors) ? payload.sectors : [];
    state.hiddenThemes = Array.isArray(payload.hidden_themes) ? payload.hidden_themes : [];
    state.stockMemos = payload.stock_memos && typeof payload.stock_memos === "object" ? payload.stock_memos : {};
    if (Array.isArray(payload.jzone_codes)) {
      state.jzoneCodes = new Set(payload.jzone_codes.map((c) => String(c).toUpperCase()));
    }
    if (Array.isArray(payload.nzone_codes)) {
      state.nzoneCodes = new Set(payload.nzone_codes.map((c) => String(c).toUpperCase()));
    }

    syncToolbarControls();
    els.updatedTime.textContent = payload.updated_at || "--:--:--";
    els.liveDot.classList.toggle("syncing", Boolean(payload.is_syncing));
    if (payload.realtime) renderRealtimeBadge(payload.realtime);

    if (payload.error) {
      showNotice(payload.error, "error");
    } else if (payload.rate_limited) {
      showNotice("키움 API 유량 제한(429) 보호 중입니다. 기존 캐시와 실시간 WebSocket을 유지하며 자동 재시도합니다.");
    } else if (payload.is_syncing && !state.initialWarmupDone) {
      const done = payload.sync_progress?.done || 0;
      const total = payload.sync_progress?.total || 15;
      showNotice(`키움 테마 구성종목 및 상한가 기준 동기화 중... (${done}/${total} 섹터)`);
    } else {
      els.notice.classList.add("hidden");
    }

    if (!(skipGridIfEditing && state.editingSectorCode)) {
      renderGrid();
    }
    if (state.openSectorCode) renderModalContent();
    if (state.hiddenModalOpen) renderHiddenList();
  }

  // ===== 실시간 SSE 틱 수신 -> 즉각 패치 및 스로틀 재정렬 =====
  function onRealtimeTick(patch) {
    if (!patch || !patch.stock || !patch.stock.code) return;
    const st = patch.stock;
    const code = String(st.code).toUpperCase();
    let changed = false;

    for (const sec of state.sectors) {
      for (const item of sec.all_stocks || []) {
        if (String(item.code || "").toUpperCase() !== code) continue;
        item.price = st.price;
        item.change_rate = st.change_rate;
        if (st.trading_value_eok > 0) {
          item.trading_value_eok = Math.max(Number(item.trading_value_eok) || 0, Number(st.trading_value_eok));
        }
        if (st.open_price > 0) item.open_price = st.open_price;
        if (st.high_price > 0) item.high_price = st.high_price;
        if (st.low_price > 0) item.low_price = st.low_price;
        item.is_upper_limit = Boolean(st.is_upper_limit);
        item.exchange = st.exchange || item.exchange;
        changed = true;
      }
    }

    if (!changed) return;
    if (patch.updated_at) els.updatedTime.textContent = patch.updated_at;
    // 비활성 탭일 때는 메모리 캐시만 갱신하고 DOM 렌더링을 일시 중지해 리소스 절약
    if (!state.active) return;

    state.tickDirty = true;
    if (!state.renderTimer) {
      state.renderTimer = setTimeout(() => {
        state.renderTimer = null;
        if (!state.tickDirty || !state.active) return;
        state.tickDirty = false;
        resortSectorsInMemory();
        if (!state.editingSectorCode) renderGrid();
        if (state.openSectorCode) renderModalContent();
      }, RENDER_THROTTLE_MS);
    }
  }

  // ===== API 호출 =====
  async function fetchDashboard({ forceRefresh = false } = {}) {
    if (state.isFetching && !forceRefresh) return;
    state.isFetching = true;
    if (forceRefresh) els.refreshBtn.classList.add("spinning");
    try {
      const url = forceRefresh
        ? `/api/dashboard/refresh?sort=${encodeURIComponent(state.sort)}`
        : `/api/dashboard/themes?sort=${encodeURIComponent(state.sort)}`;
      const res = await fetch(url, { method: forceRefresh ? "POST" : "GET", cache: "no-store" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const payload = await res.json();
      if (!payload.is_syncing && (payload.count || 0) > 0) {
        state.initialWarmupDone = true;
      }
      applySnapshot(payload, { skipGridIfEditing: true });

      if (state.active && payload.is_syncing) {
        clearTimeout(state.warmupTimer);
        state.warmupTimer = setTimeout(() => {
          if (state.active) fetchDashboard();
        }, INITIAL_POLL_MS);
      }
    } catch (err) {
      showNotice(`대시보드 데이터 조회 오류: ${err.message}`, "error");
    } finally {
      state.isFetching = false;
      if (forceRefresh) setTimeout(() => els.refreshBtn.classList.remove("spinning"), 350);
    }
  }

  async function notifyTabActive(active) {
    try {
      await fetch("/api/dashboard/active", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ active: Boolean(active) }),
      });
    } catch (_) {}
  }

  async function handleAddToJzone(code, name, btnEl) {
    if (!code) return;
    const normCode = String(code).toUpperCase();
    if (btnEl) {
      btnEl.disabled = true;
      btnEl.textContent = "추가중";
    }
    try {
      const res = await fetch("/api/dashboard/add-to-jzone", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code: normCode, name }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);

      state.jzoneCodes.add(normCode);
      const r = data.result || {};
      renderGrid();
      if (state.openSectorCode) renderModalContent();
      window.FzoneController?.refreshOverview?.();

      const msg = `'${r.name || name}(${normCode})' 잔나비 관심목록 추가 완료 | 고점 ${formatPrice(r.ref_high)}원 (J1 ${formatPrice(r.b1_price)} / J2 ${formatPrice(r.b2_price)} / J3 ${formatPrice(r.b3_price)})`;
      showNotice(msg, "success", 6000);
      window.FzoneController?.showNotice?.(msg, "success", 5500);
    } catch (err) {
      showNotice(`잔나비 추가 실패: ${err.message}`, "error", 5500);
      if (btnEl) {
        btnEl.disabled = false;
        btnEl.textContent = "+ 잔나비";
      }
    }
  }

  async function apiMutate(url, method, bodyObj = null) {
    const opts = { method };
    if (bodyObj !== null) {
      opts.headers = { "Content-Type": "application/json" };
      opts.body = JSON.stringify(bodyObj);
    }
    const res = await fetch(url, opts);
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    if (data.snapshot) applySnapshot(data.snapshot, { skipGridIfEditing: false });
    return data;
  }

  // ===== 모달 제어 =====
  function openModal(code) {
    state.openSectorCode = code;
    els.addStockFeedback.classList.add("hidden");
    els.addStockInput.value = "";
    renderModalContent();
    els.modal.classList.remove("hidden");
  }

  function closeModal() {
    state.openSectorCode = null;
    els.modal.classList.add("hidden");
  }

  function openHiddenModal() {
    state.hiddenModalOpen = true;
    renderHiddenList();
    els.hiddenModal.classList.remove("hidden");
  }

  function closeHiddenModal() {
    state.hiddenModalOpen = false;
    els.hiddenModal.classList.add("hidden");
  }

  function openCreateSectorModal() {
    state.createModalOpen = true;
    els.createSectorForm.reset();
    els.createSectorPinnedCheck.checked = true;
    els.createSectorFeedback.classList.add("hidden");
    els.createSectorModal.classList.remove("hidden");
    setTimeout(() => els.createSectorNameInput.focus(), 20);
  }

  function closeCreateSectorModal() {
    state.createModalOpen = false;
    els.createSectorModal.classList.add("hidden");
  }

  async function loadKiwoomThemes({ query = "", remote = false } = {}) {
    els.kiwoomThemeList.innerHTML = '<div style="padding:20px;text-align:center;color:#9aa5b6;">키움 테마 목록 조회 중...</div>';
    try {
      const res = await fetch(`/api/dashboard/kiwoom-themes?q=${encodeURIComponent(query)}&remote=${remote ? "true" : "false"}`);
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      const items = data.themes || [];
      if (!items.length) {
        els.kiwoomThemeList.innerHTML = '<div style="padding:24px;text-align:center;color:#9aa5b6;">검색된 키움 테마가 없습니다. [서버 검색]을 시도해 보세요.</div>';
        return;
      }
      els.kiwoomThemeList.innerHTML = items
        .map(
          (t) => `
          <div class="md-list-item">
            <div>
              <div class="md-list-item-name">${escapeHtml(t.name)} <span class="md-stock-code">(${escapeHtml(t.code)})</span></div>
              <div class="md-list-item-sub">종목 ${t.stock_count || "-"}개 · 등락률 <span class="${rateClass(t.change_rate)}">${formatRate(t.change_rate)}</span></div>
            </div>
            ${
              t.already_added
                ? '<span class="md-added-pill">추가됨</span>'
                : `<button type="button" class="md-btn md-btn-primary" data-md-add-kiwoom="${escapeHtml(t.code)}" data-md-add-kiwoom-name="${escapeHtml(t.name)}">+ 불러오기</button>`
            }
          </div>`
        )
        .join("");
    } catch (err) {
      els.kiwoomThemeList.innerHTML = `<div style="padding:20px;text-align:center;color:#fda4af;">오류: ${escapeHtml(err.message)}</div>`;
    }
  }

  function openKiwoomPickerModal() {
    state.kiwoomPickerOpen = true;
    els.kiwoomSearchInput.value = "";
    els.kiwoomPickerFeedback.classList.add("hidden");
    els.kiwoomPickerModal.classList.remove("hidden");
    loadKiwoomThemes({ query: "", remote: false });
    setTimeout(() => els.kiwoomSearchInput.focus(), 20);
  }

  function closeKiwoomPickerModal() {
    state.kiwoomPickerOpen = false;
    els.kiwoomPickerModal.classList.add("hidden");
  }

  function openStockMemoModal(code, name) {
    hideMemoTooltip();
    const normCode = String(code || "").toUpperCase();
    const existing = getStockMemo(normCode);
    state.memoModalStock = { code: normCode, name: name || existing?.name || normCode };
    els.memoModalTitle.textContent = state.memoModalStock.name;
    els.memoModalCode.textContent = normCode;
    els.memoUpdatedAt.textContent = existing?.updated_at ? `마지막 수정: ${existing.updated_at}` : "저장된 메모가 없습니다.";
    els.stockMemoTextarea.value = existing?.text || "";
    els.memoDeleteBtn.classList.toggle("hidden", !existing);
    els.stockMemoFeedback.classList.add("hidden");
    els.stockMemoModal.classList.remove("hidden");
    setTimeout(() => els.stockMemoTextarea.focus(), 20);
  }

  function closeStockMemoModal() {
    state.memoModalStock = null;
    els.stockMemoModal.classList.add("hidden");
  }

  // ===== 이벤트 바인딩 =====
  els.sortChangeBtn.addEventListener("click", () => {
    if (state.sort === "change") return;
    state.sort = "change";
    syncToolbarControls();
    resortSectorsInMemory();
    renderGrid();
    fetchDashboard();
  });

  els.sortAmountBtn.addEventListener("click", () => {
    if (state.sort === "amount") return;
    state.sort = "amount";
    syncToolbarControls();
    resortSectorsInMemory();
    renderGrid();
    fetchDashboard();
  });

  els.minAmountSelect.addEventListener("change", (e) => {
    const val = Number(e.target.value) || 0;
    state.minTradingValueEok = val;
    syncToolbarControls();
    apiMutate(`/api/dashboard/settings/min-trading-value?sort=${encodeURIComponent(state.sort)}`, "PUT", {
      min_trading_value_eok: val,
    }).catch((err) => showNotice(`필터 설정 오류: ${err.message}`, "error"));
  });

  els.limitGroup.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-md-limit]");
    if (!btn) return;
    const val = Number(btn.getAttribute("data-md-limit"));
    if (val === state.displayLimit) return;
    state.displayLimit = val;
    syncToolbarControls();
    apiMutate(`/api/dashboard/settings/display-limit?sort=${encodeURIComponent(state.sort)}`, "PUT", {
      display_limit: val,
    }).catch((err) => showNotice(`표시 개수 설정 오류: ${err.message}`, "error"));
  });

  els.lockSectorsBtn.addEventListener("click", () => {
    apiMutate(`/api/dashboard/settings/lock-sectors?sort=${encodeURIComponent(state.sort)}`, "PUT", {
      lock_sectors: !state.lockSectors,
    }).catch((err) => showNotice(`내 섹터 고정 오류: ${err.message}`, "error"));
  });

  els.openKiwoomPickerBtn.addEventListener("click", openKiwoomPickerModal);
  els.openCreateSectorBtn.addEventListener("click", openCreateSectorModal);
  els.hiddenSectorsBtn.addEventListener("click", openHiddenModal);
  els.refreshBtn.addEventListener("click", () => fetchDashboard({ forceRefresh: true }));

  // 카드 그리드 클릭 위임
  els.grid.addEventListener("click", (e) => {
    const jzBtn = e.target.closest("[data-md-add-jzone]");
    if (jzBtn) {
      e.stopPropagation();
      handleAddToJzone(jzBtn.getAttribute("data-md-add-jzone"), jzBtn.getAttribute("data-md-add-name") || "", jzBtn);
      return;
    }
    const memoTrig = e.target.closest("[data-md-memo-trigger]");
    if (memoTrig) {
      e.stopPropagation();
      openStockMemoModal(memoTrig.getAttribute("data-md-memo-trigger"), memoTrig.getAttribute("data-md-memo-name") || "");
      return;
    }
    const chartBtn = e.target.closest("[data-md-open-chart]");
    if (chartBtn) {
      e.stopPropagation();
      hideMemoTooltip();
      const sc = chartBtn.getAttribute("data-md-open-chart");
      const sn = chartBtn.getAttribute("data-md-chart-name") || "";
      if (window.FzoneStockChartModal?.open) {
        window.FzoneStockChartModal.open(sc, sn);
      } else {
        openStockMemoModal(sc, sn);
      }
      return;
    }
    const memoBtn = e.target.closest("[data-md-memo-code]");
    if (memoBtn) {
      e.stopPropagation();
      openStockMemoModal(memoBtn.getAttribute("data-md-memo-code"), memoBtn.getAttribute("data-md-memo-name") || "");
      return;
    }
    if (e.target.closest("[data-md-open-hidden]")) {
      openHiddenModal();
      return;
    }
    if (e.target.closest("[data-md-clear-search]")) {
      clearGlobalSearch();
      return;
    }
    const ipoCheckBtn = e.target.closest("[data-md-ipo-check]");
    if (ipoCheckBtn) {
      e.stopPropagation();
      if (ipoCheckBtn.disabled) return;
      ipoCheckBtn.disabled = true;
      const origTxt = ipoCheckBtn.textContent;
      ipoCheckBtn.textContent = "체크 중...";
      apiMutate(`/api/dashboard/ipo/check?sort=${encodeURIComponent(state.sort)}`, "POST")
        .then((data) => {
          const r = data?.result || {};
          const added = Array.isArray(r.added) ? r.added : [];
          const found = Array.isArray(r.found) ? r.found : [];
          const srcLabel = r.source === "kiwoom_api" ? "키움 마스터" : r.source === "krx_kind" ? "KRX KIND" : "조회 실패";
          if (r.error) {
            showNotice(`신규주 조회 실패: ${r.error}`, "error", 6000);
          } else if (added.length > 0) {
            const names = added.map((a) => `${a.name}(${a.code})`).join(", ");
            showNotice(`🆕 오늘 신규상장주 ${added.length}종목 추가 완료: ${names} (${srcLabel})`, "success", 6000);
          } else if (found.length > 0) {
            const names = found.map((a) => `${a.name}(${a.code})`).join(", ");
            showNotice(`오늘 신규상장주(${names})는 이미 '신규주' 카드에 등록되어 있습니다. (${srcLabel})`, "info", 5000);
          } else {
            showNotice(`오늘(${r.target_date || ""}) 일반 신규상장 종목이 없습니다. (${srcLabel} 기준)`, "info", 4500);
          }
        })
        .catch((err) => showNotice(`신규주 체크 오류: ${err.message}`, "error", 5000))
        .finally(() => {
          ipoCheckBtn.disabled = false;
          ipoCheckBtn.textContent = origTxt;
        });
      return;
    }
    const pinBtn = e.target.closest("[data-md-pin-sector]");
    if (pinBtn) {
      e.stopPropagation();
      apiMutate(`/api/dashboard/themes/${encodeURIComponent(pinBtn.getAttribute("data-md-pin-sector"))}/pin?sort=${encodeURIComponent(state.sort)}`, "POST", {})
        .catch((err) => showNotice(`상단 고정 오류: ${err.message}`, "error"));
      return;
    }
    const hideBtn = e.target.closest("[data-md-hide-sector]");
    if (hideBtn) {
      e.stopPropagation();
      const sc = hideBtn.getAttribute("data-md-hide-sector");
      apiMutate(`/api/dashboard/themes/${encodeURIComponent(sc)}/hide?sort=${encodeURIComponent(state.sort)}`, "POST")
        .catch((err) => showNotice(`섹터 숨기기 오류: ${err.message}`, "error"));
      return;
    }
    const editBtn = e.target.closest("[data-md-edit-sector]");
    if (editBtn) {
      e.stopPropagation();
      state.editingSectorCode = editBtn.getAttribute("data-md-edit-sector");
      renderGrid({ focusEditInput: true });
      return;
    }
    const resetBtn = e.target.closest("[data-md-reset-sector]");
    if (resetBtn) {
      e.stopPropagation();
      const sc = resetBtn.getAttribute("data-md-reset-sector");
      state.editingSectorCode = null;
      apiMutate(`/api/dashboard/themes/${encodeURIComponent(sc)}/rename?sort=${encodeURIComponent(state.sort)}`, "DELETE")
        .catch((err) => showNotice(`이름 복원 오류: ${err.message}`, "error"));
      return;
    }
    if (e.target.closest("[data-md-cancel-rename]")) {
      e.stopPropagation();
      state.editingSectorCode = null;
      renderGrid();
      return;
    }
    if (e.target.closest(".md-rename-form")) return;
    const header = e.target.closest("[data-md-open-sector]");
    if (header) openModal(header.getAttribute("data-md-open-sector"));
  });

  // [⋯ 마켓 관리] 드롭다운 토글 & 메뉴 내 신규주 체크
  function closeManageMenu() {
    els.manageMenuPopover?.classList.add("hidden");
    els.manageMenuBtn?.setAttribute("aria-expanded", "false");
  }

  els.manageMenuBtn?.addEventListener("click", (e) => {
    e.stopPropagation();
    const isNowHidden = els.manageMenuPopover?.classList.toggle("hidden");
    els.manageMenuBtn.setAttribute("aria-expanded", isNowHidden ? "false" : "true");
  });

  els.manageMenuPopover?.addEventListener("click", () => {
    closeManageMenu();
  });

  document.addEventListener("click", (e) => {
    if (els.manageMenuPopover && !els.manageMenuPopover.classList.contains("hidden")) {
      if (!e.target.closest("#mdManageWrap")) {
        closeManageMenu();
      }
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closeManageMenu();
      if (state.searchQuery || (els.searchDropdown && !els.searchDropdown.classList.contains("hidden"))) {
        clearGlobalSearch();
      }
    }
  });

  // ===== 통합 검색창 (전체 상장 종목 자동완성 드롭다운 + 섹터 카드 실시간 필터링) =====
  function closeSearchDropdown() {
    els.searchDropdown?.classList.add("hidden");
    state.searchActiveIdx = -1;
  }

  function clearGlobalSearch() {
    clearTimeout(state.searchTimer);
    state.searchQuery = "";
    state.searchResults = [];
    state.searchActiveIdx = -1;
    if (els.globalSearchInput) els.globalSearchInput.value = "";
    els.globalSearchClearBtn?.classList.add("hidden");
    closeSearchDropdown();
    renderGrid();
  }

  function renderSearchDropdown() {
    if (!els.searchDropdown) return;
    const q = String(state.searchQuery || "").trim();
    if (!q) {
      closeSearchDropdown();
      return;
    }
    const items = state.searchResults || [];
    if (!items.length) {
      els.searchDropdown.innerHTML = `<div class="md-search-empty">"${escapeHtml(q)}"에 해당하는 상장 종목이 없습니다.</div>`;
      els.searchDropdown.classList.remove("hidden");
      return;
    }

    const rowsHtml = items
      .map((item, idx) => {
        const code = String(item.code || "").toUpperCase();
        const name = item.name || code;
        const inJ = state.jzoneCodes.has(code) || Boolean(item.in_jzone);
        const inN = state.nzoneCodes.has(code) || Boolean(item.in_nzone);
        const mktHtml = item.market_name ? `<span class="md-search-item-mkt">${escapeHtml(item.market_name)}</span>` : "";
        const sectorHtml =
          Array.isArray(item.sectors) && item.sectors.length
            ? `<div class="md-search-sector-tags">${item.sectors
                .map((s) => `<span class="md-search-sector-tag">${escapeHtml(s)}</span>`)
                .join("")}</div>`
            : "";
        const activeCls = idx === state.searchActiveIdx ? " active" : "";
        const jBtn = inJ
          ? '<button type="button" class="md-search-act-btn jzone done" disabled>✓ J존</button>'
          : `<button type="button" class="md-search-act-btn jzone" data-sd-add-zone="J" data-sd-code="${escapeHtml(code)}" data-sd-name="${escapeHtml(name)}">+ J존</button>`;
        const nBtn = inN
          ? '<button type="button" class="md-search-act-btn nzone done" disabled>✓ N존</button>'
          : `<button type="button" class="md-search-act-btn nzone" data-sd-add-zone="N" data-sd-code="${escapeHtml(code)}" data-sd-name="${escapeHtml(name)}">+ N존</button>`;

        return `
          <div class="md-search-item${activeCls}" role="option" data-sd-open-code="${escapeHtml(code)}" data-sd-open-name="${escapeHtml(name)}" data-sd-idx="${idx}">
            <div class="md-search-item-main">
              <div class="md-search-item-title-row">
                <span class="md-search-item-name">${escapeHtml(name)}</span>
                <span class="md-search-item-code">${escapeHtml(code)}</span>
                ${mktHtml}
              </div>
              ${sectorHtml}
            </div>
            <div class="md-search-item-actions">
              <button type="button" class="md-search-act-btn chart" data-sd-chart-code="${escapeHtml(code)}" data-sd-chart-name="${escapeHtml(name)}">차트 보기</button>
              ${jBtn}
              ${nBtn}
            </div>
          </div>
        `;
      })
      .join("");

    els.searchDropdown.innerHTML = `
      <div class="md-search-dd-meta">
        <span>전체 상장 종목 검색 결과 (상위 ${items.length}건)</span>
        <span>Enter: 차트 · ESC: 닫기</span>
      </div>
      ${rowsHtml}
    `;
    els.searchDropdown.classList.remove("hidden");
  }

  async function fetchSearchAutocomplete(queryText) {
    const seq = ++state.searchReqSeq;
    try {
      const res = await fetch(`/api/search_stock?q=${encodeURIComponent(queryText)}&limit=10`, { cache: "no-store" });
      if (!res.ok) return;
      const data = await res.json();
      if (seq !== state.searchReqSeq) return;
      if (String(state.searchQuery || "").trim() !== queryText) return;
      state.searchResults = Array.isArray(data.items) ? data.items : [];
      state.searchActiveIdx = state.searchResults.length ? 0 : -1;
      renderSearchDropdown();
    } catch (_) {}
  }

  async function handleQuickAddZone(code, name, zone, btnEl) {
    if (!code) return;
    const origTxt = btnEl.textContent;
    btnEl.disabled = true;
    btnEl.textContent = "추가중...";
    try {
      const res = await fetch("/api/dashboard/add-to-jzone", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code, name, zone }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      if (zone === "N") state.nzoneCodes.add(String(code).toUpperCase());
      else state.jzoneCodes.add(String(code).toUpperCase());
      btnEl.textContent = zone === "N" ? "✓ N존" : "✓ J존";
      btnEl.classList.add("done");
      renderGrid();
      window.FzoneController?.refreshOverview?.();
      showNotice(`[${zone}존] '${name}(${code})' 관심목록에 추가했습니다.`, "success", 4500);
    } catch (err) {
      btnEl.disabled = false;
      btnEl.textContent = origTxt;
      showNotice(`${zone}존 추가 실패: ${err.message}`, "error", 5000);
    }
  }

  els.globalSearchInput?.addEventListener("input", () => {
    const val = els.globalSearchInput.value;
    const trimmed = val.trim();
    state.searchQuery = val;
    els.globalSearchClearBtn?.classList.toggle("hidden", !trimmed);
    renderGrid();

    clearTimeout(state.searchTimer);
    if (!trimmed) {
      state.searchResults = [];
      closeSearchDropdown();
      return;
    }
    state.searchTimer = setTimeout(() => fetchSearchAutocomplete(trimmed), 120);
  });

  els.globalSearchInput?.addEventListener("focus", () => {
    if (String(state.searchQuery || "").trim() && state.searchResults.length) {
      renderSearchDropdown();
    }
  });

  els.globalSearchInput?.addEventListener("keydown", (e) => {
    const open = els.searchDropdown && !els.searchDropdown.classList.contains("hidden");
    if (e.key === "Escape") {
      e.preventDefault();
      clearGlobalSearch();
      els.globalSearchInput.blur();
      return;
    }
    if (!open || !state.searchResults.length) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      state.searchActiveIdx = (state.searchActiveIdx + 1) % state.searchResults.length;
      renderSearchDropdown();
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      state.searchActiveIdx = (state.searchActiveIdx - 1 + state.searchResults.length) % state.searchResults.length;
      renderSearchDropdown();
    } else if (e.key === "Enter") {
      e.preventDefault();
      const target = state.searchResults[state.searchActiveIdx >= 0 ? state.searchActiveIdx : 0];
      if (target) {
        closeSearchDropdown();
        window.FzoneStockChartModal?.open?.(target.code, target.name);
      }
    }
  });

  els.globalSearchClearBtn?.addEventListener("click", () => {
    clearGlobalSearch();
    els.globalSearchInput?.focus();
  });

  els.searchDropdown?.addEventListener("click", (e) => {
    const addBtn = e.target.closest("[data-sd-add-zone]");
    if (addBtn) {
      e.stopPropagation();
      handleQuickAddZone(
        addBtn.getAttribute("data-sd-code"),
        addBtn.getAttribute("data-sd-name") || "",
        addBtn.getAttribute("data-sd-add-zone") || "J",
        addBtn
      );
      return;
    }
    const chartBtn = e.target.closest("[data-sd-chart-code]");
    if (chartBtn) {
      e.stopPropagation();
      const sc = chartBtn.getAttribute("data-sd-chart-code");
      const sn = chartBtn.getAttribute("data-sd-chart-name") || "";
      closeSearchDropdown();
      window.FzoneStockChartModal?.open?.(sc, sn);
      return;
    }
    const row = e.target.closest("[data-sd-open-code]");
    if (row) {
      const sc = row.getAttribute("data-sd-open-code");
      const sn = row.getAttribute("data-sd-open-name") || "";
      closeSearchDropdown();
      window.FzoneStockChartModal?.open?.(sc, sn);
    }
  });

  document.addEventListener("click", (e) => {
    if (els.searchDropdown && !els.searchDropdown.classList.contains("hidden")) {
      if (!e.target.closest("#mdGlobalSearchWrap")) {
        closeSearchDropdown();
      }
    }
  });

  els.menuIpoCheckBtn?.addEventListener("click", () => {
    apiMutate(`/api/dashboard/ipo/check?sort=${encodeURIComponent(state.sort)}`, "POST")
      .then((data) => {
        const r = data?.result || {};
        const added = Array.isArray(r.added) ? r.added : [];
        const found = Array.isArray(r.found) ? r.found : [];
        const srcLabel = r.source === "kiwoom_api" ? "키움 마스터" : r.source === "krx_kind" ? "KRX KIND" : "조회 실패";
        if (r.error) {
          showNotice(`신규주 조회 실패: ${r.error}`, "error", 6000);
        } else if (added.length > 0) {
          const names = added.map((a) => `${a.name}(${a.code})`).join(", ");
          showNotice(`🆕 오늘 신규상장주 ${added.length}종목 추가 완료: ${names} (${srcLabel})`, "success", 6000);
        } else if (found.length > 0) {
          const names = found.map((a) => `${a.name}(${a.code})`).join(", ");
          showNotice(`오늘 신규상장주(${names})는 이미 '신규주' 카드에 등록되어 있습니다. (${srcLabel})`, "info", 5000);
        } else {
          showNotice(`오늘(${r.target_date || ""}) 일반 신규상장 종목이 없습니다. (${srcLabel} 기준)`, "info", 4500);
        }
      })
      .catch((err) => showNotice(`신규주 체크 오류: ${err.message}`, "error", 5000));
  });

  els.grid.addEventListener("submit", (e) => {
    const form = e.target.closest("[data-md-rename-form]");
    if (!form) return;
    e.preventDefault();
    const sc = form.getAttribute("data-md-rename-form");
    const nextName = form.querySelector(".md-rename-input")?.value?.trim() || "";
    state.editingSectorCode = null;
    apiMutate(`/api/dashboard/themes/${encodeURIComponent(sc)}/rename?sort=${encodeURIComponent(state.sort)}`, "PUT", {
      custom_name: nextName,
    }).catch((err) => showNotice(`이름 변경 오류: ${err.message}`, "error"));
  });

  // 전체 종목 모달 이벤트
  els.modalCloseBtn.addEventListener("click", closeModal);
  els.modal.addEventListener("click", (e) => { if (e.target === els.modal) closeModal(); });
  els.modalResetNameBtn.addEventListener("click", () => {
    if (!state.openSectorCode) return;
    apiMutate(`/api/dashboard/themes/${encodeURIComponent(state.openSectorCode)}/rename?sort=${encodeURIComponent(state.sort)}`, "DELETE")
      .catch((err) => showNotice(`이름 복원 오류: ${err.message}`, "error"));
  });
  els.deleteCustomSectorBtn.addEventListener("click", async () => {
    const sec = state.sectors.find((s) => s.code === state.openSectorCode);
    if (!sec || !sec.is_custom_sector) return;
    if (!window.confirm(`'${sec.name}' 커스텀 섹터를 영구 삭제하시겠습니까?`)) return;
    try {
      await apiMutate(`/api/dashboard/custom-sectors/${encodeURIComponent(sec.code)}?sort=${encodeURIComponent(state.sort)}`, "DELETE");
      closeModal();
    } catch (err) {
      els.addStockFeedback.textContent = err.message;
      els.addStockFeedback.className = "inline-feedback error";
    }
  });
  els.addStockForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const q = els.addStockInput.value.trim();
    if (!q || !state.openSectorCode) return;
    els.addStockSubmitBtn.disabled = true;
    els.addStockSubmitBtn.textContent = "조회 중...";
    try {
      const data = await apiMutate(`/api/dashboard/themes/${encodeURIComponent(state.openSectorCode)}/stocks?sort=${encodeURIComponent(state.sort)}`, "POST", { query: q });
      els.addStockInput.value = "";
      els.addStockFeedback.textContent = `'${data.result?.added?.name || q}' 종목을 추가했습니다.`;
      els.addStockFeedback.className = "inline-feedback success";
    } catch (err) {
      els.addStockFeedback.textContent = err.message;
      els.addStockFeedback.className = "inline-feedback error";
    } finally {
      els.addStockSubmitBtn.disabled = false;
      els.addStockSubmitBtn.textContent = "+ 종목 추가";
    }
  });
  els.modalTableBody.addEventListener("click", async (e) => {
    const jzBtn = e.target.closest("[data-md-add-jzone]");
    if (jzBtn) {
      e.stopPropagation();
      handleAddToJzone(jzBtn.getAttribute("data-md-add-jzone"), jzBtn.getAttribute("data-md-add-name") || "", jzBtn);
      return;
    }
    const memoTrig = e.target.closest("[data-md-memo-trigger]");
    if (memoTrig) {
      e.stopPropagation();
      openStockMemoModal(memoTrig.getAttribute("data-md-memo-trigger"), memoTrig.getAttribute("data-md-memo-name") || "");
      return;
    }
    const chartBtn = e.target.closest("[data-md-open-chart]");
    if (chartBtn) {
      e.stopPropagation();
      hideMemoTooltip();
      const sc = chartBtn.getAttribute("data-md-open-chart");
      const sn = chartBtn.getAttribute("data-md-chart-name") || "";
      if (window.FzoneStockChartModal?.open) {
        window.FzoneStockChartModal.open(sc, sn);
      } else {
        openStockMemoModal(sc, sn);
      }
      return;
    }
    const memoBtn = e.target.closest("[data-md-memo-code]");
    if (memoBtn) {
      e.stopPropagation();
      openStockMemoModal(memoBtn.getAttribute("data-md-memo-code"), memoBtn.getAttribute("data-md-memo-name") || "");
      return;
    }
    const delBtn = e.target.closest("[data-md-remove-stock]");
    if (delBtn && state.openSectorCode) {
      delBtn.disabled = true;
      try {
        await apiMutate(
          `/api/dashboard/themes/${encodeURIComponent(state.openSectorCode)}/stocks/${encodeURIComponent(delBtn.getAttribute("data-md-remove-stock"))}?sort=${encodeURIComponent(state.sort)}`,
          "DELETE"
        );
      } catch (err) {
        els.addStockFeedback.textContent = err.message;
        els.addStockFeedback.className = "inline-feedback error";
      }
    }
  });
  els.modalExcludedList.addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-md-restore-stock]");
    if (!btn || !state.openSectorCode) return;
    btn.disabled = true;
    try {
      await apiMutate(
        `/api/dashboard/themes/${encodeURIComponent(state.openSectorCode)}/stocks/${encodeURIComponent(btn.getAttribute("data-md-restore-stock"))}/restore?sort=${encodeURIComponent(state.sort)}`,
        "POST"
      );
    } catch (err) {
      els.addStockFeedback.textContent = err.message;
      els.addStockFeedback.className = "inline-feedback error";
    }
  });

  // 숨긴 섹터 모달
  els.hiddenModalCloseBtn.addEventListener("click", closeHiddenModal);
  els.hiddenModal.addEventListener("click", (e) => { if (e.target === els.hiddenModal) closeHiddenModal(); });
  els.restoreAllBtn.addEventListener("click", () => {
    apiMutate(`/api/dashboard/themes/hidden/all?sort=${encodeURIComponent(state.sort)}`, "DELETE")
      .catch((err) => showNotice(`전체 복원 오류: ${err.message}`, "error"));
  });
  els.hiddenList.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-md-unhide-sector]");
    if (!btn) return;
    btn.disabled = true;
    apiMutate(`/api/dashboard/themes/${encodeURIComponent(btn.getAttribute("data-md-unhide-sector"))}/hide?sort=${encodeURIComponent(state.sort)}`, "DELETE")
      .catch((err) => showNotice(`복원 오류: ${err.message}`, "error"));
  });

  // 내 섹터 추가 모달
  els.createModalCloseBtn.addEventListener("click", closeCreateSectorModal);
  els.createModalCancelBtn.addEventListener("click", closeCreateSectorModal);
  els.createSectorModal.addEventListener("click", (e) => { if (e.target === els.createSectorModal) closeCreateSectorModal(); });
  els.createSectorForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = els.createSectorNameInput.value.trim();
    const tokens = els.createSectorStocksInput.value.split(/[,\n\r;]+/).map((s) => s.trim()).filter(Boolean);
    if (!name || !tokens.length) return;
    els.createSectorSubmitBtn.disabled = true;
    els.createSectorSubmitBtn.textContent = "조회 및 저장 중...";
    try {
      await apiMutate(`/api/dashboard/custom-sectors?sort=${encodeURIComponent(state.sort)}`, "POST", {
        name,
        stocks: tokens,
        pinned: Boolean(els.createSectorPinnedCheck.checked),
      });
      closeCreateSectorModal();
    } catch (err) {
      els.createSectorFeedback.textContent = err.message;
      els.createSectorFeedback.className = "inline-feedback error";
    } finally {
      els.createSectorSubmitBtn.disabled = false;
      els.createSectorSubmitBtn.textContent = "섹터 생성 및 저장";
    }
  });

  // 키움 테마 불러오기 모달
  els.kiwoomPickerCloseBtn.addEventListener("click", closeKiwoomPickerModal);
  els.kiwoomPickerModal.addEventListener("click", (e) => { if (e.target === els.kiwoomPickerModal) closeKiwoomPickerModal(); });
  els.kiwoomSearchInput.addEventListener("input", () => loadKiwoomThemes({ query: els.kiwoomSearchInput.value, remote: false }));
  els.kiwoomSearchForm.addEventListener("submit", (e) => {
    e.preventDefault();
    loadKiwoomThemes({ query: els.kiwoomSearchInput.value, remote: true });
  });
  els.kiwoomThemeList.addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-md-add-kiwoom]");
    if (!btn) return;
    btn.disabled = true;
    btn.textContent = "불러오는 중...";
    try {
      await apiMutate(`/api/dashboard/fixed-sectors?sort=${encodeURIComponent(state.sort)}`, "POST", {
        code: btn.getAttribute("data-md-add-kiwoom"),
        name: btn.getAttribute("data-md-add-kiwoom-name") || "",
      });
      els.kiwoomPickerFeedback.textContent = `'${btn.getAttribute("data-md-add-kiwoom-name")}' 테마를 내 섹터에 추가했습니다.`;
      els.kiwoomPickerFeedback.className = "inline-feedback success";
      loadKiwoomThemes({ query: els.kiwoomSearchInput.value, remote: false });
    } catch (err) {
      els.kiwoomPickerFeedback.textContent = err.message;
      els.kiwoomPickerFeedback.className = "inline-feedback error";
      btn.disabled = false;
      btn.textContent = "+ 불러오기";
    }
  });

  // 종목 메모 모달 + 단일 툴팁
  els.memoModalCloseBtn.addEventListener("click", closeStockMemoModal);
  els.memoCancelBtn.addEventListener("click", closeStockMemoModal);
  els.stockMemoModal.addEventListener("click", (e) => { if (e.target === els.stockMemoModal) closeStockMemoModal(); });
  els.stockMemoForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.memoModalStock) return;
    els.memoSaveBtn.disabled = true;
    try {
      await apiMutate(
        `/api/dashboard/stocks/${encodeURIComponent(state.memoModalStock.code)}/memo?sort=${encodeURIComponent(state.sort)}`,
        "PUT",
        { memo: els.stockMemoTextarea.value.trim(), name: state.memoModalStock.name }
      );
      closeStockMemoModal();
    } catch (err) {
      els.stockMemoFeedback.textContent = err.message;
      els.stockMemoFeedback.className = "inline-feedback error";
    } finally {
      els.memoSaveBtn.disabled = false;
    }
  });
  els.memoDeleteBtn.addEventListener("click", async () => {
    if (!state.memoModalStock) return;
    els.memoDeleteBtn.disabled = true;
    try {
      await apiMutate(
        `/api/dashboard/stocks/${encodeURIComponent(state.memoModalStock.code)}/memo?sort=${encodeURIComponent(state.sort)}`,
        "DELETE"
      );
      closeStockMemoModal();
    } catch (err) {
      els.stockMemoFeedback.textContent = err.message;
      els.stockMemoFeedback.className = "inline-feedback error";
    } finally {
      els.memoDeleteBtn.disabled = false;
    }
  });

  document.addEventListener("mouseover", (e) => {
    if (!state.active) return;
    const btn = e.target.closest("[data-md-memo-code]");
    if (btn && btn.classList.contains("has-memo")) {
      showMemoTooltip(btn, btn.getAttribute("data-md-memo-code"), btn.getAttribute("data-md-memo-name") || "");
    }
  });
  document.addEventListener("mouseout", (e) => {
    const btn = e.target.closest("[data-md-memo-code]");
    if (btn && !btn.contains(e.relatedTarget)) hideMemoTooltip();
  });
  window.addEventListener("scroll", hideMemoTooltip, true);

  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || !state.active) return;
    if (state.memoModalStock) closeStockMemoModal();
    else if (state.kiwoomPickerOpen) closeKiwoomPickerModal();
    else if (state.createModalOpen) closeCreateSectorModal();
    else if (state.hiddenModalOpen) closeHiddenModal();
    else if (state.openSectorCode) closeModal();
    else if (state.editingSectorCode) {
      state.editingSectorCode = null;
      renderGrid();
    }
  });

  // ===== 외부 연동 인터페이스 (app.js 및 market_extra.js에서 호출) =====
  let activeSubtab = "sectors";

  function applySectorsPollingState() {
    const sectorsLive = state.active && activeSubtab === "sectors";
    hideMemoTooltip();
    notifyTabActive(sectorsLive);

    clearInterval(state.backupTimer);
    clearTimeout(state.warmupTimer);

    if (sectorsLive) {
      if (!state.sectors.length) renderSkeletons(12);
      fetchDashboard();
      // 섹터 서브 탭이 활성 중일 때만 저빈도(20초) 백업 스냅샷 동기화 + 활성 하트비트 유지
      state.backupTimer = setInterval(() => {
        if (state.active && activeSubtab === "sectors" && !document.hidden) {
          fetchDashboard();
        }
      }, BACKUP_POLL_MS);
    }
  }

  function setActive(active) {
    const next = Boolean(active);
    if (state.active === next) return;
    state.active = next;
    applySectorsPollingState();
    window.FzoneMarketExtra?.onMainTabActiveChange?.(next, activeSubtab);
  }

  function setSubtab(subtab) {
    const valid = subtab === "rankings" || subtab === "overview" ? subtab : "sectors";
    if (activeSubtab === valid) return;
    activeSubtab = valid;
    applySectorsPollingState();
  }

  function syncJzoneCodes(codes, nCodes = null) {
    const nextJ = new Set((codes || []).map((c) => String(c).toUpperCase()));
    const nextN = nCodes !== null ? new Set((nCodes || []).map((c) => String(c).toUpperCase())) : state.nzoneCodes;
    const sameJ = nextJ.size === state.jzoneCodes.size && [...nextJ].every((c) => state.jzoneCodes.has(c));
    const sameN = nextN.size === state.nzoneCodes.size && [...nextN].every((c) => state.nzoneCodes.has(c));
    window.FzoneMarketExtra?.syncJzoneCodes?.(codes);
    if (sameJ && sameN) return;
    state.jzoneCodes = nextJ;
    state.nzoneCodes = nextN;
    for (const sec of state.sectors) {
      for (const item of sec.all_stocks || []) {
        const sc = String(item.code || "").toUpperCase();
        const inJ = nextJ.has(sc);
        const inN = nextN.has(sc);
        item.in_jzone = inJ;
        item.in_nzone = inN;
        const extraZ = Array.isArray(item.zones) ? item.zones.filter((z) => z !== "J존" && z !== "N존") : [];
        const rebuilt = [];
        if (inJ) rebuilt.push("J존");
        if (inN) rebuilt.push("N존");
        item.zones = [...rebuilt, ...extraZ];
      }
    }
    if (state.active && activeSubtab === "sectors" && !state.editingSectorCode) {
      renderGrid();
      if (state.openSectorCode) renderModalContent();
    }
  }

  window.FzoneDashboard = {
    setActive,
    setSubtab,
    onRealtimeTick,
    onRealtimeStatus: renderRealtimeBadge,
    syncJzoneCodes,
    openStockMemo: openStockMemoModal,
  };
})();
