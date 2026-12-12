export const $ = (id) => document.getElementById(id);

export const setText = (id, text) => {
  $(id).textContent = text;
};

export const escapeHtml = (s) =>
  String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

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

export const fmtShares = (n) => Number(n ?? 0).toLocaleString("en-US", { maximumFractionDigits: 4 });

export function showToast(msg, isError = false) {
  const el = $("toastBanner");
  el.textContent = msg;
  el.classList.toggle("error", isError);
  el.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.add("hidden"), 5500);
}
