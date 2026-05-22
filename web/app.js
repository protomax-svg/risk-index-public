"use strict";

const state = {
  symbol: "BTCUSDT",
  timeframe: "5m",
  limit: "1500",
  candles: [],
  byTime: new Map(),
  timeframes: ["5m", "15m", "1h"],
  loading: false,
  initialized: false,
};

const els = {
  symbol: document.getElementById("symbolSelect"),
  timeframe: document.getElementById("timeframeGroup"),
  limit: document.getElementById("limitSelect"),
  refresh: document.getElementById("refreshButton"),
  fit: document.getElementById("fitButton"),
  status: document.getElementById("statusText"),
  priceMeta: document.getElementById("priceMeta"),
  regimeMeta: document.getElementById("regimeMeta"),
  priceChart: document.getElementById("priceChart"),
  regimeChart: document.getElementById("regimeChart"),
};

const colors = {
  bg: "#161616",
  panel: "#101010",
  line: "#303030",
  softLine: "#252525",
  text: "#d9d9d9",
  muted: "#8f8f8f",
  green: "#35d48a",
  red: "#ff6464",
  yellow: "#d8d061",
  tertile: "#a96767",
  p90: "#ff7878",
};

function fmtPrice(value) {
  if (value == null || !Number.isFinite(value)) return "-";
  if (Math.abs(value) >= 1000) return value.toLocaleString(undefined, { maximumFractionDigits: 2 });
  if (Math.abs(value) >= 1) return value.toLocaleString(undefined, { maximumFractionDigits: 4 });
  return value.toLocaleString(undefined, { maximumFractionDigits: 8 });
}

function fmtRegime(value) {
  return value == null || !Number.isFinite(value) ? "-" : value.toFixed(3);
}

function fmtVolume(value) {
  if (value == null || !Number.isFinite(value)) return "-";
  if (Math.abs(value) >= 1_000_000) return `${(value / 1_000_000).toFixed(2)}M`;
  if (Math.abs(value) >= 1_000) return `${(value / 1_000).toFixed(2)}K`;
  return value.toLocaleString(undefined, { maximumFractionDigits: 2 });
}

function fmtTime(ms) {
  if (!ms) return "-";
  return new Date(ms).toISOString().replace("T", " ").slice(0, 16) + " UTC";
}

function chartTime(ms) {
  return Math.floor(ms / 1000);
}

async function api(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) {
    const text = await response.text();
    throw new Error(text || response.statusText);
  }
  return response.json();
}

function setStatus(text) {
  els.status.textContent = text;
}

function makeChart(container, options = {}) {
  return LightweightCharts.createChart(container, {
    autoSize: true,
    layout: {
      background: { type: "solid", color: colors.bg },
      textColor: colors.muted,
      fontFamily: "Inter, system-ui, sans-serif",
      fontSize: 11,
    },
    grid: {
      vertLines: { color: colors.softLine },
      horzLines: { color: colors.softLine },
    },
    rightPriceScale: {
      borderColor: colors.line,
      scaleMargins: { top: 0.08, bottom: 0.12 },
    },
    timeScale: {
      borderColor: colors.line,
      timeVisible: true,
      secondsVisible: false,
      rightOffset: 6,
      barSpacing: 7,
      minBarSpacing: 0.05,
    },
    crosshair: {
      mode: LightweightCharts.CrosshairMode.Normal,
      vertLine: { color: "#666", width: 1, style: LightweightCharts.LineStyle.Solid },
      horzLine: { color: "#666", width: 1, style: LightweightCharts.LineStyle.Dotted },
    },
    handleScroll: {
      mouseWheel: true,
      pressedMouseMove: true,
      horzTouchDrag: true,
      vertTouchDrag: false,
    },
    handleScale: {
      axisPressedMouseMove: true,
      mouseWheel: true,
      pinch: true,
    },
    localization: {
      priceFormatter: fmtPrice,
    },
    ...options,
  });
}

const priceChart = makeChart(els.priceChart);
const regimeChart = makeChart(els.regimeChart, {
  localization: {
    priceFormatter: (value) => Number(value).toFixed(3),
  },
  rightPriceScale: {
    borderColor: colors.line,
    scaleMargins: { top: 0.12, bottom: 0.18 },
  },
});

const riskSeries = priceChart.addHistogramSeries({
  priceScaleId: "risk",
  base: 0,
  lastValueVisible: false,
  priceLineVisible: false,
  priceFormat: { type: "custom", formatter: () => "" },
});
priceChart.priceScale("risk").applyOptions({
  visible: false,
  scaleMargins: { top: 0, bottom: 0 },
});

const candleSeries = priceChart.addCandlestickSeries({
  upColor: colors.green,
  downColor: colors.red,
  borderUpColor: colors.green,
  borderDownColor: colors.red,
  wickUpColor: colors.green,
  wickDownColor: colors.red,
  priceFormat: { type: "custom", formatter: fmtPrice },
});

const volumeSeries = priceChart.addHistogramSeries({
  priceScaleId: "",
  priceFormat: { type: "volume" },
  lastValueVisible: false,
  priceLineVisible: false,
});
volumeSeries.priceScale().applyOptions({
  scaleMargins: { top: 0.82, bottom: 0 },
});

const regimeSeries = regimeChart.addLineSeries({
  color: colors.yellow,
  lineWidth: 2,
  priceFormat: { type: "custom", formatter: (value) => Number(value).toFixed(3) },
});
const tertileSeries = regimeChart.addLineSeries({
  color: colors.tertile,
  lineWidth: 1,
  priceLineVisible: false,
  lastValueVisible: true,
  priceFormat: { type: "custom", formatter: (value) => Number(value).toFixed(3) },
});
const p90Series = regimeChart.addLineSeries({
  color: colors.p90,
  lineWidth: 1,
  priceLineVisible: false,
  lastValueVisible: true,
  priceFormat: { type: "custom", formatter: (value) => Number(value).toFixed(3) },
});

regimeSeries.createPriceLine({
  price: 0.35,
  color: "#444",
  lineWidth: 1,
  lineStyle: LightweightCharts.LineStyle.Dotted,
  axisLabelVisible: true,
  title: "0.35",
});
regimeSeries.createPriceLine({
  price: 0.65,
  color: "#555",
  lineWidth: 1,
  lineStyle: LightweightCharts.LineStyle.Dotted,
  axisLabelVisible: true,
  title: "0.65",
});

let syncingRange = false;
priceChart.timeScale().subscribeVisibleTimeRangeChange((range) => {
  if (syncingRange || range == null) return;
  syncingRange = true;
  regimeChart.timeScale().setVisibleRange(range);
  syncingRange = false;
});
regimeChart.timeScale().subscribeVisibleTimeRangeChange((range) => {
  if (syncingRange || range == null) return;
  syncingRange = true;
  priceChart.timeScale().setVisibleRange(range);
  syncingRange = false;
});

function buildTimeframes() {
  els.timeframe.textContent = "";
  state.timeframes.forEach((timeframe) => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = timeframe;
    button.dataset.timeframe = timeframe;
    button.className = timeframe === state.timeframe ? "active" : "";
    button.addEventListener("click", () => {
      state.timeframe = timeframe;
      buildTimeframes();
      loadData({ fit: true });
    });
    els.timeframe.appendChild(button);
  });
}

function populateSymbols(symbols) {
  els.symbol.textContent = "";
  symbols.forEach((symbol) => {
    const option = document.createElement("option");
    option.value = symbol;
    option.textContent = symbol;
    els.symbol.appendChild(option);
  });
  els.symbol.value = state.symbol;
}

function validNumber(value) {
  return typeof value === "number" && Number.isFinite(value);
}

function updateHeaderFromCandle(candle) {
  const count = state.lastPayload?.bounds?.count ?? state.candles.length;
  const displayed = state.lastPayload?.display?.mode === "all"
    ? "All"
    : (state.lastPayload?.display?.visibleCandles || state.candles.length).toLocaleString();
  if (!candle) {
    els.priceMeta.textContent = `${state.symbol} ${state.timeframe}`;
    els.regimeMeta.textContent = `DB rows ${count.toLocaleString()}`;
    return;
  }
  const zone = Number(candle.regime_zone) === 2 ? "P90" : Number(candle.regime_zone) === 1 ? "T66" : "clear";
  els.priceMeta.textContent = `${state.symbol} ${state.timeframe}  O ${fmtPrice(candle.open)} H ${fmtPrice(candle.high)} L ${fmtPrice(candle.low)} C ${fmtPrice(candle.close)}  Vol ${fmtVolume(candle.volume)}  ${displayed}/${count.toLocaleString()} bars`;
  els.regimeMeta.textContent = `${fmtTime(candle.open_time)}  Risk ${fmtRegime(candle.regime)}  T66 ${fmtRegime(candle.regime_top_tertile)}  P90 ${fmtRegime(candle.regime_p90)}  ${zone}`;
}

function updateMeta(payload) {
  state.lastPayload = payload;
  updateHeaderFromCandle((payload.candles || [])[payload.candles.length - 1]);
}

function toChartData(candles) {
  const candleData = [];
  const volumeData = [];
  const riskData = [];
  const regimeData = [];
  const tertileData = [];
  const p90Data = [];
  const byTime = new Map();

  candles.forEach((candle) => {
    const time = chartTime(candle.open_time);
    byTime.set(time, candle);

    if ([candle.open, candle.high, candle.low, candle.close].every(validNumber)) {
      candleData.push({
        time,
        open: candle.open,
        high: candle.high,
        low: candle.low,
        close: candle.close,
      });
    }

    if (validNumber(candle.volume)) {
      volumeData.push({
        time,
        value: candle.volume,
        color: candle.close >= candle.open ? "rgba(53, 212, 138, 0.42)" : "rgba(255, 100, 100, 0.42)",
      });
    }

    const zone = Number(candle.regime_zone) || 0;
    riskData.push({
      time,
      value: zone > 0 ? 1 : 0,
      color: zone === 2 ? "rgba(190, 30, 30, 0.34)" : zone === 1 ? "rgba(135, 22, 22, 0.22)" : "rgba(0, 0, 0, 0)",
    });

    regimeData.push(validNumber(candle.regime) ? { time, value: candle.regime } : { time });
    tertileData.push(validNumber(candle.regime_top_tertile) ? { time, value: candle.regime_top_tertile } : { time });
    p90Data.push(validNumber(candle.regime_p90) ? { time, value: candle.regime_p90 } : { time });
  });

  return { candleData, volumeData, riskData, regimeData, tertileData, p90Data, byTime };
}

function setSeriesData(candles, fit) {
  const previousRange = priceChart.timeScale().getVisibleRange();
  const data = toChartData(candles);
  state.byTime = data.byTime;

  riskSeries.setData(data.riskData);
  candleSeries.setData(data.candleData);
  volumeSeries.setData(data.volumeData);
  regimeSeries.setData(data.regimeData);
  tertileSeries.setData(data.tertileData);
  p90Series.setData(data.p90Data);

  if (fit || !state.initialized || previousRange == null) {
    priceChart.timeScale().fitContent();
    regimeChart.timeScale().fitContent();
  } else {
    priceChart.timeScale().setVisibleRange(previousRange);
    regimeChart.timeScale().setVisibleRange(previousRange);
  }
  state.initialized = true;
}

function fitCharts() {
  priceChart.timeScale().fitContent();
  regimeChart.timeScale().fitContent();
}

function handleCrosshairMove(param) {
  if (!param || param.time == null) {
    updateHeaderFromCandle(state.candles[state.candles.length - 1]);
    return;
  }
  const candle = state.byTime.get(Number(param.time));
  if (candle) updateHeaderFromCandle(candle);
}

priceChart.subscribeCrosshairMove(handleCrosshairMove);
regimeChart.subscribeCrosshairMove(handleCrosshairMove);

async function startLive() {
  try {
    await api("/api/live", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ symbol: state.symbol }),
    });
  } catch (error) {
    setStatus(`Live error: ${error.message}`);
  }
}

async function loadData({ fit = false } = {}) {
  if (state.loading) return;
  state.loading = true;
  setStatus("Loading full Risk history");
  try {
    const params = new URLSearchParams({
      symbol: state.symbol,
      timeframe: state.timeframe,
      limit: String(state.limit),
    });
    const payload = await api(`/api/data?${params}`);
    state.candles = payload.candles || [];
    setSeriesData(state.candles, fit);
    updateMeta(payload);
    const message = payload.live?.messages?.[0] || "Live download active";
    setStatus(message);
  } catch (error) {
    setStatus(`Error: ${error.message}`);
  } finally {
    state.loading = false;
  }
}

async function refreshStatus() {
  try {
    const payload = await api("/api/status");
    const message = payload.live?.messages?.[0] || "Live download active";
    setStatus(message);
  } catch {
    setStatus("Status unavailable");
  }
}

async function boot() {
  if (!window.LightweightCharts) {
    setStatus("Chart library failed to load");
    return;
  }
  const initial = await api("/api/state");
  state.symbol = initial.defaultSymbol || state.symbol;
  state.timeframe = initial.defaultTimeframe || state.timeframe;
  state.limit = String(initial.defaultLimit || state.limit);
  state.timeframes = initial.timeframes || state.timeframes;
  els.limit.value = state.limit;
  populateSymbols(initial.symbols || [state.symbol]);
  buildTimeframes();
  await startLive();
  await loadData({ fit: true });
}

els.symbol.addEventListener("change", async () => {
  state.symbol = els.symbol.value;
  state.initialized = false;
  await startLive();
  loadData({ fit: true });
});

els.limit.addEventListener("change", () => {
  state.limit = els.limit.value;
  state.initialized = false;
  loadData({ fit: true });
});

els.refresh.addEventListener("click", () => loadData({ fit: false }));
els.fit.addEventListener("click", fitCharts);

setInterval(refreshStatus, 5000);
setInterval(() => {
  if (state.limit !== "all") loadData({ fit: false });
}, 15000);

boot().catch((error) => {
  setStatus(`Startup error: ${error.message}`);
});
