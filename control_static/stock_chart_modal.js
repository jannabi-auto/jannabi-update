(() => {
  const MA_CONFIGS = [
    { period: 5, color: "#facc15" },
    { period: 10, color: "#f472b6" },
    { period: 20, color: "#22c55e" },
    { period: 60, color: "#a855f7" },
    { period: 120, color: "#94a3b8" },
  ];

  const state = {
    open: false,
    code: "",
    name: "",
    zone: "auto", // "auto" | "J" | "N"
    interval: "day", // "day" | "15m" | "5m"
    maEnabled: { 5: true, 10: true, 20: true, 60: true, 120: false },
    chartData: null,
    reqSeq: 0,

    lwChart: null,
    lwCandleSeries: null,
    lwVolumeSeries: null,
    lwMaSeries: {},
    lwPriceLines: [],
    lwResizeObserver: null,
  };

  const els = {
    modal: document.getElementById("stockChartModal"),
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
      .map((m) => `<span style="color:${m.color}">MA${m.period} ${fmtInt(maVals[m.period])}</span>`)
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

  function clearPriceLines() {
    if (!state.lwCandleSeries || !state.lwPriceLines.length) {
      state.lwPriceLines = [];
      return;
    }
    for (const pl of state.lwPriceLines) {
      try {
        state.lwCandleSeries.removePriceLine(pl);
      } catch (_) {}
    }
    state.lwPriceLines = [];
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
    const height = els.container.clientHeight || 460;

    const chart = window.LightweightCharts.createChart(els.container, {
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
      priceFormat: { type: "price", precision: 0, minMove: 1 },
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
    return true;
  }

  function resizeChart() {
    if (!state.lwChart || !els.container || !state.open) return;
    const w = els.container.clientWidth;
    const h = els.container.clientHeight || 460;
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

    const chips = [];
    const LineStyle = window.LightweightCharts?.LineStyle || { Solid: 0, Dotted: 1, Dashed: 2 };
    const addLine = (price, color, lineWidth, lineStyle, title) => {
      if (!state.lwCandleSeries || !price || price <= 0) return;
      try {
        const pl = state.lwCandleSeries.createPriceLine({
          price: Number(price),
          color,
          lineWidth,
          lineStyle,
          axisLabelVisible: true,
          title,
        });
        state.lwPriceLines.push(pl);
      } catch (_) {}
    };

    if (useNzone && nzone) {
      const refHigh = Number(nzone.ref_high) || 0;
      const n1 = Number(nzone.n1_price) || 0;
      const n2 = Number(nzone.n2_price) || 0;
      const n3 = Number(nzone.n3_price) || 0;
      const n4 = Number(nzone.n4_price) || 0;
      const holdQty = Number(nzone.holding_qty) || 0;
      const avgPx = Number(nzone.avg_price) || 0;

      if (refHigh > 0) {
        addLine(refHigh, "#fbbf24", 1, LineStyle.Dashed, "N존 고정고점");
        chips.push(`<span class="sc-jchip ref">🔒 고정고점 ${fmtWon(refHigh)}</span>`);
      }
      if (n1 > 0) {
        addLine(n1, "#a78bfa", 1, LineStyle.Dashed, "N1 (-3%)");
        chips.push(`<span class="sc-jchip n1">N1(-3%) ${fmtWon(n1)}</span>`);
      }
      if (n2 > 0) {
        addLine(n2, "#38bdf8", 1, LineStyle.Dashed, "N2 (-6%)");
        chips.push(`<span class="sc-jchip n2">N2(-6%) ${fmtWon(n2)}</span>`);
      }
      if (n3 > 0) {
        addLine(n3, "#60a5fa", 1, LineStyle.Dashed, "N3 (-9%)");
        chips.push(`<span class="sc-jchip n3">N3(-9%) ${fmtWon(n3)}</span>`);
      }
      if (n4 > 0) {
        addLine(n4, "#ff5b62", 2, LineStyle.Solid, "N4 (-12% 손절)");
        chips.push(`<span class="sc-jchip j3">N4손절 ${fmtWon(n4)}</span>`);
      }
      if (holdQty > 0 && avgPx > 0) {
        addLine(avgPx, "#22c55e", 2, LineStyle.Solid, `내 평단 (${holdQty}주)`);
        chips.push(`<span class="sc-jchip avg">내 평단가 ${fmtWon(avgPx)} (${fmtInt(holdQty)}주)</span>`);
      }
    } else if (jzone) {
      const refHigh = Number(jzone.ref_high) || 0;
      const b1 = Number(jzone.b1_price) || 0;
      const b2 = Number(jzone.b2_price) || 0;
      const sl = Number(jzone.effective_stop_loss || jzone.b3_price) || 0;
      const holdQty = Number(jzone.holding_qty) || 0;
      const avgPx = Number(jzone.avg_price) || 0;

      if (refHigh > 0) {
        addLine(refHigh, "#fbbf24", 1, LineStyle.Dashed, "기준고점");
        chips.push(`<span class="sc-jchip ref">기준고점 ${fmtWon(refHigh)}</span>`);
      }
      if (b1 > 0) {
        addLine(b1, "#38bdf8", 1, LineStyle.Dashed, "J1 (-9%)");
        chips.push(`<span class="sc-jchip j1">J1(-9%) ${fmtWon(b1)}</span>`);
      }
      if (b2 > 0) {
        addLine(b2, "#60a5fa", 1, LineStyle.Dashed, "J2 (-11%)");
        chips.push(`<span class="sc-jchip j2">J2(-11%) ${fmtWon(b2)}</span>`);
      }
      if (sl > 0) {
        const slTitle = jzone.sl_locked ? "🔒 J3 고정손절" : "J3 (-13% 손절)";
        addLine(sl, "#ff5b62", 2, LineStyle.Solid, slTitle);
        chips.push(`<span class="sc-jchip j3">${jzone.sl_locked ? "🔒 " : ""}J3손절 ${fmtWon(sl)}</span>`);
      }
      if (holdQty > 0 && avgPx > 0) {
        addLine(avgPx, "#22c55e", 2, LineStyle.Solid, `내 평단 (${holdQty}주)`);
        chips.push(`<span class="sc-jchip avg">내 평단가 ${fmtWon(avgPx)} (${fmtInt(holdQty)}주)</span>`);
      }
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
      ser.applyOptions({ visible: Boolean(state.maEnabled[cfg.period]) });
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
        renderHeaderQuote(tick.current_price, tick.change_rate, tick.exchange);
      }
    },
  };
})();
