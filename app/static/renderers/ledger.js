import { $, escapeHtml, fmtMoney, fmtSigned, setText, showToast } from "../format.js";

export function renderImportedFiles(state) {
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

export function renderLedger(data) {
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

export function formatImportSummary(body) {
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

export async function uploadFiles(fileList, onComplete) {
  if (!fileList?.length) return;
  const form = new FormData();
  for (const f of fileList) form.append("files", f);

  showToast(`Uploading & syncing ${fileList.length} file(s) into data/…`);
  const resp = await fetch("/api/upload", { method: "POST", body: form });
  const body = await resp.json();
  if (!resp.ok) return showToast(body.detail || "Upload failed.", true);
  const summary = formatImportSummary(body);
  showToast(summary || "No files imported.", !body.imported?.length && body.failed?.length);
  await onComplete();
}
