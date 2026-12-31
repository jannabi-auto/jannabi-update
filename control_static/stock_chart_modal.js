(() => {
  const THEME_STORAGE_KEY = "jannabi_chart_theme";

  const MA_CONFIGS = [
    { period: 5, lightColor: "#D97706", darkColor: "#facc15" },
    { period: 10, lightColor: "#DB2777", darkColor: "#f472b6" },
    { period: 20, lightColor: "#16A34A", darkColor: "#22c55e" },
    { period: 60, lightColor: "#9333EA", darkColor: "#a855f7" },
    { period: 120, lightColor: "#64748B", darkColor: "#94a3b8" },
  ];

  const COLORS = {
    candleUp: "#E53935",
    candleDown: "#1E64F0",
    volUp: "rgba(229, 57, 53, 0.36)",
    volDown: "rgba(30, 100, 240, 0.36)",
    currentPrice: "#E53935",
    zone1: "#2E9E5B", // J1 / N1 녹색
    zone2: "#8B5CF6", // J2 / N2 보라
    zone3N: "#F97316", // N3 주황
    stopLoss: "#2196F3", // J3 / N4 파랑
    buyBandFill: "rgba(168, 85, 247, 0.18)",
  };

  function loadSavedTheme() {
    try {
      const saved = window.localStorage?.getItem(THEME_STORAGE_KEY);
      return saved === "dark" ? "dark" : "light";
    } catch (_) {
      return "light";
    }
  }

  function saveTheme(theme) {
    try {
      window.localStorage?.setItem(THEME_STORAGE_KEY, theme);
    } catch (_) {}
  }

  function getMaColor(cfg, theme) {
    return theme === "dark" ? cfg.darkColor : cfg.lightColor;
  }

  // ===== Lightweight Charts v4.2 Series Primitive: 매수 구간 음영 + 우측 Y축 컬러 배지 =====
  class ZoneOverlayPrimitive {
    constructor() {
      this._series = null;
      this._requestUpdate = null;
      this._bandTop = 0;
      this._bandBottom = 0;
      this._bandColor = COLORS.buyBandFill;
      this._axisBadges = [];
    }

    attached(param) {
      this._series = param.series;
      this._requestUpdate = param.requestUpdate;
    }

    detached() {
      this._series = null;
      this._requestUpdate = null;
    }

    updateAllViews() {}

    setOverlay({ bandTop = 0, bandBottom = 0, bandColor = COLORS.buyBandFill, badges = [] }) {
      this._bandTop = Number(bandTop) || 0;
      this._bandBottom = Number(bandBottom) || 0;
      this._bandColor = bandColor || COLORS.buyBandFill;
      this._axisBadges = Array.isArray(badges) ? badges : [];
      if (this._requestUpdate) {
        try {
          this._requestUpdate();
        } catch (_) {}
      }
    }

    clear() {
      this.setOverlay({ bandTop: 0, bandBottom: 0, badges: [] });
    }

    paneViews() {
      const self = this;
      return [
        {
          zOrder() {
            return "bottom";
          },
          renderer() {
            return {
              draw(target) {
                if (!self._series || self._bandTop <= 0 || self._bandBottom <= 0) return;
                const y1 = self._series.priceToCoordinate(self._bandTop);
                const y2 = self._series.priceToCoordinate(self._bandBottom);
                if (y1 === null || y2 === null) return;
                target.useMediaCoordinateSpace((scope) => {
                  const ctx = scope.context;
                  const topY = Math.min(y1, y2);
                  const h = Math.abs(y2 - y1);
                  if (h < 0.5) return;
                  ctx.save();
                  ctx.fillStyle = self._bandColor;
                  ctx.fillRect(0, topY, scope.mediaSize.width, h);
                  ctx.restore();
                });
              },
            };
          },
        },
      ];
    }

    priceAxisViews() {
      const self = this;
      return this._axisBadges.map((item) => ({
        coordinate() {
          if (!self._series || !item.price || item.price <= 0) return -10000;
          const y = self._series.priceToCoordinate(Number(item.price));
          return y === null ? -10000 : y;
        },
        text() {
          return item.text || "";
        },
        textColor() {
          return item.textColor || "#FFFFFF";
        },
        backColor() {
          return item.backColor || COLORS.currentPrice;
        },
        visible() {
          return Boolean(self._series && item.price && item.price > 0);
        },
        tickVisible() {
          return false;
        },
      }));
    }
  }

  const state = {
    open: false,
    code: "",
    name: "",
    zone: "auto", // "auto" | "J" | "N"
    interval: "day", // "day" | "15m" | "5m"
    theme: loadSavedTheme(), // "light" (기본) | "dark"
    volumeVisible: false, // 기본값 OFF
    maEnabled: { 5: true, 10: true, 20: true, 60: true, 120: false },
    chartData: null,
    currentPrice: 0,
    reqSeq: 0,

    lwChart: null,
    lwCandleSeries: null,
    lwVolumeSeries: null,
    lwMaSeries: {},
    lwPriceLines: [],
    lwZonePrimitive: null,
    lwResizeObserver: null,
  };

  const els = {
    modal: document.getElementById("stockChartModal"),
    panel: document.querySelector("#stockChartModal .sc-modal-panel"),
    title: document.getElementById("scModalTitle"),
    code: document.getElementById("scModalCode"),
    exchangeTag: document.getElementById("scExchangeTag"),
    addJzoneBtn: document.getElementById("scAddJzoneBtn"),
    jzoneWatchingBadge: document.getElementById("scJzoneWatchingBadge"),
    addNzoneBtn: document.getElementById("scAddNzoneBtn"),
    nzoneWatchingBadge: document.getElementById("scNzoneWatchingBadge"),
    openMemoBtn: document.getElementById("scOpenMemoBtn"),
    price: document.getElementById("scModalPrice"),
    rate: document.getElementById("scModalRate"),
    updated: document.getElementById("scModalUpdated"),
    intervalGroup: document.getElementById("scIntervalGroup"),
    maGroup: document.getElementById("scMaGroup"),
    volumeToggle: document.getElementById("scVolumeToggle"),
    themeToggleBtn: document.getElementById("scThemeToggleBtn"),
    refreshBtn: document.getElementById("scRefreshBtn"),
    closeBtn: document.getElementById("scModalCloseBtn"),
    jzoneBar: document.getElementById("scJzoneBar"),
    errorBanner: document.getElementById("scErrorBanner"),
    legend: document.getElementById("scChartLegend"),
    container: document.getElementById("scChartContainer"),
  };

  if (!els.modal || !els.container) return;

  function escapeHtml(text) {
    return String(text ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function fmtWon(val) {
    const n = Math.round(Number(val) || 0);
    return n > 0 ? `${n.toLocaleString("ko-KR")}원` : "-";
  }

  function fmtInt(val) {
    const n = Math.round(Number(val) || 0);
    return n.toLocaleString("ko-KR");
  }

  function fmtRate(val) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "-";
    const n = Number(val);
    return `${n > 0 ? "+" : ""}${n.toFixed(2)}%`;
  }

  function rateClass(val) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "val-flat";
    const n = Number(val);
    return n > 0 ? "val-up" : n < 0 ? "val-down" : "val-flat";
  }

  function computeSma(candles, period) {
    const out = [];
    let sum = 0;
    for (let i = 0; i < candles.length; i++) {
      sum += candles[i].close;
      if (i >= period) sum -= candles[i - period].close;
      if (i >= period - 1) {
        out.push({ time: candles[i].time, value: Math.round(sum / period) });
      }
    }
    return out;
  }

  function getLastMaValues() {
    const out = {};
    const candles = state.chartData?.candles || [];
    if (!candles.length) return out;
    for (const cfg of MA_CONFIGS) {
      if (candles.length >= cfg.period) {
        let s = 0;
        for (let i = candles.length - cfg.period; i < candles.length; i++) s += candles[i].close;
        out[cfg.period] = Math.round(s / cfg.period);
      }
    }
    return out;
  }

  function formatLegend(bar, maVals) {
    if (!bar) return "차트에 마우스를 올리면 시가·고가·저가·종가·거래량이 표시됩니다.";
    const cls = bar.close >= bar.open ? "val-up" : "val-down";
    const maHtml = MA_CONFIGS.filter((m) => state.maEnabled[m.period] && maVals && maVals[m.period] !== undefined)
      .map((m) => `<span style="color:${getMaColor(m, state.theme)}">MA${m.period} ${fmtInt(maVals[m.period])}</span>`)
      .join(" ");
    return `
      <span><strong>${escapeHtml(bar.label || String(bar.time))}</strong></span>
      <span>시 <strong class="${cls}">${fmtInt(bar.open)}</strong></span>
      <span>고 <strong class="val-up">${fmtInt(bar.high)}</strong></span>
      <span>저 <strong class="val-down">${fmtInt(bar.low)}</strong></span>
      <span>종 <strong class="${cls}">${fmtInt(bar.close)}</strong></span>
      <span>거래량 <strong>${fmtInt(bar.volume)}주</strong></span>
      ${maHtml}
    `;
  }

  function getChartThemeOptions(theme) {
    if (theme === "dark") {
      return {
        layout: {
          background: { type: "solid", color: "#0d121b" },
          textColor: "#9aa5b6",
          fontFamily: "Pretendard, -apple-system, sans-serif",
          fontSize: 11,
        },
        grid: {
          vertLines: { color: "rgba(255,255,255,0.05)" },
          horzLines: { color: "rgba(255,255,255,0.06)" },
        },
        crosshair: {
          vertLine: { color: "#64748b", labelBackgroundColor: "#334155" },
          horzLine: { color: "#64748b", labelBackgroundColor: "#334155" },
        },
        rightPriceScale: {
          borderColor: "#1f2736",
          minimumWidth: 118,
        },
        timeScale: {
          borderColor: "#1f2736",
        },
      };
    }
    return {
      layout: {
        background: { type: "solid", color: "#FFFFFF" },
        textColor: "#475569",
        fontFamily: "Pretendard, -apple-system, sans-serif",
        fontSize: 11,
      },
      grid: {
        vertLines: { color: "#EFEFEF" },
        horzLines: { color: "#EFEFEF" },
      },
      crosshair: {
        vertLine: { color: "#94A3B8", labelBackgroundColor: "#334155" },
        horzLine: { color: "#94A3B8", labelBackgroundColor: "#334155" },
      },
      rightPriceScale: {
        borderColor: "#E2E8F0",
        minimumWidth: 118,
      },
      timeScale: {
        borderColor: "#E2E8F0",
      },
    };
  }

  function applyThemeUI() {
    const isLight = state.theme !== "dark";
    if (els.panel) {
      els.panel.classList.toggle("sc-theme-light", isLight);
      els.panel.classList.toggle("sc-theme-dark", !isLight);
    }
    if (els.themeToggleBtn) {
      els.themeToggleBtn.textContent = isLight ? "☀️ 화이트" : "🌙 다크";
      els.themeToggleBtn.title = isLight ? "클릭하여 다크 차트로 전환" : "클릭하여 화이트 차트로 전환";
      els.themeToggleBtn.setAttribute("aria-pressed", String(!isLight));
    }
    // 이평선 도트 색상도 밝기에 맞춰 가독성 동기화
    els.maGroup?.querySelectorAll(".sc-ma-check").forEach((lbl) => {
      const inp = lbl.querySelector("input[data-sc-ma]");
      const dot = lbl.querySelector(".sc-ma-dot");
      if (!inp || !dot) return;
      const p = Number(inp.getAttribute("data-sc-ma"));
      const cfg = MA_CONFIGS.find((m) => m.period === p);
      if (cfg) dot.style.background = getMaColor(cfg, state.theme);
    });

    if (state.lwChart) {
      state.lwChart.applyOptions(getChartThemeOptions(state.theme));
      for (const cfg of MA_CONFIGS) {
        state.lwMaSeries[cfg.period]?.applyOptions({ color: getMaColor(cfg, state.theme) });
      }
      if (state.chartData?.candles?.length && els.legend) {
        els.legend.innerHTML = formatLegend(
          state.chartData.candles[state.chartData.candles.length - 1],
          getLastMaValues()
        );
      }
    }
  }

  function applyVolumeVisibility() {
    if (els.volumeToggle) {
      els.volumeToggle.checked = Boolean(state.volumeVisible);
    }
    if (!state.lwChart || !state.lwVolumeSeries) return;
    state.lwVolumeSeries.applyOptions({ visible: Boolean(state.volumeVisible) });
    state.lwChart.applyOptions({
      rightPriceScale: {
        scaleMargins: state.volumeVisible
          ? { top: 0.08, bottom: 0.24 }
          : { top: 0.08, bottom: 0.08 },
      },
    });
  }

  function clearPriceLines() {
    if (state.lwCandleSeries && state.lwPriceLines.length) {
      for (const pl of state.lwPriceLines) {
        try {
          state.lwCandleSeries.removePriceLine(pl);
        } catch (_) {}
      }
    }
    state.lwPriceLines = [];
    if (state.lwZonePrimitive) {
      state.lwZonePrimitive.clear();
    }
  }

  function ensureChart() {
    if (state.lwChart) return true;
    if (typeof window.LightweightCharts === "undefined") {
      if (els.errorBanner) {
        els.errorBanner.textContent = "차트 라이브러리(Lightweight Charts)를 불러오지 못했습니다. 네트워크 연결을 확인해 주세요.";
        els.errorBanner.classList.remove("hidden");
      }
      return false;
    }

    const width = Math.max(320, els.container.clientWidth || 880);
    const height = els.container.clientHeight || 500;
    const themeOpts = getChartThemeOptions(state.theme);

    const chart = window.LightweightCharts.createChart(els.container, {
      width,
      height,
      ...themeOpts,
      crosshair: {
        mode: window.LightweightCharts.CrosshairMode.Normal,
        ...themeOpts.crosshair,
      },
      rightPriceScale: {
        ...themeOpts.rightPriceScale,
        scaleMargins: state.volumeVisible
          ? { top: 0.08, bottom: 0.24 }
          : { top: 0.08, bottom: 0.08 },
      },
      timeScale: {
        ...themeOpts.timeScale,
        timeVisible: true,
        secondsVisible: false,
      },
    });

    const candleSeries = chart.addCandlestickSeries({
      upColor: COLORS.candleUp,
      downColor: COLORS.candleDown,
      borderUpColor: COLORS.candleUp,
      borderDownColor: COLORS.candleDown,
      wickUpColor: COLORS.candleUp,
      wickDownColor: COLORS.candleDown,
      lastValueVisible: false,
      priceLineVisible: false,
      priceFormat: { type: "price", precision: 0, minMove: 1 },
    });

    const zonePrimitive = new ZoneOverlayPrimitive();
    if (typeof candleSeries.attachPrimitive === "function") {
      candleSeries.attachPrimitive(zonePrimitive);
    }

    const volumeSeries = chart.addHistogramSeries({
      priceFormat: { type: "volume" },
      priceScaleId: "vol",
      visible: Boolean(state.volumeVisible),
      lastValueVisible: false,
      priceLineVisible: false,
    });
    chart.priceScale("vol").applyOptions({
      scaleMargins: { top: 0.82, bottom: 0.0 },
    });

    const maSeriesMap = {};
    for (const cfg of MA_CONFIGS) {
      maSeriesMap[cfg.period] = chart.addLineSeries({
        color: getMaColor(cfg, state.theme),
        lineWidth: 1,
        priceLineVisible: false,
        lastValueVisible: false,
        crosshairMarkerVisible: false,
        visible: Boolean(state.maEnabled[cfg.period]),
      });
    }

    chart.subscribeCrosshairMove((param) => {
      if (!els.legend || !state.chartData?.candles?.length) return;
      const candles = state.chartData.candles;
      if (!param || !param.time) {
        els.legend.innerHTML = formatLegend(candles[candles.length - 1], getLastMaValues());
        return;
      }
      const bar = candles.find((c) => c.time === param.time);
      if (!bar) return;
      const maVals = {};
      for (const cfg of MA_CONFIGS) {
        const pt = param.seriesData?.get?.(maSeriesMap[cfg.period]);
        if (pt && pt.value !== undefined) maVals[cfg.period] = pt.value;
      }
      els.legend.innerHTML = formatLegend(bar, maVals);
    });

    if (typeof ResizeObserver !== "undefined") {
      state.lwResizeObserver = new ResizeObserver(() => resizeChart());
      state.lwResizeObserver.observe(els.container);
    }

    state.lwChart = chart;
    state.lwCandleSeries = candleSeries;
    state.lwVolumeSeries = volumeSeries;
    state.lwMaSeries = maSeriesMap;
    state.lwZonePrimitive = zonePrimitive;
    return true;
  }

  function resizeChart() {
    if (!state.lwChart || !els.container || !state.open) return;
    const w = els.container.clientWidth;
    const h = els.container.clientHeight || 500;
    if (w > 0 && h > 0) {
      state.lwChart.applyOptions({ width: w, height: h });
    }
  }

  function renderHeaderQuote(price, changeRate, exchange) {
    const rCls = rateClass(changeRate);
    if (els.price) {
      els.price.textContent = fmtWon(price);
      els.price.className = `sc-price ${rCls}`;
    }
    if (els.rate) {
      els.rate.textContent = fmtRate(changeRate);
      els.rate.className = `sc-rate ${rCls}`;
    }
    if (els.exchangeTag) {
      const ex = exchange || "KRX";
      els.exchangeTag.textContent = ex;
      els.exchangeTag.className = `ex-tag ${ex === "NXT" ? "nxt" : "krx"}`;
    }
  }

  function renderZonePriceLines(data) {
    clearPriceLines();
    if (!els.jzoneBar) return;

    const activeZone = String(data?.active_zone || state.zone || "J").toUpperCase();
    const nzone = data?.nzone || null;
    const jzone = data?.jzone || null;
    const useNzone = (activeZone === "N" && nzone) || (!jzone && nzone);

    const candles = Array.isArray(data?.candles) ? data.candles : [];
    const lastClose = candles.length ? Number(candles[candles.length - 1].close) || 0 : 0;
    const curPrice = Number(state.currentPrice || data?.current_price || lastClose) || 0;

    const chips = [];
    const axisBadges = [];
    let bandTop = 0;
    let bandBottom = 0;
    const hasPrimitive = Boolean(state.lwZonePrimitive && typeof state.lwCandleSeries?.attachPrimitive === "function");

    const LineStyle = window.LightweightCharts?.LineStyle || { Solid: 0, Dotted: 1, Dashed: 2 };
    const addLine = (price, color, lineWidth, lineStyle, badgeLabel) => {
      const px = Number(price) || 0;
      if (!state.lwCandleSeries || px <= 0) return;
      try {
        const pl = state.lwCandleSeries.createPriceLine({
          price: px,
          color,
          lineWidth,
          lineStyle,
          axisLabelVisible: !hasPrimitive,
          axisLabelColor: color,
          axisLabelTextColor: "#FFFFFF",
          title: "",
        });
        state.lwPriceLines.push(pl);
        if (hasPrimitive) {
          axisBadges.push({
            price: px,
            text: badgeLabel ? `${badgeLabel} ${fmtInt(px)}` : fmtInt(px),
            backColor: color,
            textColor: "#FFFFFF",
          });
        }
      } catch (_) {}
    };

    // 1) J존 또는 N존 타점선 (기준고점·내 평단가 선 및 하락률 % 문구 완전 제거)
    if (useNzone && nzone) {
      const n1 = Number(nzone.n1_price) || 0;
      const n2 = Number(nzone.n2_price) || 0;
      const n3 = Number(nzone.n3_price) || 0;
      const n4 = Number(nzone.n4_price) || 0;

      if (n1 > 0) {
        addLine(n1, COLORS.zone1, 1, LineStyle.Solid, "N1");
        chips.push(`<span class="sc-jchip t-green">N1 ${fmtWon(n1)}</span>`);
      }
      if (n2 > 0) {
        addLine(n2, COLORS.zone2, 1, LineStyle.Solid, "N2");
        chips.push(`<span class="sc-jchip t-purple">N2 ${fmtWon(n2)}</span>`);
      }
      if (n3 > 0) {
        addLine(n3, COLORS.zone3N, 1, LineStyle.Solid, "N3");
        chips.push(`<span class="sc-jchip t-orange">N3 ${fmtWon(n3)}</span>`);
      }
      if (n4 > 0) {
        addLine(n4, COLORS.stopLoss, 1, LineStyle.Solid, "N4 손절");
        chips.push(`<span class="sc-jchip t-blue">N4 손절 ${fmtWon(n4)}</span>`);
      }
      if (n1 > 0 && n3 > 0) {
        bandTop = n1;
        bandBottom = n3;
      }
    } else if (jzone) {
      const b1 = Number(jzone.b1_price) || 0;
      const b2 = Number(jzone.b2_price) || 0;
      const sl = Number(jzone.effective_stop_loss || jzone.b3_price) || 0;

      if (b1 > 0) {
        addLine(b1, COLORS.zone1, 1, LineStyle.Solid, "J1");
        chips.push(`<span class="sc-jchip t-green">J1 ${fmtWon(b1)}</span>`);
      }
      if (b2 > 0) {
        addLine(b2, COLORS.zone2, 1, LineStyle.Solid, "J2");
        chips.push(`<span class="sc-jchip t-purple">J2 ${fmtWon(b2)}</span>`);
      }
      if (sl > 0) {
        addLine(sl, COLORS.stopLoss, 1, LineStyle.Solid, "J3 손절");
        chips.push(`<span class="sc-jchip t-blue">${jzone.sl_locked ? "🔒 " : ""}J3 손절 ${fmtWon(sl)}</span>`);
      }
      if (b1 > 0 && b2 > 0) {
        bandTop = b1;
        bandBottom = b2;
      }
    }

    // 2) 현재가 빨간 점선 (#E53935) + 우측 빨간 배지 (흰색 굵은 글씨)
    if (curPrice > 0) {
      addLine(curPrice, COLORS.currentPrice, 1, LineStyle.Dashed, "");
    }

    if (state.lwZonePrimitive) {
      state.lwZonePrimitive.setOverlay({
        bandTop,
        bandBottom,
        bandColor: COLORS.buyBandFill,
        badges: axisBadges,
      });
    }

    if (chips.length) {
      els.jzoneBar.innerHTML = chips.join("");
      els.jzoneBar.classList.remove("hidden");
    } else {
      els.jzoneBar.classList.add("hidden");
      els.jzoneBar.innerHTML = "";
    }
  }

  function renderJzoneActionState(inJzone, inNzone) {
    const watchingJ = Boolean(inJzone);
    const watchingN = Boolean(inNzone);
    if (els.addJzoneBtn) {
      els.addJzoneBtn.classList.toggle("hidden", watchingJ);
      els.addJzoneBtn.disabled = false;
      els.addJzoneBtn.textContent = "+ J존 추가";
    }
    if (els.jzoneWatchingBadge) {
      els.jzoneWatchingBadge.classList.toggle("hidden", !watchingJ);
    }
    if (els.addNzoneBtn) {
      els.addNzoneBtn.classList.toggle("hidden", watchingN);
      els.addNzoneBtn.disabled = false;
      els.addNzoneBtn.textContent = "+ N존 추가";
    }
    if (els.nzoneWatchingBadge) {
      els.nzoneWatchingBadge.classList.toggle("hidden", !watchingN);
    }
  }

  function renderChartPayload(data) {
    state.chartData = data;
    state.currentPrice = Number(data.current_price) || 0;
    if (data.name) state.name = data.name;
    if (data.name && els.title) els.title.textContent = data.name;
    if (data.code && els.code) els.code.textContent = data.code;
    renderHeaderQuote(data.current_price, data.change_rate, data.exchange);
    renderJzoneActionState(Boolean(data.jzone?.in_watchlist), Boolean(data.nzone?.in_watchlist));
    if (els.updated) {
      const cacheTag = data.cached ? " (캐시)" : "";
      els.updated.textContent = data.updated_at ? `갱신 ${data.updated_at}${cacheTag}` : "";
    }

    if (data.error) {
      els.errorBanner.textContent = `차트 조회 알림: ${data.error}`;
      els.errorBanner.classList.remove("hidden");
    } else {
      els.errorBanner.classList.add("hidden");
    }

    const candles = Array.isArray(data.candles) ? data.candles : [];
    if (!candles.length) {
      clearPriceLines();
      if (state.lwCandleSeries) state.lwCandleSeries.setData([]);
      if (state.lwVolumeSeries) state.lwVolumeSeries.setData([]);
      for (const cfg of MA_CONFIGS) state.lwMaSeries[cfg.period]?.setData([]);
      renderZonePriceLines(data);
      if (els.legend) {
        els.legend.textContent = data.error || "표시할 캔들 데이터가 없습니다.";
      }
      return;
    }

    if (!ensureChart()) return;
    applyThemeUI();
    applyVolumeVisibility();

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
        color: c.close >= c.open ? COLORS.volUp : COLORS.volDown,
      }))
    );

    for (const cfg of MA_CONFIGS) {
      const ser = state.lwMaSeries[cfg.period];
      if (!ser) continue;
      ser.setData(computeSma(candles, cfg.period));
      ser.applyOptions({
        color: getMaColor(cfg, state.theme),
        lineWidth: 1,
        visible: Boolean(state.maEnabled[cfg.period]),
      });
    }

    renderZonePriceLines(data);

    const total = candles.length;
    if (total > 95) {
      state.lwChart.timeScale().setVisibleLogicalRange({ from: total - 95, to: total + 4 });
    } else {
      state.lwChart.timeScale().fitContent();
    }

    if (els.legend) {
      els.legend.innerHTML = formatLegend(candles[candles.length - 1], getLastMaValues());
    }
    requestAnimationFrame(() => resizeChart());
  }

  async function loadChart({ force = false } = {}) {
    if (!state.code) return;
    const seq = ++state.reqSeq;
    if (els.refreshBtn) els.refreshBtn.disabled = true;
    if (els.legend) els.legend.textContent = "차트 데이터를 불러오는 중입니다...";
    if (els.errorBanner) els.errorBanner.classList.add("hidden");

    try {
      const url = `/api/stock_chart?code=${encodeURIComponent(state.code)}&interval=${encodeURIComponent(
        state.interval
      )}&zone=${encodeURIComponent(state.zone || "auto")}&force=${force ? "true" : "false"}`;
      const res = await fetch(url, { cache: "no-store" });
      const data = await res.json();
      if (seq !== state.reqSeq || !state.open) return;
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      renderChartPayload(data);
    } catch (err) {
      if (seq !== state.reqSeq || !state.open) return;
      if (els.errorBanner) {
        els.errorBanner.textContent = `차트 조회 오류: ${err.message}`;
        els.errorBanner.classList.remove("hidden");
      }
      if (els.legend) els.legend.textContent = "차트를 불러오지 못했습니다.";
    } finally {
      if (seq === state.reqSeq && els.refreshBtn) els.refreshBtn.disabled = false;
    }
  }

  function syncIntervalButtons() {
    els.intervalGroup?.querySelectorAll("[data-sc-interval]").forEach((btn) => {
      btn.classList.toggle("active", btn.getAttribute("data-sc-interval") === state.interval);
    });
  }

  function openModal(code, name = "", zone = "auto") {
    const cleanCode = String(code || "").trim().toUpperCase();
    if (!cleanCode) return;
    state.open = true;
    state.code = cleanCode;
    state.name = name || cleanCode;
    state.zone = zone || "auto";
    state.chartData = null;
    state.currentPrice = 0;

    if (els.title) els.title.textContent = state.name;
    if (els.code) els.code.textContent = cleanCode;
    if (els.price) {
      els.price.textContent = "-";
      els.price.className = "sc-price val-flat";
    }
    if (els.rate) {
      els.rate.textContent = "-";
      els.rate.className = "sc-rate val-flat";
    }
    if (els.updated) els.updated.textContent = "";
    if (els.jzoneBar) els.jzoneBar.classList.add("hidden");
    if (els.errorBanner) els.errorBanner.classList.add("hidden");
    if (els.addJzoneBtn) els.addJzoneBtn.classList.add("hidden");
    if (els.jzoneWatchingBadge) els.jzoneWatchingBadge.classList.add("hidden");
    if (els.addNzoneBtn) els.addNzoneBtn.classList.add("hidden");
    if (els.nzoneWatchingBadge) els.nzoneWatchingBadge.classList.add("hidden");

    applyThemeUI();
    applyVolumeVisibility();
    syncIntervalButtons();
    els.modal.classList.remove("hidden");
    requestAnimationFrame(() => resizeChart());
    loadChart({ force: false });
  }

  function closeModal() {
    state.open = false;
    els.modal.classList.add("hidden");
  }

  // ===== 이벤트 바인딩 =====
  els.closeBtn?.addEventListener("click", closeModal);
  els.modal.addEventListener("click", (e) => {
    if (e.target === els.modal) closeModal();
  });
  els.refreshBtn?.addEventListener("click", () => loadChart({ force: true }));

  els.themeToggleBtn?.addEventListener("click", () => {
    state.theme = state.theme === "dark" ? "light" : "dark";
    saveTheme(state.theme);
    applyThemeUI();
  });

  els.volumeToggle?.addEventListener("change", () => {
    state.volumeVisible = Boolean(els.volumeToggle.checked);
    applyVolumeVisibility();
  });

  els.openMemoBtn?.addEventListener("click", () => {
    if (!state.code) return;
    window.FzoneDashboard?.openStockMemo?.(state.code, state.name || state.code);
  });

  async function addCurrentStockToZone(zone) {
    if (!state.code) return;
    const isN = zone === "N";
    const btn = isN ? els.addNzoneBtn : els.addJzoneBtn;
    if (btn) {
      btn.disabled = true;
      btn.textContent = "추가중...";
    }
    try {
      const res = await fetch("/api/dashboard/add-to-jzone", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code: state.code, name: state.name || state.code, zone }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      state.zone = zone;
      const inJ = isN ? Boolean(state.chartData?.jzone?.in_watchlist) : true;
      const inN = isN ? true : Boolean(state.chartData?.nzone?.in_watchlist);
      renderJzoneActionState(inJ, inN);
      if (Array.isArray(data.result?.jzone_codes)) {
        window.FzoneDashboard?.syncJzoneCodes?.(data.result.jzone_codes, data.result.nzone_codes || null);
      }
      window.FzoneController?.refreshOverview?.();
      window.FzoneController?.showNotice?.(
        `'${state.name || state.code}(${state.code})' 종목을 ${zone}존 관심목록에 추가했습니다.`,
        "success",
        4000
      );
      loadChart({ force: false });
    } catch (err) {
      if (els.errorBanner) {
        els.errorBanner.textContent = `${zone}존 추가 실패: ${err.message}`;
        els.errorBanner.classList.remove("hidden");
      }
      if (btn) {
        btn.disabled = false;
        btn.textContent = isN ? "+ N존 추가" : "+ J존 추가";
      }
    }
  }

  els.addJzoneBtn?.addEventListener("click", () => addCurrentStockToZone("J"));
  els.addNzoneBtn?.addEventListener("click", () => addCurrentStockToZone("N"));

  els.intervalGroup?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-sc-interval]");
    if (!btn) return;
    const next = btn.getAttribute("data-sc-interval");
    if (!next || next === state.interval) return;
    state.interval = next;
    syncIntervalButtons();
    loadChart({ force: false });
  });

  els.maGroup?.addEventListener("change", (e) => {
    const chk = e.target.closest("input[data-sc-ma]");
    if (!chk) return;
    const p = Number(chk.getAttribute("data-sc-ma"));
    if (!p) return;
    state.maEnabled[p] = Boolean(chk.checked);
    const ser = state.lwMaSeries[p];
    if (ser) ser.applyOptions({ visible: state.maEnabled[p] });
    if (state.chartData?.candles?.length && els.legend) {
      els.legend.innerHTML = formatLegend(
        state.chartData.candles[state.chartData.candles.length - 1],
        getLastMaValues()
      );
    }
  });

  // 초기 테마/거래량 상태 동기화
  applyThemeUI();
  applyVolumeVisibility();

  // 관심종목 / 가상보유 / 실전보유 / 스캐너 표의 종목명 클릭 이벤트 위임
  document.addEventListener("click", (e) => {
    const trigger = e.target.closest("[data-chart-code]");
    if (!trigger) return;
    const code = trigger.getAttribute("data-chart-code");
    const name = trigger.getAttribute("data-chart-name") || trigger.textContent.trim();
    const zone = trigger.getAttribute("data-chart-zone") || "auto";
    if (code) openModal(code, name, zone);
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && state.open) {
      closeModal();
    }
  });

  window.FzoneStockChartModal = {
    open: openModal,
    close: closeModal,
    onRealtimeTick(tick) {
      if (!state.open || !tick || !tick.code) return;
      if (String(tick.code).toUpperCase() !== state.code) return;
      if (tick.current_price > 0) {
        state.currentPrice = Number(tick.current_price);
        renderHeaderQuote(tick.current_price, tick.change_rate, tick.exchange);
        if (state.chartData) {
          renderZonePriceLines(state.chartData);
        }
      }
    },
  };
})();
