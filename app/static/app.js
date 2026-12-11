import { bindChartHover, drawTimelineChart, fmtMoney, fmtPct, fmtSigned } from "./chart.js";

const state = {
  year: "",
  currency: "ILS",
  showFxOverlay: true,
  showClosedPositions: false,
  expandedDealTickers: new Set(),
  closedDealsSort: { key: "last_closed_date_iso", dir: "desc" },
  dashboard: null,
};

const $ = (id) => document.getElementById(id);
const setText = (id, text) => {
  $(id).textContent = text;
};
const escapeHtml = (s) =>
  String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

function showToast(msg, isError = false) {
  const el = $("toastBanner");
  el.textContent = msg;
  el.classList.toggle("error", isError);
  el.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.add("hidden"), 5500);
}

async function refreshAll() {
  await Promise.all([loadDashboard(), loadTransactions()]);
}

async function loadDashboard() {
  const resp = await fetch(`/api/dashboard${state.year ? `?year=${encodeURIComponent(state.year)}` : ""}`);
  if (!resp.ok) return showToast("Failed to load dashboard metrics.", true);

  state.dashboard = await resp.json();
  renderYearTabs();
  renderKpis();
  renderProfitAttribution();
  renderBrokerDrag();
  renderPositions();
  renderClosedDeals();
  renderImportedFiles();
  drawTimelineChart(state.dashboard, state.currency, state.showFxOverlay);
}

async function loadTransactions() {
  const params = new URLSearchParams();
  if (state.year) params.set("year", state.year);
  if ($("ledgerCategory").value) params.set("category", $("ledgerCategory").value);
  if ($("ledgerCurrency").value) params.set("currency", $("ledgerCurrency").value);
  if ($("ledgerSearch").value.trim()) params.set("search", $("ledgerSearch").value.trim());
  if ($("includeMemosCheck").checked) params.set("include_memos", "true");

  const resp = await fetch(`/api/transactions?${params}`);
  if (resp.ok) renderLedger(await resp.json());
}

function renderYearTabs() {
  const wrap = $("yearTabs");
  const items = ["", ...(state.dashboard.available_years || []).map(String)];
  wrap.innerHTML = items
    .map((val) => `<button class="seg-btn ${state.year === val ? "active" : ""}" data-year="${val}" type="button">${val || "All Time"}</button>`)
    .join("");
  wrap.querySelectorAll("button").forEach((btn) =>
    btn.addEventListener("click", () => {
      state.year = btn.dataset.year;
      refreshAll();
    })
  );
}

function renderKpis() {
  const { transfers: tr, performance: pf, broker_drag: bd, fx_source } = state.dashboard;
  const isCost = pf.valuation_mode === "ledger_cost_basis";
  const fxSrc = fx_source === "boi" ? "BoI שער יציג (Cached)" : "Local IBI Failover FX";

  setText(
    "asOfSubtitle",
    `${state.year ? `Year ${state.year}` : "All Time"} • ${isCost ? "Cost-Basis Mode" : "Mark-to-Market"} as of ${pf.as_of_date} • ${fxSrc}: ₪${pf.latest_usd_ils.toFixed(4)}/$`
  );

  setText("kpiTransfersIls", fmtMoney(tr.net_transfers_ils, "ILS"));
  setText("kpiTransfersUsd", `${fmtMoney(tr.net_transfers_usd, "USD")} historical USD equivalent`);
  const usdWire = tr.usd_wire_deposits_usd > 0 ? ` + ${fmtMoney(tr.usd_wire_deposits_usd, "USD")} wire (${fmtMoney(tr.usd_wire_deposits_ils, "ILS")})` : "";
  const wdPart = tr.withdrawals_ils > 0 ? ` − ${fmtMoney(tr.withdrawals_ils, "ILS")} withdrawn` : "";
  setText("kpiTransfersMeta", `${fmtMoney(tr.ils_bank_deposits_ils, "ILS")} ILS bank${usdWire}${wdPart} (${tr.deposit_count} deposits)`);

  setText("kpiPortfolioLabel", isCost ? "Holdings Cost Basis + Cash (No portfolio_YYYY.xlsx)" : "Portfolio Value vs. Capital Base");
  setText("kpiPortfolioIls", fmtMoney(pf.ending_value_ils, "ILS"));
  setText("kpiPortfolioUsd", `${fmtMoney(pf.ending_value_usd, "USD")} (@ ₪${pf.latest_usd_ils.toFixed(3)})`);
  setText(
    "kpiPortfolioMeta",
    state.year && pf.starting_value_ils > 0
      ? `Start ${fmtMoney(pf.starting_value_ils, "ILS")} + Net Transfers ${fmtMoney(tr.net_transfers_ils, "ILS")} = Base ${fmtMoney(pf.capital_base_ils, "ILS")}`
      : `Net Invested Capital Base: ${fmtMoney(pf.capital_base_ils, "ILS")} (${fmtMoney(pf.capital_base_usd, "USD")})`
  );

  setText("kpiProfitLabel", isCost ? "Realized & Dividend Net P&L (Cost-Basis Mode)" : "Overall Net Profit / Loss");
  const pIls = $("kpiProfitIls");
  pIls.textContent = `${fmtSigned(pf.profit_ils, "ILS")} (${fmtPct(pf.simple_roi_ils_pct)})`;
  pIls.className = `kpi-primary ${pf.profit_ils >= 0 ? "pos" : "neg"}`;

  const pUsd = $("kpiProfitUsd");
  pUsd.textContent = `${fmtSigned(pf.profit_usd, "USD")} (${fmtPct(pf.simple_roi_usd_pct)} in USD)`;
  pUsd.className = `kpi-secondary ${pf.profit_usd >= 0 ? "pos" : "neg"}`;
  setText("kpiProfitMeta", pf.twr_pct !== null ? `Time-Weighted Return (נומינלית מצטברת): ${fmtPct(pf.twr_pct)}` : "Upload portfolio_YYYY.xlsx for daily mark-to-market TWR");

  setText("kpiDragIls", fmtMoney(bd.total_drag_ils, "ILS"));
  setText("kpiDragUsd", `Fees ${fmtMoney(bd.fees_total_ils, "ILS")} • Taxes ${fmtMoney(bd.taxes_total_ils, "ILS")}`);
  setText(
    "kpiDragMeta",
    bd.drag_pct_of_gross_profit !== null
      ? `${bd.drag_pct_of_gross_profit}% of ${fmtMoney(bd.gross_pre_drag_profit_ils, "ILS")} pre-drag gross profit`
      : `Equivalent to ${fmtMoney(bd.total_drag_usd, "USD")}`
  );
}

function renderProfitAttribution() {
  const pa = state.dashboard.profit_attribution;
  const rows = [
    [
      "Sold Stocks Profit (רווח מניירות שנמכרו)",
      "GAIN",
      pa.realized_gains.ils,
      `Profit locked in across ${pa.realized_gains.sell_count} sales (${fmtSigned(pa.realized_gains.usd, "USD", 2)} before fees & tax)`,
    ],
    [
      "Open Stocks Gain (רווח על תיק פתוח)",
      "GAIN",
      pa.unrealized_gains.ils,
      `Current paper gain across your ${pa.unrealized_gains.open_count} open positions (${fmtSigned(pa.unrealized_gains.usd, "USD", 2)})`,
    ],
    [
      "Dividends Received (דיבידנדים ברוטו)",
      "GAIN",
      pa.dividends_gross.ils,
      `${fmtMoney(pa.dividends_gross.usd, "USD", 2)} cash dividends across ${pa.dividends_gross.count} payouts (before 25% tax)`,
    ],
    [
      "Bonuses & Cash Interest (חבר מביא חבר / ריבית)",
      "GAIN",
      pa.account_credits.ils,
      `IBI referral bonus (${fmtMoney(pa.account_credits.promo_bonus_ils, "ILS", 0)}) + positive cash interest (${fmtMoney(pa.account_credits.credit_interest_ils, "ILS", 2)})`,
    ],
    [
      "USD/ILS Rate Effect (השפעת שער הדולר)",
      "FX",
      pa.fx_currency_impact.ils,
      `How Dollar rate changes vs. your deposit dates affected Shekel value (ending ₪${pa.fx_currency_impact.latest_usd_ils.toFixed(3)}/$)`,
    ],
    [
      "Less: Fees & Taxes (פחות עמלות ומסים)",
      "COST",
      pa.broker_and_tax_drag.ils,
      "All broker commissions, FX spreads, custody fees, and taxes (broken down on the right →)",
    ],
  ];

  const posSum = rows.reduce((s, r) => (r[2] > 0 ? s + r[2] : s), 0);
  const negSum = rows.reduce((s, r) => (r[2] < 0 ? s + Math.abs(r[2]) : s), 0);
  const splitTot = Math.max(posSum + negSum, 0.01);
  const posPct = Math.round((posSum / splitTot) * 100);

  setText("profitGainsLabel", `Positive Gains: ${fmtSigned(posSum, "ILS", 0)} (${posPct}%)`);
  setText("profitDeductionsLabel", `Negative FX & Costs: -${fmtMoney(negSum, "ILS", 0)} (${100 - posPct}%)`);
  $("profitGainsBar").style.width = `${posPct}%`;
  $("profitDeductionsBar").style.width = `${100 - posPct}%`;

  const maxAbs = Math.max(...rows.map((r) => Math.abs(r[2])), 1);
  $("profitItemsList").innerHTML = rows
    .map(([title, kind, ils, sub]) => {
      const w = Math.min(100, (Math.abs(ils) / maxAbs) * 100);
      const valCls = ils > 0 ? "pos" : ils < 0 ? "neg" : "";
      const tagCls = kind === "FX" ? "tag-fx" : kind === "COST" ? "tag-tax" : "tag-gain";
      const barCol = ils >= 0 ? "var(--positive)" : "var(--negative)";
      return `
        <div class="drag-item">
          <div class="drag-item-top">
            <span class="drag-item-title"><span class="drag-tag ${tagCls}">${kind}</span>${title}</span>
            <span class="drag-item-val ${valCls}">${fmtSigned(ils, "ILS", 2)}</span>
          </div>
          <div class="drag-mini-track">
            <div class="drag-mini-fill" style="width:${w.toFixed(1)}%; background:${barCol}"></div>
          </div>
          <div class="drag-item-sub">${sub}</div>
        </div>`;
    })
    .join("");

  const netCls = pa.net_profit_ils >= 0 ? "pos" : "neg";
  $("profitTotalRow").innerHTML = `
    <span>= Net Profit / Loss (סה"כ רווח נטו)</span>
    <span class="${netCls}">${fmtSigned(pa.net_profit_ils, "ILS", 2)} (${fmtSigned(pa.net_profit_usd, "USD", 2)})</span>
  `;
}

function renderBrokerDrag() {
  const bd = state.dashboard.broker_drag;
  const total = Math.max(bd.total_drag_ils, 0.01);
  const feesPct = Math.round((bd.fees_total_ils / total) * 100);

  setText("dragFeesLabel", `Broker Fees: ${fmtMoney(bd.fees_total_ils, "ILS", 2)} (${feesPct}%)`);
  setText("dragTaxesLabel", `Taxes: ${fmtMoney(bd.taxes_total_ils, "ILS", 2)} (${100 - feesPct}%)`);
  $("dragFeesBar").style.width = `${feesPct}%`;
  $("dragTaxesBar").style.width = `${100 - feesPct}%`;

  const { capital_gains_tax: cgt, fx_spread: fxs, commissions: comm, dividend_tax: divt, handling_fees: hand, debit_interest: dint } = bd;
  const fxSub = fxs.conversion_count > 0
    ? fxs.mode === "manual"
      ? `Markup across ${fxs.conversion_count} USD buys (${fmtMoney(fxs.usd_volume, "USD")} converted @ ${fxs.manual_agorot} agorot/$1)`
      : `Rate markup on ${fmtMoney(fxs.usd_volume, "USD")} converted (~${fxs.boi_weighted_agorot} agorot/$1 above BoI שער יציג)`
    : "No currency conversions in this period";

  const items = [
    [
      "Capital Gains Tax (מס רווחי הון)",
      "TAX",
      cgt.combined_ils,
      `${fmtMoney(cgt.settled_net_ils, "ILS", 2)} already paid (net of ${fmtMoney(cgt.refund_cash_ils, "ILS", 2)} refund) + ${fmtMoney(cgt.pending_unpaid_ils, "ILS", 2)} accrued unpaid`,
    ],
    [
      "Currency Conversion Spread (מרווח המרת מט\"ח)",
      "FEE",
      fxs.active_ils,
      fxSub,
    ],
    [
      "Buy & Sell Commissions (עמלות מסחר)",
      "FEE",
      comm.total_ils,
      `${comm.trade_count} trades: ${fmtMoney(comm.usd_native, "USD", 2)} on US stocks + ${fmtMoney(comm.ils_native, "ILS", 2)} on TASE ETFs`,
    ],
    [
      "Dividend Withholding Tax (מס דיבידנד 25%)",
      "TAX",
      divt.total_ils,
      `${fmtMoney(divt.usd_native, "USD", 2)} withheld from ${fmtMoney(divt.gross_dividends_usd, "USD", 2)} dividends (${fmtMoney(divt.net_dividends_usd, "USD", 2)} kept net)`,
    ],
    [
      "Monthly Account Fees (דמי טיפול)",
      "FEE",
      hand.total_ils,
      `${hand.count} monthly IBI account custody charges`,
    ],
    [
      "Overdraft Interest (ריבית חובה)",
      "FEE",
      dint.total_ils,
      `${dint.count} small charges when ILS cash briefly went negative during settlement`,
    ],
  ];

  $("dragItemsList").innerHTML = items
    .map(([title, tag, ils, sub]) => {
      const w = Math.max(0, Math.min(100, (ils / total) * 100));
      const isTax = tag === "TAX";
      return `
        <div class="drag-item">
          <div class="drag-item-top">
            <span class="drag-item-title"><span class="drag-tag ${isTax ? "tag-tax" : "tag-fee"}">${tag}</span>${title}</span>
            <span class="drag-item-val">${fmtMoney(ils, "ILS", 2)}</span>
          </div>
          <div class="drag-mini-track">
            <div class="drag-mini-fill" style="width:${w.toFixed(1)}%; background:var(${isTax ? "--taxes-color" : "--fees-color"})"></div>
          </div>
          <div class="drag-item-sub">${sub}</div>
        </div>`;
    })
    .join("");

  $("dragTotalRow").innerHTML = `
    <span>= Total Fees &amp; Taxes (סה"כ עלויות ומסים)</span>
    <span class="neg">-${fmtMoney(bd.total_drag_ils, "ILS", 2)} (-${fmtMoney(bd.total_drag_usd, "USD", 2)})</span>
  `;

  $("fxModeSelect").value = fxs.mode;
  $("fxManualInput").value = fxs.manual_agorot;
  $("fxManualWrap").classList.toggle("hidden", fxs.mode !== "manual");
}

function renderPositions() {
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
        <td class="num">${r.shares.toLocaleString("en-US", { maximumFractionDigits: 4 })}</td>
        <td class="num">${r.shares > 0 ? fmtMoney(r.avg_cost, r.currency, 2) : "—"}</td>
        <td class="num">${r.shares > 0 ? fmtMoney(r.cost_basis, r.currency, 2) : "—"}</td>
        <td class="num ${r.realized_pnl > 0 ? "pos" : r.realized_pnl < 0 ? "neg" : ""}">${r.realized_pnl !== 0 ? fmtSigned(r.realized_pnl, r.currency, 2) : "—"}</td>
        <td class="num ${r.dividends_net > 0 ? "pos" : ""}">${r.dividends_net > 0 ? fmtMoney(r.dividends_net, r.currency, 2) : "—"}</td>
        <td class="num">${fmtMoney(r.commissions, r.currency, 2)}</td>
      </tr>`)
    .join("");
}

const fmtShares = (n) => Number(n ?? 0).toLocaleString("en-US", { maximumFractionDigits: 4 });

function renderClosedDeals() {
  const cd = state.dashboard?.closed_deals;
  if (!cd) return;

  const { summary, stocks } = cd;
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

  document.querySelectorAll("#closedDealsTable th.sortable").forEach((th) => {
    const key = th.dataset.sort;
    const isActive = state.closedDealsSort.key === key;
    th.classList.toggle("sort-active", isActive);
    const existingArrow = th.querySelector(".sort-arrow");
    if (existingArrow) existingArrow.remove();
    if (isActive) {
      const arrow = document.createElement("span");
      arrow.className = "sort-arrow";
      arrow.textContent = state.closedDealsSort.dir === "asc" ? "▲" : "▼";
      th.appendChild(arrow);
    }
  });

  if (!stocks.length) {
    $("closedDealsTbody").innerHTML = `<tr><td colspan="11" style="text-align:center; color:var(--text-muted); padding:18px;">No closed buy-and-sell deals found in this period.</td></tr>`;
    $("closedDealsTfoot").innerHTML = "";
    return;
  }

  const { key, dir } = state.closedDealsSort;
  const mult = dir === "asc" ? 1 : -1;
  const sorted = [...stocks].sort((a, b) => {
    const av = a[key];
    const bv = b[key];
    if (av === bv) return 0;
    if (av === null || av === undefined) return 1;
    if (bv === null || bv === undefined) return -1;
    if (typeof av === "string") return av.localeCompare(bv) * mult;
    return (av - bv) * mult;
  });

  $("closedDealsTbody").innerHTML = sorted
    .map((s) => {
      const expanded = state.expandedDealTickers.has(s.ticker);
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

      const dealsHtml = [...s.deals]
        .reverse()
        .map((d) => {
          const dCls = d.realized_pnl > 0 ? "pos" : d.realized_pnl < 0 ? "neg" : "";
          const partialBadge = d.status === "partial" ? ` <span class="deal-status-badge status-partial">Partial Exit</span>` : "";
          const tradesRows = d.trades
            .map((t) => {
              const tValCls = t.value > 0 ? "pos" : t.value < 0 ? "neg" : "";
              const tPnlCls = t.pnl > 0 ? "pos" : t.pnl < 0 ? "neg" : "";
              const tPnlText = t.pnl !== null
                ? `<span class="${tPnlCls}">${fmtSigned(t.pnl, s.currency, 2)}${t.return_pct !== null ? ` (${fmtPct(t.return_pct)})` : ""}</span>`
                : "—";
              return `
                <tr>
                  <td>${escapeHtml(t.date_display)}</td>
                  <td><span class="category-badge category-${t.action}">${t.action}</span></td>
                  <td class="num">${fmtShares(t.quantity)}</td>
                  <td class="num">${t.exec_price !== null ? fmtMoney(t.exec_price, s.currency, 2) : "—"}</td>
                  <td class="num ${tValCls}">${t.value !== 0 ? fmtSigned(t.value, s.currency, 2) : "—"}</td>
                  <td class="num">${t.commission > 0 ? fmtMoney(t.commission, s.currency, 2) : "—"}</td>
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
                  Cost ${fmtMoney(d.total_cost, s.currency, 2)} &rarr; Proceeds ${fmtMoney(d.total_proceeds, s.currency, 2)} &bull;
                  <strong class="${dCls}">${fmtSigned(d.realized_pnl, s.currency, 2)}${d.return_pct !== null ? ` (${fmtPct(d.return_pct)})` : ""}</strong>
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
        })
        .join("");

      const openNote = s.is_currently_open
        ? `<div class="deal-open-note">Currently holding <strong>${fmtShares(s.current_open_shares)}</strong> open shares of ${escapeHtml(s.ticker)} (cost basis ${fmtMoney(s.current_open_cost_basis, s.currency, 2)}) — tracked in Reconstructed Holdings above and excluded from Closed Deals.</div>`
        : "";

      return `${mainRow}<tr class="deal-detail-row"><td colspan="11"><div class="deal-drawer">${dealsHtml}${openNote}</div></td></tr>`;
    })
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

function renderImportedFiles() {
  const files = state.dashboard.imported_files || [];
  $("importedFilesList").innerHTML = files.length
    ? files
        .map(
          (f) => `
          <div class="file-row">
            <div><strong>data/${escapeHtml(f.filename)}</strong> <span class="category-badge">${f.file_kind} • ${f.dominant_year}</span></div>
            <div class="file-meta">${f.row_count} rows (${f.min_date} → ${f.max_date})</div>
          </div>`
        )
        .join("")
    : `<div class="file-meta">No Excel files imported in data/ yet.</div>`;
}

function renderLedger(data) {
  setText(
    "ledgerCountSubtitle",
    `Showing ${data.count} transactions${!$("includeMemosCheck").checked && data.hidden_memo_count > 0 ? ` (${data.hidden_memo_count} non-cash internal tax memos hidden)` : ""}`
  );
  setText("includeMemosText", `Show tax memos (${data.hidden_memo_count})`);

  $("ledgerTbody").innerHTML = data.transactions
    .map((r) => {
      const usdFlow = r.category === "FX_CONVERSION" ? r.usd_cash_delta : r.fx_amount;
      return `
        <tr class="${r.is_non_cash_memo ? "memo-row" : ""}">
          <td>${r.date_display}</td>
          <td><span class="category-badge category-${r.category}">${r.category}</span></td>
          <td dir="rtl">${escapeHtml(r.op_type)}</td>
          <td dir="auto">${escapeHtml(r.security_name)}</td>
          <td>${escapeHtml(r.clean_ticker || r.symbol)}</td>
          <td class="num">${r.quantity !== 0 ? r.quantity.toLocaleString("en-US", { maximumFractionDigits: 2 }) : "—"}</td>
          <td class="num">${escapeHtml(r.execution_price_raw)}</td>
          <td>${r.currency === "USD" ? "$" : "₪"}</td>
          <td class="num">${r.total_commission > 0 ? fmtMoney(r.total_commission, r.currency, 2) : "—"}</td>
          <td class="num ${usdFlow > 0 ? "pos" : usdFlow < 0 ? "neg" : ""}">${usdFlow !== 0 ? fmtSigned(usdFlow, "USD", 2) : "—"}</td>
          <td class="num ${r.ils_amount > 0 ? "pos" : r.ils_amount < 0 ? "neg" : ""}">${r.ils_amount !== 0 ? fmtSigned(r.ils_amount, "ILS", 2) : "—"}</td>
          <td class="num">${fmtMoney(r.ils_balance, "ILS", 2)}</td>
        </tr>`;
    })
    .join("");
}

function formatImportSummary(body) {
  const lines = [];
  for (const item of body.imported || []) {
    const rename =
      item.original_filename && item.original_filename !== item.saved_filename
        ? `${item.original_filename} → data/${item.saved_filename}`
        : `data/${item.saved_filename}`;
    lines.push(`✓ ${rename} (${item.file_kind} ${item.dominant_year}, ${item.rows_imported} rows)`);
  }
  for (const item of body.failed || []) {
    lines.push(`✗ ${item.original_filename}: ${item.reason}`);
  }
  return lines.join("\n");
}

async function uploadFiles(fileList) {
  if (!fileList?.length) return;
  const form = new FormData();
  for (const f of fileList) form.append("files", f);

  showToast(`Uploading & syncing ${fileList.length} file(s) into data/…`);
  const resp = await fetch("/api/upload", { method: "POST", body: form });
  const body = await resp.json();
  if (!resp.ok) return showToast(body.detail || "Upload failed.", true);
  const summary = formatImportSummary(body);
  showToast(summary || "No files imported.", !body.imported?.length && body.failed?.length);
  await refreshAll();
}

function initEvents() {
  document.querySelectorAll("#currencyToggle button").forEach((btn) =>
    btn.addEventListener("click", () => {
      document.querySelectorAll("#currencyToggle button").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.currency = btn.dataset.cur;
      drawTimelineChart(state.dashboard, state.currency, state.showFxOverlay);
    })
  );

  $("showFxOverlayCheck").addEventListener("change", (e) => {
    state.showFxOverlay = e.target.checked;
    drawTimelineChart(state.dashboard, state.currency, state.showFxOverlay);
  });

  $("toggleUploadBtn").addEventListener("click", () => $("uploadPanel").classList.toggle("hidden"));

  const fileInput = $("fileInput");
  $("browseFilesBtn").addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", () => {
    uploadFiles(fileInput.files);
    fileInput.value = "";
  });

  const dropzone = $("dropzone");
  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("dragover");
  });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
  dropzone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropzone.classList.remove("dragover");
    uploadFiles(e.dataTransfer.files);
  });

  $("resyncDiskBtn").addEventListener("click", async () => {
    const resp = await fetch("/api/resync", { method: "POST" });
    if (resp.ok) {
      const b = await resp.json();
      const summary = formatImportSummary({ imported: b.synced, failed: b.failed });
      const prefix = `Re-scanned data/ (FX: ${b.fx_sync.status})`;
      showToast(summary ? `${prefix}\n${summary}` : prefix, !b.synced?.length && b.failed?.length);
      await refreshAll();
    }
  });

  $("syncBoiBtn").addEventListener("click", async () => {
    showToast("Refreshing official Bank of Israel USD/ILS rates…");
    const resp = await fetch("/api/sync-boi", { method: "POST" });
    const body = await resp.json();
    if (!resp.ok) return showToast(body.detail || "Bank of Israel sync failed.", true);
    showToast(`Synced ${body.fx_sync.fetched} daily rates from Bank of Israel.`);
    await refreshAll();
  });

  $("fxModeSelect").addEventListener("change", async (e) => {
    const mode = e.target.value;
    $("fxManualWrap").classList.toggle("hidden", mode !== "manual");
    await fetch("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ fx_spread_mode: mode }),
    });
    await loadDashboard();
  });

  $("saveFxBtn").addEventListener("click", async () => {
    const val = parseFloat($("fxManualInput").value || "0");
    await fetch("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ fx_spread_mode: "manual", fx_manual_agorot: val }),
    });
    showToast(`FX spread override set to ${val} agorot/$1.`);
    await loadDashboard();
  });

  $("toggleClosedBtn").addEventListener("click", () => {
    state.showClosedPositions = !state.showClosedPositions;
    renderPositions();
  });

  $("closedDealsTbody").addEventListener("click", (e) => {
    const row = e.target.closest("tr.deal-stock-row");
    if (!row) return;
    const ticker = row.dataset.ticker;
    if (state.expandedDealTickers.has(ticker)) {
      state.expandedDealTickers.delete(ticker);
    } else {
      state.expandedDealTickers.add(ticker);
    }
    renderClosedDeals();
  });

  document.querySelectorAll("#closedDealsTable th.sortable").forEach((th) =>
    th.addEventListener("click", () => {
      const key = th.dataset.sort;
      if (state.closedDealsSort.key === key) {
        state.closedDealsSort.dir = state.closedDealsSort.dir === "desc" ? "asc" : "desc";
      } else {
        state.closedDealsSort.key = key;
        state.closedDealsSort.dir = key === "ticker" ? "asc" : "desc";
      }
      renderClosedDeals();
    })
  );

  let searchTimer = null;
  $("ledgerSearch").addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(loadTransactions, 180);
  });
  $("ledgerCategory").addEventListener("change", loadTransactions);
  $("ledgerCurrency").addEventListener("change", loadTransactions);
  $("includeMemosCheck").addEventListener("change", loadTransactions);

  window.addEventListener("resize", () => drawTimelineChart(state.dashboard, state.currency, state.showFxOverlay));
  bindChartHover();
}

document.addEventListener("DOMContentLoaded", () => {
  initEvents();
  refreshAll();
});
