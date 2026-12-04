export const fmtMoney = (n, cur = "ILS", decimals = 0) => {
  if (n === null || n === undefined || Number.isNaN(n)) return "—";
  const sign = n < 0 ? "-" : "";
  const sym = cur === "USD" ? "$" : "₪";
  return `${sign}${sym}${Math.abs(n).toLocaleString("en-US", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  })}`;
};

export const fmtSigned = (n, cur = "ILS", decimals = 0) => {
  if (n === null || n === undefined || Number.isNaN(n)) return "—";
  const abs = fmtMoney(Math.abs(n), cur, decimals);
  return n > 0 ? `+${abs}` : n < 0 ? `-${abs}` : abs;
};

export const fmtPct = (n) => {
  if (n === null || n === undefined || Number.isNaN(n)) return "0.00%";
  return `${n > 0 ? "+" : ""}${n.toFixed(2)}%`;
};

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

export function drawTimelineChart(dashboard, currency, hoverIdx = null) {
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
    : "Daily valuation compared against cumulative bank deposits";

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

  const pad = { top: 18, right: 20, bottom: 32, left: 74 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;

  const portVals = series.map((d) => (isUsd ? d.portfolio_usd : d.portfolio_ils));
  const invVals = series.map((d) => (isUsd ? d.invested_usd : d.invested_ils));
  let minVal = Math.min(...portVals, ...invVals);
  let maxVal = Math.max(...portVals, ...invVals);
  if (minVal > 0 && minVal < maxVal * 0.25) minVal = 0;
  const span = Math.max(maxVal - minVal, 100);
  maxVal += span * 0.06;
  if (minVal > 0) minVal = Math.max(0, minVal - span * 0.05);

  const xOf = (i) => pad.left + (i / (series.length - 1)) * plotW;
  const yOf = (v) => pad.top + plotH - ((v - minVal) / (maxVal - minVal)) * plotH;

  ctx.font = "11.5px -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif";
  ctx.textAlign = "right";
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

    ctx.fillStyle = "#64748b";
    const label = Math.abs(val) >= 1000 ? `${isUsd ? "$" : "₪"}${(val / 1000).toFixed(0)}k` : fmtMoney(val, curCode);
    ctx.fillText(label, pad.left - 8, y);
  }

  ctx.textAlign = "center";
  ctx.textBaseline = "top";
  const xTicks = Math.min(6, series.length - 1);
  for (let k = 0; k <= xTicks; k++) {
    const idx = Math.round((k / xTicks) * (series.length - 1));
    ctx.fillStyle = "#64748b";
    ctx.fillText(series[idx].date_display, xOf(idx), pad.top + plotH + 9);
  }

  ctx.beginPath();
  ctx.moveTo(xOf(0), yOf(minVal));
  portVals.forEach((v, i) => ctx.lineTo(xOf(i), yOf(v)));
  ctx.lineTo(xOf(series.length - 1), yOf(minVal));
  ctx.closePath();
  ctx.fillStyle = "rgba(29, 78, 216, 0.08)";
  ctx.fill();

  strokeSeries(ctx, invVals, xOf, yOf, "#64748b", 1.8, [5, 4]);
  strokeSeries(ctx, portVals, xOf, yOf, "#1d4ed8", 2.3);

  if (hoverIdx !== null && hoverIdx >= 0 && hoverIdx < series.length) {
    const hx = xOf(hoverIdx);
    ctx.strokeStyle = "#94a3b8";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(hx, pad.top);
    ctx.lineTo(hx, pad.top + plotH);
    ctx.stroke();

    for (const [yv, col, r] of [[yOf(invVals[hoverIdx]), "#64748b", 4], [yOf(portVals[hoverIdx]), "#1d4ed8", 4.5]]) {
      ctx.fillStyle = col;
      ctx.beginPath();
      ctx.arc(hx, yv, r, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  chartGeometry = { pad, plotW, width, series, curCode, dashboard, currency };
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
      drawTimelineChart(g.dashboard, g.currency, null);
      return;
    }
    const idx = Math.max(0, Math.min(g.series.length - 1, Math.round(((mx - g.pad.left) / g.plotW) * (g.series.length - 1))));
    drawTimelineChart(g.dashboard, g.currency, idx);

    const pt = g.series[idx];
    const isUsd = g.curCode === "USD";
    const profVal = isUsd ? pt.profit_usd : pt.profit_ils;

    tooltip.innerHTML = `
      <div><strong>${pt.date_display}</strong> (₪${pt.usd_ils_rate.toFixed(3)}/$)</div>
      <div>Value: <strong>${fmtMoney(isUsd ? pt.portfolio_usd : pt.portfolio_ils, g.curCode)}</strong></div>
      <div>Invested: <strong>${fmtMoney(isUsd ? pt.invested_usd : pt.invested_ils, g.curCode)}</strong></div>
      <div>Net P&amp;L: <strong style="color:${profVal >= 0 ? "#34d399" : "#f87171"}">${fmtSigned(profVal, g.curCode)}</strong></div>
      ${pt.daily_return_pct !== 0 ? `<div>Daily Return: ${fmtPct(pt.daily_return_pct)}</div>` : ""}
      ${pt.transfer_ils !== 0 ? `<div>Transfer: <strong>${fmtSigned(pt.transfer_ils, "ILS")}</strong></div>` : ""}
    `;
    tooltip.classList.remove("hidden");
    tooltip.style.left = `${Math.max(8, mx + 226 > g.width ? mx - 220 : mx + 16)}px`;
    tooltip.style.top = "20px";
  });

  canvas.addEventListener("mouseleave", () => {
    tooltip.classList.add("hidden");
    if (chartGeometry) drawTimelineChart(chartGeometry.dashboard, chartGeometry.currency, null);
  });
}
