import { fmtMoney, fmtPct, fmtSigned } from "./format.js";

let chartGeometry = null;

function strokeSeries(ctx, vals, xOf, yOf, color, width, dash = []) {
  ctx.beginPath();
  ctx.setLineDash(dash);
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  vals.forEach((v, i) => (i === 0 ? ctx.moveTo(xOf(i), yOf(v)) : ctx.lineTo(xOf(i), yOf(v))));
  ctx.stroke();
  ctx.setLineDash([]);
}

function computeChartScales(series, isUsd, width, height, showFxOverlay) {
  const pad = { top: 18, right: showFxOverlay ? 58 : 20, bottom: 32, left: 74 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;

  const portVals = series.map((d) => (isUsd ? d.portfolio_usd : d.portfolio_ils));
  const invVals = series.map((d) => (isUsd ? d.invested_usd : d.invested_ils));
  const fxVals = series.map((d) => d.usd_ils_rate);

  let minVal = Math.min(...portVals, ...invVals);
  let maxVal = Math.max(...portVals, ...invVals);
  if (minVal > 0 && minVal < maxVal * 0.25) minVal = 0;
  const span = Math.max(maxVal - minVal, 100);
  maxVal += span * 0.06;
  if (minVal > 0) minVal = Math.max(0, minVal - span * 0.05);

  let minFx = Math.min(...fxVals);
  let maxFx = Math.max(...fxVals);
  const fxSpan = Math.max(maxFx - minFx, 0.15);
  minFx -= fxSpan * 0.12;
  maxFx += fxSpan * 0.12;

  const xOf = (i) => pad.left + (i / (series.length - 1)) * plotW;
  const yOf = (v) => pad.top + plotH - ((v - minVal) / (maxVal - minVal)) * plotH;
  const yOfFx = (f) => pad.top + plotH - ((f - minFx) / (maxFx - minFx)) * plotH;

  return { pad, plotW, plotH, portVals, invVals, fxVals, minVal, maxVal, minFx, maxFx, xOf, yOf, yOfFx };
}

function drawAxesAndGrid(ctx, series, scales, curCode, width, showFxOverlay) {
  const { pad, plotH, minVal, maxVal, minFx, maxFx, xOf, yOf } = scales;
  const isUsd = curCode === "USD";

  ctx.font = "11.5px -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif";
  ctx.textBaseline = "middle";
  for (let t = 0; t <= 5; t++) {
    const val = minVal + ((maxVal - minVal) * t) / 5;
    const y = yOf(val);
    ctx.strokeStyle = "#e2e8f0";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(pad.left, y);
    ctx.lineTo(width - pad.right, y);
    ctx.stroke();

    ctx.textAlign = "right";
    ctx.fillStyle = "#64748b";
    const label = Math.abs(val) >= 1000 ? `${isUsd ? "$" : "₪"}${(val / 1000).toFixed(0)}k` : fmtMoney(val, curCode);
    ctx.fillText(label, pad.left - 8, y);

    if (showFxOverlay) {
      const fxTick = minFx + ((maxFx - minFx) * t) / 5;
      ctx.textAlign = "left";
      ctx.fillStyle = "#b45309";
      ctx.fillText(`₪${fxTick.toFixed(2)}`, width - pad.right + 8, y);
    }
  }

  ctx.textAlign = "center";
  ctx.textBaseline = "top";
  const xTicks = Math.min(7, series.length - 1);
  for (let k = 0; k <= xTicks; k++) {
    const idx = Math.round((k / xTicks) * (series.length - 1));
    ctx.fillStyle = "#64748b";
    ctx.fillText(series[idx].date_display, xOf(idx), pad.top + plotH + 9);
  }
}

function drawSeriesLines(ctx, scales, showFxOverlay) {
  const { portVals, invVals, fxVals, minVal, xOf, yOf, yOfFx } = scales;

  ctx.beginPath();
  ctx.moveTo(xOf(0), yOf(minVal));
  portVals.forEach((v, i) => ctx.lineTo(xOf(i), yOf(v)));
  ctx.lineTo(xOf(portVals.length - 1), yOf(minVal));
  ctx.closePath();
  ctx.fillStyle = "rgba(29, 78, 216, 0.08)";
  ctx.fill();

  if (showFxOverlay) strokeSeries(ctx, fxVals, xOf, yOfFx, "rgba(217, 119, 6, 0.72)", 1.6);
  strokeSeries(ctx, invVals, xOf, yOf, "#64748b", 1.8, [5, 4]);
  strokeSeries(ctx, portVals, xOf, yOf, "#1d4ed8", 2.3);
}

function drawHoverCrosshair(ctx, scales, hoverIdx, showFxOverlay) {
  if (hoverIdx === null || hoverIdx < 0 || hoverIdx >= scales.portVals.length) return;
  const { pad, plotH, portVals, invVals, fxVals, xOf, yOf, yOfFx } = scales;
  const hx = xOf(hoverIdx);

  ctx.strokeStyle = "#94a3b8";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(hx, pad.top);
  ctx.lineTo(hx, pad.top + plotH);
  ctx.stroke();

  const dots = [
    [yOf(invVals[hoverIdx]), "#64748b", 4],
    [yOf(portVals[hoverIdx]), "#1d4ed8", 4.5],
  ];
  if (showFxOverlay) dots.push([yOfFx(fxVals[hoverIdx]), "#d97706", 3.8]);

  for (const [yv, col, r] of dots) {
    ctx.fillStyle = col;
    ctx.beginPath();
    ctx.arc(hx, yv, r, 0, Math.PI * 2);
    ctx.fill();
  }
}

export function drawTimelineChart(dashboard, currency, showFxOverlay = true, hoverIdx = null) {
  const canvas = document.getElementById("timelineCanvas");
  const container = document.getElementById("chartContainer");
  if (!canvas || !dashboard) return;

  const series = dashboard.timeline || [];
  const isCostMode = dashboard.performance.valuation_mode === "ledger_cost_basis";
  const isUsd = currency === "USD";
  const curCode = isUsd ? "USD" : "ILS";

  document.getElementById("timelineTitle").textContent = isCostMode
    ? `Holdings Cost Basis + Cash vs. Net Invested (${isUsd ? "$ USD" : "₪ ILS"})`
    : `Portfolio Value vs. Net Invested Capital (${isUsd ? "$ USD" : "₪ ILS"})`;
  document.getElementById("timelineSubtitle").textContent = isCostMode
    ? "Built directly from transactions ledger (upload portfolio_YYYY.xlsx for daily market prices)"
    : `Daily valuation in ${isUsd ? "$ USD" : "₪ ILS"} compared against cumulative invested capital`;

  const dpr = window.devicePixelRatio || 1;
  const width = container.clientWidth;
  const height = container.clientHeight;
  canvas.width = Math.floor(width * dpr);
  canvas.height = Math.floor(height * dpr);

  const ctx = canvas.getContext("2d");
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, width, height);

  if (series.length < 2) {
    ctx.fillStyle = "#64748b";
    ctx.font = "14px sans-serif";
    ctx.fillText("Upload a transactions or portfolio (.xlsx) export to view timeline.", 24, height / 2);
    chartGeometry = null;
    return;
  }

  const scales = computeChartScales(series, isUsd, width, height, showFxOverlay);
  drawAxesAndGrid(ctx, series, scales, curCode, width, showFxOverlay);
  drawSeriesLines(ctx, scales, showFxOverlay);
  drawHoverCrosshair(ctx, scales, hoverIdx, showFxOverlay);

  chartGeometry = { pad: scales.pad, plotW: scales.plotW, width, series, curCode, dashboard, currency, showFxOverlay };
}

export function bindChartHover() {
  const canvas = document.getElementById("timelineCanvas");
  const tooltip = document.getElementById("chartTooltip");

  canvas.addEventListener("mousemove", (ev) => {
    const g = chartGeometry;
    if (!g) return;
    const mx = ev.clientX - canvas.getBoundingClientRect().left;
    if (mx < g.pad.left || mx > g.width - g.pad.right) {
      tooltip.classList.add("hidden");
      drawTimelineChart(g.dashboard, g.currency, g.showFxOverlay, null);
      return;
    }
    const idx = Math.max(0, Math.min(g.series.length - 1, Math.round(((mx - g.pad.left) / g.plotW) * (g.series.length - 1))));
    drawTimelineChart(g.dashboard, g.currency, g.showFxOverlay, idx);

    const pt = g.series[idx];
    const isUsd = g.curCode === "USD";
    const sym = isUsd ? "$" : "₪";
    const portVal = isUsd ? pt.portfolio_usd : pt.portfolio_ils;
    const invVal = isUsd ? pt.invested_usd : pt.invested_ils;
    const profVal = isUsd ? pt.profit_usd : pt.profit_ils;
    const roiPct = invVal > 0 ? (profVal / invVal) * 100 : 0;
    const dayRet = isUsd ? pt.daily_return_usd_pct : pt.daily_return_pct;
    const transferVal = isUsd ? pt.transfer_usd : pt.transfer_ils;

    tooltip.innerHTML = `
      <div><strong>${pt.date_display}</strong> • USD/ILS: <strong style="color:#fbbf24">₪${pt.usd_ils_rate.toFixed(3)}</strong></div>
      <div>Portfolio: <strong>${fmtMoney(portVal, g.curCode)}</strong></div>
      <div>Invested: <strong>${fmtMoney(invVal, g.curCode)}</strong></div>
      <div>Net P&amp;L (${sym}): <strong style="color:${profVal >= 0 ? "#34d399" : "#f87171"}">${fmtSigned(profVal, g.curCode)} (${fmtPct(roiPct)})</strong></div>
      ${dayRet !== 0 ? `<div>Daily Change (${sym}): ${fmtPct(dayRet)}</div>` : ""}
      ${transferVal !== 0 ? `<div>Deposit/Withdrawal: <strong>${fmtSigned(transferVal, g.curCode)}</strong></div>` : ""}
    `;
    tooltip.classList.remove("hidden");
    tooltip.style.left = `${Math.max(8, mx + 245 > g.width ? mx - 240 : mx + 16)}px`;
    tooltip.style.top = "20px";
  });

  canvas.addEventListener("mouseleave", () => {
    tooltip.classList.add("hidden");
    if (chartGeometry) drawTimelineChart(chartGeometry.dashboard, chartGeometry.currency, chartGeometry.showFxOverlay, null);
  });
}
