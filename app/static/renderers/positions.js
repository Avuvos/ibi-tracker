import { $, escapeHtml, fmtMoney, fmtPct, fmtShares, fmtSigned, setText } from "../format.js";

export function renderPositions(state) {
  const pos = state.dashboard.positions;
  setText("positionsSubtitle", `Reconstructed through ledger date ${pos.as_of_ledger_date || "—"} (${pos.open_positions.length} open positions, ${pos.closed_positions.length} closed)`);
  setText("ilsCashPill", `ILS Cash: ${fmtMoney(pos.ils_cash, "ILS", 2)}`);
  setText("usdCashPill", `USD Cash: ${fmtMoney(pos.usd_cash, "USD", 2)}${pos.usd_cash_source === "usd_movements" ? " (exact יתרה במטבע)" : ""}`);
  setText("toggleClosedBtn", `${state.showClosedPositions ? "Hide" : "Show"} Closed (${pos.closed_positions.length})`);

  const rows = state.showClosedPositions ? [...pos.open_positions, ...pos.closed_positions] : pos.open_positions;
  $("positionsTbody").innerHTML = rows
    .map((r) => `
      <tr class="${r.shares === 0 ? "memo-row" : ""}">
        <td><strong>${escapeHtml(r.ticker)}</strong></td>
        <td dir="auto">${escapeHtml(r.security_name)}</td>
        <td>${r.market}</td>
        <td class="num">${fmtShares(r.shares)}</td>
        <td class="num">${r.shares > 0 ? fmtMoney(r.avg_cost, r.currency, 2) : "—"}</td>
        <td class="num">${r.shares > 0 ? fmtMoney(r.cost_basis, r.currency, 2) : "—"}</td>
        <td class="num ${r.realized_pnl > 0 ? "pos" : r.realized_pnl < 0 ? "neg" : ""}">${r.realized_pnl !== 0 ? fmtSigned(r.realized_pnl, r.currency, 2) : "—"}</td>
        <td class="num ${r.dividends_net > 0 ? "pos" : ""}">${r.dividends_net > 0 ? fmtMoney(r.dividends_net, r.currency, 2) : "—"}</td>
        <td class="num">${fmtMoney(r.commissions, r.currency, 2)}</td>
      </tr>`)
    .join("");
}

function updateClosedDealsHeader(state, summary) {
  const scopeLabel = state.year ? `In ${state.year}` : "All Time";
  setText(
    "closedDealsSubtitle",
    `${scopeLabel}: ${summary.ticker_count} stocks • ${summary.deal_count} closed deals (${summary.win_count} profitable, ${summary.loss_count} loss) — click any stock to see buys & sells`
  );

  const usPill = $("closedDealsUsPill");
  usPill.textContent = `US Realized: ${fmtSigned(summary.usd_realized_pnl, "USD", 2)}`;
  usPill.className = `cash-pill ${summary.usd_realized_pnl > 0 ? "pos" : summary.usd_realized_pnl < 0 ? "neg" : ""}`;

  const ilsPill = $("closedDealsIlsPill");
  ilsPill.textContent = `TASE Realized: ${fmtSigned(summary.ils_realized_pnl, "ILS", 2)}`;
  ilsPill.className = `cash-pill ${summary.ils_realized_pnl > 0 ? "pos" : summary.ils_realized_pnl < 0 ? "neg" : ""}`;

  const totPill = $("closedDealsTotalPill");
  totPill.textContent = `Total Realized P&L: ${fmtSigned(summary.total_realized_ils, "ILS", 2)}`;
  totPill.className = `cash-pill ${summary.total_realized_ils > 0 ? "pos" : summary.total_realized_ils < 0 ? "neg" : ""}`;
}

function updateSortIndicators(sortState) {
  document.querySelectorAll("#closedDealsTable th.sortable").forEach((th) => {
    const isActive = sortState.key === th.dataset.sort;
    th.classList.toggle("sort-active", isActive);
    const existingArrow = th.querySelector(".sort-arrow");
    if (existingArrow) existingArrow.remove();
    if (isActive) {
      const arrow = document.createElement("span");
      arrow.className = "sort-arrow";
      arrow.textContent = sortState.dir === "asc" ? "▲" : "▼";
      th.appendChild(arrow);
    }
  });
}

function sortClosedDealStocks(stocks, { key, dir }) {
  const mult = dir === "asc" ? 1 : -1;
  return [...stocks].sort((a, b) => {
    const av = a[key];
    const bv = b[key];
    if (av === bv) return 0;
    if (av === null || av === undefined) return 1;
    if (bv === null || bv === undefined) return -1;
    if (typeof av === "string") return av.localeCompare(bv) * mult;
    return (av - bv) * mult;
  });
}

function buildDealCardHtml(d, currency) {
  const dCls = d.realized_pnl > 0 ? "pos" : d.realized_pnl < 0 ? "neg" : "";
  const partialBadge = d.status === "partial" ? ` <span class="deal-status-badge status-partial">Partial Exit</span>` : "";
  const tradesRows = d.trades
    .map((t) => {
      const tValCls = t.value > 0 ? "pos" : t.value < 0 ? "neg" : "";
      const tPnlCls = t.pnl > 0 ? "pos" : t.pnl < 0 ? "neg" : "";
      const tPnlText = t.pnl !== null
        ? `<span class="${tPnlCls}">${fmtSigned(t.pnl, currency, 2)}${t.return_pct !== null ? ` (${fmtPct(t.return_pct)})` : ""}</span>`
        : "—";
      return `
        <tr>
          <td>${escapeHtml(t.date_display)}</td>
          <td><span class="category-badge category-${t.action}">${t.action}</span></td>
          <td class="num">${fmtShares(t.quantity)}</td>
          <td class="num">${t.exec_price !== null ? fmtMoney(t.exec_price, currency, 2) : "—"}</td>
          <td class="num ${tValCls}">${t.value !== 0 ? fmtSigned(t.value, currency, 2) : "—"}</td>
          <td class="num">${t.commission > 0 ? fmtMoney(t.commission, currency, 2) : "—"}</td>
          <td class="num">${tPnlText}</td>
        </tr>`;
    })
    .join("");

  return `
    <div class="deal-card">
      <div class="deal-card-header">
        <div class="deal-card-meta">
          <strong>Deal #${d.deal_number}</strong>${partialBadge} &bull; ${escapeHtml(d.opened_date)} &rarr; ${escapeHtml(d.closed_date)} &bull; ${fmtShares(d.shares_closed)} shares
        </div>
        <div>
          Cost ${fmtMoney(d.total_cost, currency, 2)} &rarr; Proceeds ${fmtMoney(d.total_proceeds, currency, 2)} &bull;
          <strong class="${dCls}">${fmtSigned(d.realized_pnl, currency, 2)}${d.return_pct !== null ? ` (${fmtPct(d.return_pct)})` : ""}</strong>
        </div>
      </div>
      <table class="deal-trades-table">
        <thead>
          <tr>
            <th>Date</th>
            <th>Action</th>
            <th class="num">Shares</th>
            <th class="num">Exec Price</th>
            <th class="num">Value</th>
            <th class="num">Commission</th>
            <th class="num">Realized P&amp;L</th>
          </tr>
        </thead>
        <tbody>${tradesRows}</tbody>
      </table>
    </div>`;
}

function buildStockRowHtml(s, expanded) {
  const statusBadge = s.is_currently_open
    ? `<span class="deal-status-badge status-mixed">Closed + Open (${fmtShares(s.current_open_shares)} sh)</span>`
    : `<span class="deal-status-badge status-closed">Closed</span>`;
  const pnlCls = s.realized_pnl > 0 ? "pos" : s.realized_pnl < 0 ? "neg" : "";
  const retCls = s.return_pct > 0 ? "pos" : s.return_pct < 0 ? "neg" : "";

  const mainRow = `
    <tr class="deal-stock-row ${expanded ? "expanded" : ""}" data-ticker="${escapeHtml(s.ticker)}">
      <td><span class="deal-chevron">▸</span><strong>${escapeHtml(s.ticker)}</strong></td>
      <td dir="auto">${escapeHtml(s.security_name)}</td>
      <td>${statusBadge}</td>
      <td class="num">${s.deal_count} ${s.deal_count === 1 ? "deal" : "deals"}</td>
      <td>${escapeHtml(s.last_closed_date)}</td>
      <td class="num">${fmtShares(s.shares_closed)}</td>
      <td class="num">${fmtMoney(s.total_cost, s.currency, 2)}</td>
      <td class="num">${fmtMoney(s.total_proceeds, s.currency, 2)}</td>
      <td class="num">${fmtMoney(s.commissions, s.currency, 2)}</td>
      <td class="num ${retCls}">${s.return_pct !== null ? fmtPct(s.return_pct) : "—"}</td>
      <td class="num ${pnlCls}"><strong>${fmtSigned(s.realized_pnl, s.currency, 2)}</strong></td>
    </tr>`;

  if (!expanded) return mainRow;

  const dealsHtml = [...s.deals].reverse().map((d) => buildDealCardHtml(d, s.currency)).join("");
  const openNote = s.is_currently_open
    ? `<div class="deal-open-note">Currently holding <strong>${fmtShares(s.current_open_shares)}</strong> open shares of ${escapeHtml(s.ticker)} (cost basis ${fmtMoney(s.current_open_cost_basis, s.currency, 2)}) — tracked in Reconstructed Holdings above and excluded from Closed Deals.</div>`
    : "";

  return `${mainRow}<tr class="deal-detail-row"><td colspan="11"><div class="deal-drawer">${dealsHtml}${openNote}</div></td></tr>`;
}

export function renderClosedDeals(state) {
  const cd = state.dashboard?.closed_deals;
  if (!cd) return;

  const { summary, stocks } = cd;
  updateClosedDealsHeader(state, summary);
  updateSortIndicators(state.closedDealsSort);

  if (!stocks.length) {
    $("closedDealsTbody").innerHTML = `<tr><td colspan="11" style="text-align:center; color:var(--text-muted); padding:18px;">No closed buy-and-sell deals found in this period.</td></tr>`;
    $("closedDealsTfoot").innerHTML = "";
    return;
  }

  const sorted = sortClosedDealStocks(stocks, state.closedDealsSort);
  $("closedDealsTbody").innerHTML = sorted
    .map((s) => buildStockRowHtml(s, state.expandedDealTickers.has(s.ticker)))
    .join("");

  const totCls = summary.total_realized_ils >= 0 ? "pos" : "neg";
  const parts = [];
  if (summary.usd_realized_pnl !== 0) parts.push(`US ${fmtSigned(summary.usd_realized_pnl, "USD", 2)}`);
  if (summary.ils_realized_pnl !== 0) parts.push(`TASE ${fmtSigned(summary.ils_realized_pnl, "ILS", 2)}`);
  $("closedDealsTfoot").innerHTML = `
    <tr class="deals-tfoot-row">
      <td colspan="3">Total Realized P&amp;L (${summary.ticker_count} stocks, ${summary.deal_count} deals)</td>
      <td class="num">${summary.deal_count}</td>
      <td colspan="6" class="num" style="color:var(--text-secondary); font-weight:500;">${parts.join(" + ")}</td>
      <td class="num ${totCls}">${fmtSigned(summary.total_realized_ils, "ILS", 2)}</td>
    </tr>`;
}
