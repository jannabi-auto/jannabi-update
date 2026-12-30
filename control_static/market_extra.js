(() => {
  const RANKING_POLL_MS = 8000;
  const OVERVIEW_POLL_MS = 15000;

  const MA_CONFIGS = [
    { period: 5, color: "#facc15" },
    { period: 10, color: "#f472b6" },
    { period: 20, color: "#22c55e" },
    { period: 60, color: "#a855f7" },
    { period: 120, color: "#94a3b8" },
  ];

  const state = {
    mainActive: false,
    subtab: "sectors", // "sectors" | "rankings" | "overview"
    jzoneCodes: new Set(),

    // 실시간 순위
    rkTab: "amount", // "amount" | "rise" | "fall"
    rkMarket: "all", // "all" | "kospi" | "kosdaq"
    rkSearch: "",
    rkItems: [],
    rkFetching: false,
    rkTimer: null,

    // 시장 종합
    moIndex: "kospi", // "kospi" | "kosdaq"
    moPeriod: "15m", // "5m" | "15m" | "30m" | "day" | "week" | "month"
    moMaEnabled: { 5: true, 10: true, 20: true, 60: true, 120: false },
    moSummary: null,
    moChartData: null,
    moFetching: false,
    moTimer: null,

    // Lightweight Charts 인스턴스
    lwChart: null,
    lwCandleSeries: null,
    lwVolumeSeries: null,
    lwMaSeries: {},
    lwResizeObserver: null,
  };

  const els = {
    subtabGroup: document.getElementById("mdSubtabGroup"),
    subpanelSectors: document.getElementById("mdSubpanelSectors"),
    subpanelRankings: document.getElementById("mdSubpanelRankings"),
    subpanelOverview: document.getElementById("mdSubpanelOverview"),

    // 실시간 순위
    rkTabGroup: document.getElementById("rkTabGroup"),
    rkMarketGroup: document.getElementById("rkMarketGroup"),
    rkSearchInput: document.getElementById("rkSearchInput"),
    rkCountText: document.getElementById("rkCountText"),
    rkUpdatedTime: document.getElementById("rkUpdatedTime"),
    rkRefreshBtn: document.getElementById("rkRefreshBtn"),
    rkNotice: document.getElementById("rkNotice"),
    rkTableBody: document.getElementById("rkTableBody"),

    // 시장 종합
    moUpdatedTime: document.getElementById("moUpdatedTime"),
    moRefreshBtn: document.getElementById("moRefreshBtn"),
    moInvestorTableBody: document.getElementById("moInvestorTableBody"),
    moDomesticTableBody: document.getElementById("moDomesticTableBody"),
    moOverseasGrid: document.getElementById("moOverseasGrid"),
    moIndexGroup: document.getElementById("moIndexGroup"),
    moChartPrice: document.getElementById("moChartPrice"),
    moChartDiff: document.getElementById("moChartDiff"),
    moChartRate: document.getElementById("moChartRate"),
    moPeriodGroup: document.getElementById("moPeriodGroup"),
    moMinPeriodSelect: document.getElementById("moMinPeriodSelect"),
    moMaGroup: document.getElementById("moMaGroup"),
    moChartLegend: document.getElementById("moChartLegend"),
    moChartContainer: document.getElementById("moChartContainer"),
  };

  if (!els.subtabGroup) return;

  function escapeHtml(text) {
    return String(text ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function rateClass(val) {
    const n = Number(val);
    if (Number.isNaN(n) || n === 0) return "val-flat";
    return n > 0 ? "val-up" : "val-down";
  }

  function fmtInt(val, { signed = false } = {}) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "-";
    const n = Math.round(Number(val));
    const prefix = signed && n > 0 ? "+" : "";
    return `${prefix}${n.toLocaleString("ko-KR")}`;
  }

  function fmtFloat(val, digits = 2, { signed = false } = {}) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "-";
    const n = Number(val);
    const prefix = signed && n > 0 ? "+" : "";
    return `${prefix}${n.toLocaleString("ko-KR", {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    })}`;
  }

  function fmtRate(val) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "-";
    const n = Number(val);
    return `${n > 0 ? "+" : ""}${n.toFixed(2)}%`;
  }

  function fmtMarketCap100B(val) {
    const n = Number(val) || 0;
    if (n <= 0) return "-";
    if (n >= 100) return Math.round(n).toLocaleString("ko-KR");
    return n.toFixed(1);
  }

  function fmtAmountEok(val) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "-";
    const n = Number(val);
    if (n <= 0) return "-";
    if (n >= 10000) return `${(n / 10000).toFixed(2)}조`;
    if (n >= 100) return `${Math.round(n).toLocaleString("ko-KR")}억`;
    if (n >= 1) return `${n.toFixed(1)}억`;
    return `${Math.round(n * 100)}백만`;
  }

  // ===== 일봉 미니 캔들스틱 SVG =====
  function renderMiniCandleSvg(openPx, highPx, lowPx, closePx) {
    const o = Number(openPx) || 0;
    const h = Number(highPx) || 0;
    const l = Number(lowPx) || 0;
    const c = Number(closePx) || 0;
    if (c <= 0 || h <= 0 || l <= 0) {
      return '<span class="val-flat">-</span>';
    }
    const maxP = Math.max(o, h, l, c);
    const minP = Math.min(o > 0 ? o : c, h, l, c);
    const span = maxP - minP;
    const color = c > o ? "#ff5b62" : c < o ? "#4c9aff" : "#9aa5b6";

    const W = 20;
    const H = 28;
    const padY = 2;
    const drawH = H - padY * 2;
    const toY = (px) => (span <= 0 ? H / 2 : padY + ((maxP - px) / span) * drawH);

    const yHigh = toY(maxP);
    const yLow = toY(minP);
    const yOpen = toY(o > 0 ? o : c);
    const yClose = toY(c);
    const bodyTop = Math.min(yOpen, yClose);
    const bodyH = Math.max(2, Math.abs(yClose - yOpen));
    const cx = W / 2;

    const tip = `시가 ${o.toLocaleString("ko-KR")} / 고가 ${h.toLocaleString("ko-KR")} / 저가 ${l.toLocaleString("ko-KR")} / 현재 ${c.toLocaleString("ko-KR")}`;
    return `
      <svg class="rk-candle-svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" aria-label="${escapeHtml(tip)}">
        <title>${escapeHtml(tip)}</title>
        <line x1="${cx}" y1="${yHigh.toFixed(1)}" x2="${cx}" y2="${yLow.toFixed(1)}" stroke="${color}" stroke-width="1.5" stroke-linecap="round" />
        <rect x="5" y="${bodyTop.toFixed(1)}" width="10" height="${bodyH.toFixed(1)}" rx="1" fill="${color}" />
      </svg>
    `;
  }

  // ===== 서브 탭 전환 & 폴링 격리 =====
  function stopAllTimers() {
    clearInterval(state.rkTimer);
    clearInterval(state.moTimer);
    state.rkTimer = null;
    state.moTimer = null;
  }

  function applySubtabVisibilityAndPolling() {
    els.subpanelSectors?.classList.toggle("hidden", state.subtab !== "sectors");
    els.subpanelRankings?.classList.toggle("hidden", state.subtab !== "rankings");
    els.subpanelOverview?.classList.toggle("hidden", state.subtab !== "overview");

    els.subtabGroup.querySelectorAll("[data-md-subtab]").forEach((btn) => {
      const on = btn.getAttribute("data-md-subtab") === state.subtab;
      btn.classList.toggle("active", on);
      btn.setAttribute("aria-selected", on ? "true" : "false");
    });

    stopAllTimers();
    if (!state.mainActive) return;

    if (state.subtab === "rankings") {
      fetchRankings({ force: false });
      state.rkTimer = setInterval(() => {
        if (state.mainActive && state.subtab === "rankings" && !document.hidden) {
          fetchRankings({ force: false });
        }
      }, RANKING_POLL_MS);
    } else if (state.subtab === "overview") {
      fetchOverviewAndChart({ force: false });
      // 패널이 hidden에서 보일 때 차트 너비 재계산
      requestAnimationFrame(() => resizeLwChart());
      state.moTimer = setInterval(() => {
        if (state.mainActive && state.subtab === "overview" && !document.hidden) {
          fetchOverviewAndChart({ force: false });
        }
      }, OVERVIEW_POLL_MS);
    }
  }

  function switchSubtab(nextSubtab) {
    const valid = nextSubtab === "rankings" || nextSubtab === "overview" ? nextSubtab : "sectors";
    if (state.subtab === valid) return;
    state.subtab = valid;
    window.FzoneDashboard?.setSubtab?.(valid);
    applySubtabVisibilityAndPolling();
  }

  // ===== 🏆 실시간 순위 =====
  function renderRankingsTable() {
    if (!els.rkTableBody) return;
    const kw = state.rkSearch.trim().toLowerCase();
    const filtered = kw
      ? state.rkItems.filter(
          (it) =>
            String(it.name || "").toLowerCase().includes(kw) ||
            String(it.code || "").toLowerCase().includes(kw)
        )
      : state.rkItems;

    if (els.rkCountText) els.rkCountText.textContent = String(filtered.length);

    if (!filtered.length) {
      els.rkTableBody.innerHTML =
        '<tr><td colspan="7" class="rk-empty-cell">표시할 순위 종목이 없습니다.</td></tr>';
      return;
    }

    els.rkTableBody.innerHTML = filtered
      .map((it) => {
        const code = String(it.code || "").toUpperCase();
        const name = it.name || code;
        const rCls = rateClass(it.change_rate);
        const isWatched = state.jzoneCodes.has(code) || Boolean(it.in_jzone);
        const nxtBadge = it.nxt_enable
          ? '<span class="rk-nxt-badge" title="NXT 대체거래소 거래 가능">NXT</span>'
          : "";
        const mktBadge = it.market ? `<span class="rk-mkt-tag">${escapeHtml(it.market)}</span>` : "";

        const prevRateHtml =
          it.prev_change_rate !== null && it.prev_change_rate !== undefined
            ? `<span class="rk-line-sub ${rateClass(it.prev_change_rate)}">${fmtRate(it.prev_change_rate)}</span>`
            : '<span class="rk-line-sub val-flat">-</span>';

        const preHtml =
          it.pre_amount_eok !== null && it.pre_amount_eok !== undefined && Number(it.pre_amount_eok) > 0
            ? `<span class="rk-pre-val" title="NXT 거래대금">${fmtAmountEok(it.pre_amount_eok)}</span>`
            : '<span class="rk-pre-empty">-</span>';

        const actionHtml = isWatched
          ? '<span class="md-jzone-watching" title="이미 잔나비 관심목록에서 감시 중입니다">감시중</span>'
          : `<button type="button" class="md-jzone-btn" data-rk-add-jzone="${escapeHtml(code)}" data-rk-add-name="${escapeHtml(name)}" title="오늘 확정일·당일 고가 기준으로 잔나비 관심목록에 즉시 추가">+ 잔나비</button>`;

        return `
          <tr>
            <td class="align-left">
              <div class="rk-stock-cell">
                <span class="rk-rank-num${it.rank <= 3 ? " top3" : ""}">${it.rank}</span>
                <div class="rk-stock-meta">
                  <div class="rk-stock-name-row">
                    <span class="rk-stock-name">${escapeHtml(name)}</span>
                    ${nxtBadge}
                  </div>
                  <div class="rk-stock-sub">
                    <span>${escapeHtml(code)}</span>
                    ${mktBadge}
                  </div>
                </div>
              </div>
            </td>
            <td><strong>${fmtMarketCap100B(it.market_cap_100b)}</strong></td>
            <td>
              <div class="rk-two-line">
                <span class="rk-line-top ${rCls}">${fmtInt(it.price)}</span>
                <span class="rk-line-sub ${rCls}">${fmtRate(it.change_rate)}</span>
              </div>
            </td>
            <td>
              <div class="rk-two-line">
                <span class="rk-line-top">${fmtInt(it.prev_close)}</span>
                ${prevRateHtml}
              </div>
            </td>
            <td>
              <div class="rk-two-line">
                ${preHtml}
                <span class="rk-total-val">${fmtAmountEok(it.total_amount_eok)}</span>
              </div>
            </td>
            <td class="align-center">${renderMiniCandleSvg(it.open_price, it.high_price, it.low_price, it.price)}</td>
            <td class="align-center">${actionHtml}</td>
          </tr>
        `;
      })
      .join("");
  }

  async function fetchRankings({ force = false } = {}) {
    if (state.rkFetching) return;
    state.rkFetching = true;
    if (force && els.rkRefreshBtn) els.rkRefreshBtn.disabled = true;
    try {
      const url = `/api/market/rankings?tab=${encodeURIComponent(state.rkTab)}&market=${encodeURIComponent(
        state.rkMarket
      )}&force=${force ? "true" : "false"}`;
      const res = await fetch(url, { cache: "no-store" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      state.rkItems = Array.isArray(data.items) ? data.items : [];
      if (els.rkUpdatedTime) els.rkUpdatedTime.textContent = data.updated_at || "--:--:--";
      if (data.error) {
        if (els.rkNotice) {
          els.rkNotice.textContent = `일부 시세 조회 지연: ${data.error}`;
          els.rkNotice.className = "md-notice error";
        }
      } else if (els.rkNotice) {
        els.rkNotice.classList.add("hidden");
      }
      renderRankingsTable();
    } catch (err) {
      if (els.rkNotice) {
        els.rkNotice.textContent = `실시간 순위 조회 오류: ${err.message}`;
        els.rkNotice.className = "md-notice error";
      }
    } finally {
      state.rkFetching = false;
      if (els.rkRefreshBtn) els.rkRefreshBtn.disabled = false;
    }
  }

  async function addRankingStockToJzone(code, name, btn) {
    if (!code) return;
    if (btn) {
      btn.disabled = true;
      btn.textContent = "추가중...";
    }
    try {
      const res = await fetch("/api/dashboard/add-to-jzone", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code, name }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      state.jzoneCodes.add(String(code).toUpperCase());
      if (Array.isArray(data.result?.jzone_codes)) {
        window.FzoneDashboard?.syncJzoneCodes?.(data.result.jzone_codes);
      }
      renderRankingsTable();
      window.FzoneController?.refreshOverview?.();
      window.FzoneController?.showNotice?.(
        `'${name}(${code})' 종목을 잔나비 관심목록에 추가했습니다.`,
        "success",
        4000
      );
    } catch (err) {
      if (els.rkNotice) {
        els.rkNotice.textContent = `잔나비 추가 실패: ${err.message}`;
        els.rkNotice.className = "md-notice error";
      }
      if (btn) {
        btn.disabled = false;
        btn.textContent = "+ 잔나비";
      }
    }
  }

  // ===== 📈 시장 종합 요약 렌더링 =====
  function renderMarketSummary(data) {
    if (!data) return;
    state.moSummary = data;
    if (els.moUpdatedTime) els.moUpdatedTime.textContent = data.updated_at || "--:--:--";

    // 1) 투자자별 매매동향
    const invRows = data.investor_flows?.rows || [];
    if (els.moInvestorTableBody && invRows.length) {
      const fmtFlowCell = (v) => {
        if (v === null || v === undefined) return '<td class="val-flat">-</td>';
        const n = Math.round(Number(v));
        const cls = n > 0 ? "val-up" : n < 0 ? "val-down" : "val-flat";
        return `<td class="${cls}">${n > 0 ? "+" : ""}${n.toLocaleString("ko-KR")}</td>`;
      };
      els.moInvestorTableBody.innerHTML = invRows
        .map(
          (r) => `
          <tr>
            <td class="align-left">${escapeHtml(r.label)}</td>
            ${fmtFlowCell(r.kospi)}
            ${fmtFlowCell(r.kosdaq)}
            ${fmtFlowCell(r.futures)}
          </tr>
        `
        )
        .join("");
    }

    // 2) 국내 지수 요약
    const domList = data.domestic_indices || [];
    if (els.moDomesticTableBody && domList.length) {
      els.moDomesticTableBody.innerHTML = domList
        .map((idx) => {
          const cls = rateClass(idx.change_rate);
          const arrow = Number(idx.change) > 0 ? "▲" : Number(idx.change) < 0 ? "▼" : "";
          const diffStr =
            idx.change !== null && idx.change !== undefined
              ? `${arrow} ${fmtFloat(Math.abs(Number(idx.change)), 2)}`
              : "-";
          return `
            <tr>
              <td class="align-left">${escapeHtml(idx.name)}</td>
              <td class="${cls}">${fmtFloat(idx.price, 2)}</td>
              <td class="${cls}">${diffStr}</td>
              <td class="${cls}">${fmtRate(idx.change_rate)}</td>
              <td>${fmtAmountEok(idx.trading_value_eok)}</td>
            </tr>
          `;
        })
        .join("");
    }

    // 3) 해외 지수 요약 바 (4칸)
    const ovList = data.overseas_indices || [];
    if (els.moOverseasGrid && ovList.length) {
      els.moOverseasGrid.innerHTML = ovList
        .map((ov) => {
          const cls = rateClass(ov.change_rate);
          return `
            <div class="mo-overseas-tile">
              <span class="mo-ov-name">${escapeHtml(ov.name)}</span>
              <strong class="mo-ov-rate ${cls}">${fmtRate(ov.change_rate)}</strong>
              <span class="mo-ov-price">${fmtFloat(ov.price, 2)}</span>
            </div>
          `;
        })
        .join("");
    }

    // 선택된 차트 지수 헤더 숫자도 동기화
    const selectedDom = domList.find((d) => d.key === state.moIndex);
    if (selectedDom) updateChartHeaderQuote(selectedDom);
  }

  function updateChartHeaderQuote(q) {
    if (!q) return;
    const cls = rateClass(q.change_rate);
    if (els.moChartPrice) {
      els.moChartPrice.textContent = fmtFloat(q.price, 2);
      els.moChartPrice.className = `mo-cq-price ${cls}`;
    }
    if (els.moChartDiff) {
      const arrow = Number(q.change) > 0 ? "▲ " : Number(q.change) < 0 ? "▼ " : "";
      els.moChartDiff.textContent =
        q.change !== null && q.change !== undefined ? `${arrow}${fmtFloat(Math.abs(Number(q.change)), 2)}` : "-";
      els.moChartDiff.className = `mo-cq-diff ${cls}`;
    }
    if (els.moChartRate) {
      els.moChartRate.textContent = fmtRate(q.change_rate);
      els.moChartRate.className = `mo-cq-rate ${cls}`;
    }
  }

  // ===== 📈 TradingView Lightweight Charts =====
  function computeSma(candles, period) {
    const out = [];
    let sum = 0;
    for (let i = 0; i < candles.length; i++) {
      sum += candles[i].close;
      if (i >= period) sum -= candles[i - period].close;
      if (i >= period - 1) {
        out.push({ time: candles[i].time, value: Number((sum / period).toFixed(2)) });
      }
    }
    return out;
  }

  function formatChartLegend(bar, maValues) {
    if (!bar) return "차트에 마우스를 올리면 시/고/저/종 및 거래량이 표시됩니다.";
    const cls = bar.close >= bar.open ? "val-up" : "val-down";
    const maHtml = MA_CONFIGS.filter((m) => state.moMaEnabled[m.period] && maValues && maValues[m.period] !== undefined)
      .map(
        (m) =>
          `<span style="color:${m.color}">MA${m.period} ${fmtFloat(maValues[m.period], 2)}</span>`
      )
      .join(" ");
    return `
      <span><strong>${escapeHtml(bar.label || String(bar.time))}</strong></span>
      <span>시 <strong class="${cls}">${fmtFloat(bar.open, 2)}</strong></span>
      <span>고 <strong class="val-up">${fmtFloat(bar.high, 2)}</strong></span>
      <span>저 <strong class="val-down">${fmtFloat(bar.low, 2)}</strong></span>
      <span>종 <strong class="${cls}">${fmtFloat(bar.close, 2)}</strong></span>
      <span>거래량 <strong>${fmtInt(bar.volume)}</strong></span>
      ${maHtml}
    `;
  }

  function ensureLwChart() {
    if (state.lwChart) return true;
    if (!els.moChartContainer || typeof window.LightweightCharts === "undefined") {
      if (els.moChartLegend) els.moChartLegend.textContent = "차트 라이브러리(Lightweight Charts) 로딩 대기 중...";
      return false;
    }

    const width = Math.max(320, els.moChartContainer.clientWidth || 720);
    const height = els.moChartContainer.clientHeight || 410;

    const chart = window.LightweightCharts.createChart(els.moChartContainer, {
      width,
      height,
      layout: {
        background: { type: "solid", color: "#0d121b" },
        textColor: "#9aa5b6",
        fontFamily: "Pretendard, -apple-system, sans-serif",
      },
      grid: {
        vertLines: { color: "rgba(255,255,255,0.04)" },
        horzLines: { color: "rgba(255,255,255,0.05)" },
      },
      crosshair: {
        mode: window.LightweightCharts.CrosshairMode.Normal,
      },
      rightPriceScale: {
        borderColor: "#1f2736",
        scaleMargins: { top: 0.12, bottom: 0.24 },
      },
      timeScale: {
        borderColor: "#1f2736",
        timeVisible: true,
        secondsVisible: false,
      },
    });

    const candleSeries = chart.addCandlestickSeries({
      upColor: "#ff5b62",
      downColor: "#4c9aff",
      borderUpColor: "#ff5b62",
      borderDownColor: "#4c9aff",
      wickUpColor: "#ff5b62",
      wickDownColor: "#4c9aff",
    });

    const volumeSeries = chart.addHistogramSeries({
      priceFormat: { type: "volume" },
      priceScaleId: "vol",
    });
    chart.priceScale("vol").applyOptions({
      scaleMargins: { top: 0.8, bottom: 0.0 },
    });

    const maSeriesMap = {};
    for (const cfg of MA_CONFIGS) {
      maSeriesMap[cfg.period] = chart.addLineSeries({
        color: cfg.color,
        lineWidth: 1.5,
        priceLineVisible: false,
        lastValueVisible: false,
        crosshairMarkerVisible: false,
        visible: Boolean(state.moMaEnabled[cfg.period]),
      });
    }

    chart.subscribeCrosshairMove((param) => {
      if (!els.moChartLegend || !state.moChartData?.candles?.length) return;
      const candles = state.moChartData.candles;
      if (!param || !param.time) {
        const lastBar = candles[candles.length - 1];
        els.moChartLegend.innerHTML = formatChartLegend(lastBar, getLastMaValues());
        return;
      }
      const cBar = candles.find((c) => c.time === param.time);
      if (!cBar) return;
      const maVals = {};
      for (const cfg of MA_CONFIGS) {
        const pt = param.seriesData?.get?.(maSeriesMap[cfg.period]);
        if (pt && pt.value !== undefined) maVals[cfg.period] = pt.value;
      }
      els.moChartLegend.innerHTML = formatChartLegend(cBar, maVals);
    });

    if (typeof ResizeObserver !== "undefined") {
      state.lwResizeObserver = new ResizeObserver(() => resizeLwChart());
      state.lwResizeObserver.observe(els.moChartContainer);
    }

    state.lwChart = chart;
    state.lwCandleSeries = candleSeries;
    state.lwVolumeSeries = volumeSeries;
    state.lwMaSeries = maSeriesMap;
    return true;
  }

  function resizeLwChart() {
    if (!state.lwChart || !els.moChartContainer) return;
    const w = els.moChartContainer.clientWidth;
    const h = els.moChartContainer.clientHeight || 410;
    if (w > 0 && h > 0) {
      state.lwChart.applyOptions({ width: w, height: h });
    }
  }

  function getLastMaValues() {
    const out = {};
    const candles = state.moChartData?.candles || [];
    if (!candles.length) return out;
    for (const cfg of MA_CONFIGS) {
      if (candles.length >= cfg.period) {
        let s = 0;
        for (let i = candles.length - cfg.period; i < candles.length; i++) s += candles[i].close;
        out[cfg.period] = Number((s / cfg.period).toFixed(2));
      }
    }
    return out;
  }

  function renderMarketChart(data) {
    state.moChartData = data;
    if (data?.summary) updateChartHeaderQuote(data.summary);

    const candles = Array.isArray(data?.candles) ? data.candles : [];
    if (!candles.length) {
      if (els.moChartLegend) {
        els.moChartLegend.textContent = data?.error
          ? `차트 조회 오류: ${data.error}`
          : "표시할 차트 데이터가 없습니다.";
      }
      return;
    }

    if (!ensureLwChart()) return;

    state.lwChart.applyOptions({
      timeScale: {
        timeVisible: Boolean(data.is_intraday),
        secondsVisible: false,
      },
    });

    state.lwCandleSeries.setData(
      candles.map((c) => ({
        time: c.time,
        open: c.open,
        high: c.high,
        low: c.low,
        close: c.close,
      }))
    );

    state.lwVolumeSeries.setData(
      candles.map((c) => ({
        time: c.time,
        value: c.volume,
        color: c.close >= c.open ? "rgba(255, 91, 98, 0.42)" : "rgba(76, 154, 255, 0.42)",
      }))
    );

    for (const cfg of MA_CONFIGS) {
      const ser = state.lwMaSeries[cfg.period];
      if (!ser) continue;
      ser.setData(computeSma(candles, cfg.period));
      ser.applyOptions({ visible: Boolean(state.moMaEnabled[cfg.period]) });
    }

    const total = candles.length;
    if (total > 90) {
      state.lwChart.timeScale().setVisibleLogicalRange({ from: total - 90, to: total + 3 });
    } else {
      state.lwChart.timeScale().fitContent();
    }

    if (els.moChartLegend) {
      els.moChartLegend.innerHTML = formatChartLegend(candles[candles.length - 1], getLastMaValues());
    }
    requestAnimationFrame(() => resizeLwChart());
  }

  async function fetchMarketSummary({ force = false } = {}) {
    const res = await fetch(`/api/market/summary?force=${force ? "true" : "false"}`, { cache: "no-store" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    renderMarketSummary(await res.json());
  }

  async function fetchMarketChart({ force = false } = {}) {
    const url = `/api/market/chart?index=${encodeURIComponent(state.moIndex)}&period=${encodeURIComponent(
      state.moPeriod
    )}&force=${force ? "true" : "false"}`;
    const res = await fetch(url, { cache: "no-store" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    renderMarketChart(await res.json());
  }

  async function fetchOverviewAndChart({ force = false } = {}) {
    if (state.moFetching) return;
    state.moFetching = true;
    if (force && els.moRefreshBtn) els.moRefreshBtn.disabled = true;
    try {
      await Promise.allSettled([fetchMarketSummary({ force }), fetchMarketChart({ force })]);
    } finally {
      state.moFetching = false;
      if (els.moRefreshBtn) els.moRefreshBtn.disabled = false;
    }
  }

  // ===== 이벤트 바인딩 =====
  els.subtabGroup.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-md-subtab]");
    if (!btn) return;
    switchSubtab(btn.getAttribute("data-md-subtab"));
  });

  // 실시간 순위 컨트롤
  els.rkTabGroup?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-rk-tab]");
    if (!btn) return;
    const next = btn.getAttribute("data-rk-tab");
    if (!next || next === state.rkTab) return;
    state.rkTab = next;
    els.rkTabGroup.querySelectorAll("[data-rk-tab]").forEach((b) => b.classList.toggle("active", b === btn));
    fetchRankings({ force: false });
  });

  els.rkMarketGroup?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-rk-market]");
    if (!btn) return;
    const next = btn.getAttribute("data-rk-market");
    if (!next || next === state.rkMarket) return;
    state.rkMarket = next;
    els.rkMarketGroup.querySelectorAll("[data-rk-market]").forEach((b) => b.classList.toggle("active", b === btn));
    fetchRankings({ force: false });
  });

  els.rkSearchInput?.addEventListener("input", () => {
    state.rkSearch = els.rkSearchInput.value || "";
    renderRankingsTable();
  });

  els.rkRefreshBtn?.addEventListener("click", () => fetchRankings({ force: true }));

  els.rkTableBody?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-rk-add-jzone]");
    if (!btn) return;
    addRankingStockToJzone(
      btn.getAttribute("data-rk-add-jzone"),
      btn.getAttribute("data-rk-add-name") || "",
      btn
    );
  });

  // 시장 종합 컨트롤
  els.moRefreshBtn?.addEventListener("click", () => fetchOverviewAndChart({ force: true }));

  els.moIndexGroup?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-mo-index]");
    if (!btn) return;
    const next = btn.getAttribute("data-mo-index");
    if (!next || next === state.moIndex) return;
    state.moIndex = next;
    els.moIndexGroup.querySelectorAll("[data-mo-index]").forEach((b) => b.classList.toggle("active", b === btn));
    const dom = state.moSummary?.domestic_indices?.find((d) => d.key === next);
    if (dom) updateChartHeaderQuote(dom);
    fetchMarketChart({ force: false });
  });

  function syncPeriodButtonsUi() {
    const isMin = state.moPeriod.endsWith("m");
    els.moMinPeriodSelect?.classList.toggle("active", isMin);
    els.moPeriodGroup?.querySelectorAll("[data-mo-period]").forEach((b) => {
      b.classList.toggle("active", !isMin && b.getAttribute("data-mo-period") === state.moPeriod);
    });
  }

  els.moMinPeriodSelect?.addEventListener("change", () => {
    state.moPeriod = els.moMinPeriodSelect.value || "15m";
    syncPeriodButtonsUi();
    fetchMarketChart({ force: false });
  });
  els.moMinPeriodSelect?.addEventListener("click", () => {
    if (!state.moPeriod.endsWith("m")) {
      state.moPeriod = els.moMinPeriodSelect.value || "15m";
      syncPeriodButtonsUi();
      fetchMarketChart({ force: false });
    }
  });

  els.moPeriodGroup?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-mo-period]");
    if (!btn) return;
    const next = btn.getAttribute("data-mo-period");
    if (!next || next === state.moPeriod) return;
    state.moPeriod = next;
    syncPeriodButtonsUi();
    fetchMarketChart({ force: false });
  });

  els.moMaGroup?.addEventListener("change", (e) => {
    const chk = e.target.closest("input[data-ma]");
    if (!chk) return;
    const p = Number(chk.getAttribute("data-ma"));
    if (!p) return;
    state.moMaEnabled[p] = Boolean(chk.checked);
    const ser = state.lwMaSeries[p];
    if (ser) ser.applyOptions({ visible: state.moMaEnabled[p] });
    if (state.moChartData?.candles?.length && els.moChartLegend) {
      const lastBar = state.moChartData.candles[state.moChartData.candles.length - 1];
      els.moChartLegend.innerHTML = formatChartLegend(lastBar, getLastMaValues());
    }
  });

  // ===== 외부 연동 인터페이스 (dashboard.js에서 호출) =====
  window.FzoneMarketExtra = {
    onMainTabActiveChange(isMainActive) {
      state.mainActive = Boolean(isMainActive);
      applySubtabVisibilityAndPolling();
    },
    syncJzoneCodes(codes) {
      state.jzoneCodes = new Set((codes || []).map((c) => String(c).toUpperCase()));
      if (state.mainActive && state.subtab === "rankings") {
        renderRankingsTable();
      }
    },
  };
})();
