import { bindChartHover, drawTimelineChart } from "./chart.js";
import { $, showToast } from "./format.js";
import { formatImportSummary, renderImportedFiles, renderLedger, uploadFiles } from "./renderers/ledger.js";
import { renderBrokerDrag, renderKpis, renderProfitAttribution, renderYearTabs } from "./renderers/overview.js";
import { renderClosedDeals, renderPositions } from "./renderers/positions.js";

const state = {
  year: "",
  currency: "ILS",
  showFxOverlay: true,
  showClosedPositions: false,
  expandedDealTickers: new Set(),
  closedDealsSort: { key: "last_closed_date_iso", dir: "desc" },
  dashboard: null,
};

async function refreshAll() {
  await Promise.all([loadDashboard(), loadTransactions()]);
}

async function loadDashboard() {
  const resp = await fetch(`/api/dashboard${state.year ? `?year=${encodeURIComponent(state.year)}` : ""}`);
  if (!resp.ok) return showToast("Failed to load dashboard metrics.", true);

  state.dashboard = await resp.json();
  renderYearTabs(state, refreshAll);
  renderKpis(state);
  renderProfitAttribution(state);
  renderBrokerDrag(state);
  renderPositions(state);
  renderClosedDeals(state);
  renderImportedFiles(state);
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
    uploadFiles(fileInput.files, refreshAll);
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
    uploadFiles(e.dataTransfer.files, refreshAll);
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

  $("syncSparkBtn").addEventListener("click", async () => {
    const btn = $("syncSparkBtn");
    btn.disabled = true;
    showToast("Syncing from IBI SPARK (may take ~15s on first run)…");
    try {
      const resp = await fetch("/api/spark/sync", { method: "POST" });
      const body = await resp.json().catch(() => ({}));
      if (!resp.ok) return showToast(body.detail || "SPARK sync failed.", true);
      const yrs = body.years_synced?.length ? body.years_synced.join(", ") : "none";
      const skipped = body.years_skipped?.length ? `; skipped existing: ${body.years_skipped.join(", ")}` : "";
      const summary = formatImportSummary({ imported: body.synced, failed: body.failed });
      const msg = `Synced SPARK (${yrs}${skipped})`;
      showToast(summary ? `${msg}\n${summary}` : msg, Boolean(body.failed?.length));
      await refreshAll();
    } catch (err) {
      showToast(`SPARK sync failed: ${err.message}`, true);
    } finally {
      btn.disabled = false;
    }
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
    renderPositions(state);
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
    renderClosedDeals(state);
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
      renderClosedDeals(state);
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
