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

const BUTTON_LOADING_MIN_MS = 450;

/** Run async work with a spinner on a button until finished (minimum visible loading time). */
export async function runWithButtonLoading(btn, loadingText, fn) {
  const idleText = btn.textContent;
  const started = performance.now();
  btn.disabled = true;
  btn.classList.add("is-loading");
  btn.setAttribute("aria-busy", "true");
  btn.textContent = loadingText;
  try {
    await fn();
  } finally {
    const remain = BUTTON_LOADING_MIN_MS - (performance.now() - started);
    if (remain > 0) await new Promise((resolve) => setTimeout(resolve, remain));
    btn.classList.remove("is-loading");
    btn.removeAttribute("aria-busy");
    btn.disabled = false;
    btn.textContent = idleText;
  }
}
