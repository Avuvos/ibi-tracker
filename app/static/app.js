import { bindChartHover, drawTimelineChart, fmtMoney, fmtPct, fmtSigned } from "./chart.js";

const state = {
  year: "",
  currency: "ILS",
  showClosedPositions: false,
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
  if (!resp.ok) {
    showToast("Failed to load dashboard metrics.", true);
    return;
  }
  state.dashboard = await resp.json();
  renderYearTabs();
  renderKpis();
  renderBrokerDrag();
  renderPositions();
  renderImportedFiles();
  drawTimelineChart(state.dashboard, state.currency);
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
  const fxSrc = fx_source === "boi" ? "BoI שער יציג" : "Local IBI File FX (0 API calls)";

  setText(
    "asOfSubtitle",
    `${state.year ? `Year ${state.year}` : "All Time"} • ${isCost ? "Cost-Basis Mode" : "Mark-to-Market"} as of ${pf.as_of_date} • ${fxSrc}: ₪${pf.latest_usd_ils.toFixed(4)}/$`
  );

  // 1. Net Bank Transfers
  setText("kpiTransfersIls", fmtMoney(tr.net_transfers_ils, "ILS"));
  setText("kpiTransfersUsd", `${fmtMoney(tr.net_transfers_usd, "USD")} historical USD equivalent`);
  const usdWire = tr.usd_wire_deposits_usd > 0 ? ` + ${fmtMoney(tr.usd_wire_deposits_usd, "USD")} wire (${fmtMoney(tr.usd_wire_deposits_ils, "ILS")})` : "";
  const wdPart = tr.withdrawals_ils > 0 ? ` − ${fmtMoney(tr.withdrawals_ils, "ILS")} withdrawn` : "";
  setText("kpiTransfersMeta", `${fmtMoney(tr.ils_bank_deposits_ils, "ILS")} ILS bank${usdWire}${wdPart} (${tr.deposit_count} deposits)`);

  // 2. Portfolio Value
  setText("kpiPortfolioLabel", isCost ? "Holdings Cost Basis + Cash (No portfolio_YYYY.xlsx)" : "Portfolio Value vs. Capital Base");
  setText("kpiPortfolioIls", fmtMoney(pf.ending_value_ils, "ILS"));
  setText("kpiPortfolioUsd", `${fmtMoney(pf.ending_value_usd, "USD")} (@ ₪${pf.latest_usd_ils.toFixed(3)})`);
  setText(
    "kpiPortfolioMeta",
    state.year && pf.starting_value_ils > 0
      ? `Start ${fmtMoney(pf.starting_value_ils, "ILS")} + Net Transfers ${fmtMoney(tr.net_transfers_ils, "ILS")} = Base ${fmtMoney(pf.capital_base_ils, "ILS")}`
      : `Net Invested Capital Base: ${fmtMoney(pf.capital_base_ils, "ILS")} (${fmtMoney(pf.capital_base_usd, "USD")})`
  );

  // 3. Net Profit / Loss
  setText("kpiProfitLabel", isCost ? "Realized & Dividend Net P&L (Cost-Basis Mode)" : "Overall Net Profit / Loss");
  const pIls = $("kpiProfitIls");
  pIls.textContent = `${fmtSigned(pf.profit_ils, "ILS")} (${fmtPct(pf.simple_roi_ils_pct)})`;
  pIls.className = `kpi-primary ${pf.profit_ils >= 0 ? "pos" : "neg"}`;

  const pUsd = $("kpiProfitUsd");
  pUsd.textContent = `${fmtSigned(pf.profit_usd, "USD")} (${fmtPct(pf.simple_roi_usd_pct)} in USD)`;
  pUsd.className = `kpi-secondary ${pf.profit_usd >= 0 ? "pos" : "neg"}`;
  setText("kpiProfitMeta", pf.twr_pct !== null ? `Time-Weighted Return (נומינלית מצטברת): ${fmtPct(pf.twr_pct)}` : "Upload portfolio_YYYY.xlsx for daily mark-to-market TWR");

  // 4. Broker Drag
  setText("kpiDragIls", fmtMoney(bd.total_drag_ils, "ILS"));
  setText("kpiDragUsd", `Fees ${fmtMoney(bd.fees_total_ils, "ILS")} • Taxes ${fmtMoney(bd.taxes_total_ils, "ILS")}`);
  setText(
    "kpiDragMeta",
    bd.drag_pct_of_gross_profit !== null
      ? `${bd.drag_pct_of_gross_profit}% of ${fmtMoney(bd.gross_pre_drag_profit_ils, "ILS")} pre-drag gross profit`
      : `Equivalent to ${fmtMoney(bd.total_drag_usd, "USD")}`
  );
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
      ? `${fxs.conversion_count} conversions (${fmtMoney(fxs.usd_volume, "USD")} → ${fmtMoney(fxs.ils_volume, "ILS")}) • Avg exec ₪${fxs.avg_exec_rate.toFixed(4)} @ ${fxs.manual_agorot} ag/$`
      : `${fxs.conversion_count} conversions (${fmtMoney(fxs.usd_volume, "USD")} → ${fmtMoney(fxs.ils_volume, "ILS")}) • Avg ${fxs.avg_exec_rate.toFixed(4)} vs ref ${fxs.avg_boi_rate.toFixed(4)} (${fxs.boi_weighted_agorot} ag/$)`
    : "No FX conversions in scope";

  const items = [
    ["Capital Gains Tax (מס רווחי הון)", "TAX", cgt.combined_ils, `Settled cash: ${fmtMoney(cgt.settled_net_ils, "ILS", 2)} (paid ${fmtMoney(cgt.paid_cash_ils, "ILS", 2)} − זיכוי ${fmtMoney(cgt.refund_cash_ils, "ILS", 2)}) + Pending מס לשלם: ${fmtMoney(cgt.pending_unpaid_ils, "ILS", 2)} • מגן מס: ${fmtMoney(cgt.shields_accrued_ils, "ILS", 2)}`],
    ["FX Conversion Spread (מרווח מט\"ח)", "FEE", fxs.active_ils, fxSub],
    ["Trade Commissions (עמלות מסחר)", "FEE", comm.total_ils, `${comm.trade_count} trades: ${fmtMoney(comm.usd_native, "USD", 2)} US + ${fmtMoney(comm.ils_native, "ILS", 2)} TASE`],
    ["Dividend Withholding Tax (מס דיבידנד)", "TAX", divt.total_ils, `${fmtMoney(divt.usd_native, "USD", 2)} withheld (25%) from ${fmtMoney(divt.gross_dividends_usd, "USD", 2)} gross → ${fmtMoney(divt.net_dividends_usd, "USD", 2)} net (${divt.dividend_count} payouts)`],
    ["Monthly Handling Fees (דמי טיפול)", "FEE", hand.total_ils, `${hand.count} monthly custody charges`],
    ["Overdraft / Margin Interest (ריבית חובה)", "FEE", dint.total_ils, `${dint.count} temporary negative ILS balance charges`],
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

  $("fxModeSelect").value = fxs.mode;
  $("fxManualInput").value = fxs.manual_agorot;
  $("fxManualWrap").classList.toggle("hidden", fxs.mode !== "manual");

  const cr = bd.account_credits;
  setText(
    "accountCreditsNote",
    cr.total_ils > 0
      ? `Account Credits (counted in profit, excluded from deposits): Referral bonus ${fmtMoney(cr.promo_bonus_ils, "ILS", 2)} + Credit interest ${fmtMoney(cr.credit_interest_ils, "ILS", 2)}`
      : ""
  );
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

function renderImportedFiles() {
  const files = state.dashboard.imported_files || [];
  $("importedFilesList").innerHTML = files.length
    ? files
        .map(
          (f) => `
          <div class="file-row">
            <div><strong>data/${escapeHtml(f.filename)}</strong> <span class="cat-badge">${f.file_kind} • ${f.dominant_year}</span></div>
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
          <td><span class="cat-badge cat-${r.category}">${r.category}</span></td>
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

async function uploadFiles(fileList) {
  if (!fileList?.length) return;
  const form = new FormData();
  for (const f of fileList) form.append("files", f);

  showToast(`Uploading & syncing ${fileList.length} file(s) into data/…`);
  const resp = await fetch("/api/upload", { method: "POST", body: form });
  const body = await resp.json();
  if (!resp.ok) {
    showToast(body.detail || "Upload failed.", true);
    return;
  }
  showToast(`Synced: ${body.imported.map((i) => `data/${i.saved_filename} (${i.rows_imported} rows)`).join(", ")}`);
  await refreshAll();
}

function initEvents() {
  document.querySelectorAll("#currencyToggle button").forEach((btn) =>
    btn.addEventListener("click", () => {
      document.querySelectorAll("#currencyToggle button").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.currency = btn.dataset.cur;
      drawTimelineChart(state.dashboard, state.currency);
    })
  );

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
    if ((await fetch("/api/resync", { method: "POST" })).ok) {
      showToast("Re-scanned data/ folder (local FX rates updated, 0 external API calls).");
      await refreshAll();
    }
  });

  $("syncBoiBtn").addEventListener("click", async () => {
    showToast("Syncing official Bank of Israel USD/ILS rates…");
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
    showToast(`FX spread set to ${val} agorot/$1 (zero external API calls).`);
    await loadDashboard();
  });

  $("toggleClosedBtn").addEventListener("click", () => {
    state.showClosedPositions = !state.showClosedPositions;
    renderPositions();
  });

  let searchTimer = null;
  $("ledgerSearch").addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(loadTransactions, 180);
  });
  $("ledgerCategory").addEventListener("change", loadTransactions);
  $("ledgerCurrency").addEventListener("change", loadTransactions);
  $("includeMemosCheck").addEventListener("change", loadTransactions);

  window.addEventListener("resize", () => drawTimelineChart(state.dashboard, state.currency));
  bindChartHover();
}

document.addEventListener("DOMContentLoaded", () => {
  initEvents();
  refreshAll();
});
