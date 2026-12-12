import { $, fmtMoney, fmtPct, fmtSigned, setText } from "../format.js";

export function renderYearTabs(state, onSelectYear) {
  const wrap = $("yearTabs");
  const items = ["", ...(state.dashboard.available_years || []).map(String)];
  wrap.innerHTML = items
    .map((val) => `<button class="seg-btn ${state.year === val ? "active" : ""}" data-year="${val}" type="button">${val || "All Time"}</button>`)
    .join("");
  wrap.querySelectorAll("button").forEach((btn) =>
    btn.addEventListener("click", () => {
      state.year = btn.dataset.year;
      onSelectYear();
    })
  );
}

export function renderKpis(state) {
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

export function renderProfitAttribution(state) {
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

export function renderBrokerDrag(state) {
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
    ["Capital Gains Tax (מס רווחי הון)", "TAX", cgt.combined_ils, `${fmtMoney(cgt.settled_net_ils, "ILS", 2)} already paid (net of ${fmtMoney(cgt.refund_cash_ils, "ILS", 2)} refund) + ${fmtMoney(cgt.pending_unpaid_ils, "ILS", 2)} accrued unpaid`],
    ['Currency Conversion Spread (מרווח המרת מט"ח)', "FEE", fxs.active_ils, fxSub],
    ["Buy & Sell Commissions (עמלות מסחר)", "FEE", comm.total_ils, `${comm.trade_count} trades: ${fmtMoney(comm.usd_native, "USD", 2)} on US stocks + ${fmtMoney(comm.ils_native, "ILS", 2)} on TASE ETFs`],
    ["Dividend Withholding Tax (מס דיבידנד 25%)", "TAX", divt.total_ils, `${fmtMoney(divt.usd_native, "USD", 2)} withheld from ${fmtMoney(divt.gross_dividends_usd, "USD", 2)} dividends (${fmtMoney(divt.net_dividends_usd, "USD", 2)} kept net)`],
    ["Monthly Account Fees (דמי טיפול)", "FEE", hand.total_ils, `${hand.count} monthly IBI account custody charges`],
    ["Overdraft Interest (ריבית חובה)", "FEE", dint.total_ils, `${dint.count} small charges when ILS cash briefly went negative during settlement`],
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
