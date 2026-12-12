"""Broker commissions, custody fees, interest, FX spread, and taxes."""

import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from app.enums import Currency, FxSpreadMode, TransactionCategory, TransactionSubCategory
from app.fx import FX_RATE_DECIMALS, FxLookup


def _compute_cgt_for_year(tx_year_rows: list[sqlite3.Row], fx: FxLookup) -> dict[str, float]:
    paid_ils = paid_usd = refund_ils = refund_usd = accrued_ils = shields_ils = 0.0
    last_date = None

    for r in tx_year_rows:
        last_date = r["date_iso"]
        rate = fx.get(last_date)
        match r["sub_category"]:
            case TransactionSubCategory.CAPITAL_GAINS_TAX:
                amt = abs(float(r["ils_amount"]))
                paid_ils += amt
                paid_usd += amt / rate
            case TransactionSubCategory.TAX_REFUND:
                amt = float(r["ils_amount"])
                refund_ils += amt
                refund_usd += amt / rate
            case TransactionSubCategory.TAX_PAYABLE_ACCRUAL:
                accrued_ils += float(r["quantity"])
            case TransactionSubCategory.TAX_SHIELD_ACCRUAL:
                shields_ils += float(r["quantity"])

    settled_ils = round(paid_ils - refund_ils, 2)
    settled_usd = round(paid_usd - refund_usd, 2)
    net_shields = shields_ils - refund_ils
    pending_ils = max(0.0, round((accrued_ils - net_shields) - paid_ils, 2))
    unused_shield = max(0.0, round(net_shields - (accrued_ils - paid_ils), 2))
    end_rate = fx.get(last_date) if last_date else 3.35
    pending_usd = round(pending_ils / end_rate, 2) if end_rate else 0.0

    return {
        "paid_cash_ils": round(paid_ils, 2),
        "refund_cash_ils": round(refund_ils, 2),
        "settled_net_ils": settled_ils,
        "settled_net_usd": settled_usd,
        "accrued_payable_ils": round(accrued_ils, 2),
        "shields_accrued_ils": round(shields_ils, 2),
        "pending_unpaid_ils": pending_ils,
        "pending_unpaid_usd": pending_usd,
        "unused_shield_ils": unused_shield,
        "combined_ils": round(settled_ils + pending_ils, 2),
        "combined_usd": round(settled_usd + pending_usd, 2),
    }


def _compute_cgt_totals(tx_by_year: dict[int, list[sqlite3.Row]], fx: FxLookup) -> dict[str, float]:
    keys = (
        "paid_cash_ils",
        "refund_cash_ils",
        "settled_net_ils",
        "settled_net_usd",
        "accrued_payable_ils",
        "shields_accrued_ils",
        "pending_unpaid_ils",
        "pending_unpaid_usd",
        "unused_shield_ils",
        "combined_ils",
        "combined_usd",
    )
    cgt = dict.fromkeys(keys, 0.0)
    for yr_rows in tx_by_year.values():
        yr_cgt = _compute_cgt_for_year(yr_rows, fx)
        for k in keys:
            cgt[k] = round(cgt[k] + yr_cgt[k], 2)
    return cgt


@dataclass
class _FeeBucket:
    """Running total and count for a single ILS-billed fee category."""

    total_ils: float = 0.0
    total_usd: float = 0.0
    count: int = 0

    def add(self, amount_ils: float, rate: float) -> None:
        self.count += 1
        self.total_ils += amount_ils
        self.total_usd += amount_ils / rate

    def to_dict(self) -> dict[str, float | int]:
        return {"total_ils": round(self.total_ils, 2), "total_usd": round(self.total_usd, 2), "count": self.count}


@dataclass
class _CommissionAcc:
    """Running trade commission totals across ILS and USD trades."""

    ils_native: float = 0.0
    usd_native: float = 0.0
    total_ils: float = 0.0
    total_usd: float = 0.0
    trade_count: int = 0

    def to_dict(self) -> dict[str, float | int]:
        return {
            "ils_native": round(self.ils_native, 2),
            "usd_native": round(self.usd_native, 2),
            "total_ils": round(self.total_ils, 2),
            "total_usd": round(self.total_usd, 2),
            "trade_count": self.trade_count,
        }


@dataclass
class _DividendAcc:
    """Running gross dividend and withholding tax totals."""

    gross_usd: float = 0.0
    gross_ils: float = 0.0
    tax_usd: float = 0.0
    tax_ils: float = 0.0
    count: int = 0

    def to_dict(self) -> dict[str, float | int]:
        return {
            "usd_native": round(self.tax_usd, 2),
            "total_ils": round(self.tax_ils, 2),
            "total_usd": round(self.tax_usd, 2),
            "gross_dividends_usd": round(self.gross_usd, 2),
            "gross_dividends_ils": round(self.gross_ils, 2),
            "net_dividends_usd": round(self.gross_usd - self.tax_usd, 2),
            "net_dividends_ils": round(self.gross_ils - self.tax_ils, 2),
            "dividend_count": self.count,
        }


@dataclass
class _FxAcc:
    """Running USD/ILS conversion volume and BoI benchmark spread."""

    usd_vol: float = 0.0
    ils_vol: float = 0.0
    ref_cost_ils: float = 0.0
    boi_ils: float = 0.0
    boi_usd: float = 0.0
    count: int = 0

    def to_payload(self, fx_mode: str, manual_agorot: float, has_boi: bool) -> dict[str, Any]:
        manual_ils = self.usd_vol * (manual_agorot / 100.0)
        avg_exec = (self.ils_vol / self.usd_vol) if self.usd_vol > 0 else 0.0
        avg_ref = (self.ref_cost_ils / self.usd_vol) if self.usd_vol > 0 else 0.0
        manual_usd = (manual_ils / avg_ref) if avg_ref > 0 else 0.0
        active_fx_ils = round(self.boi_ils if fx_mode == FxSpreadMode.BOI else manual_ils, 2)
        active_fx_usd = round(self.boi_usd if fx_mode == FxSpreadMode.BOI else manual_usd, 2)
        return {
            "mode": fx_mode,
            "has_boi_rates": has_boi,
            "manual_agorot": manual_agorot,
            "active_ils": active_fx_ils,
            "active_usd": active_fx_usd,
            "boi_estimated_ils": round(self.boi_ils, 2),
            "manual_estimated_ils": round(manual_ils, 2),
            "usd_volume": round(self.usd_vol, 2),
            "ils_volume": round(self.ils_vol, 2),
            "avg_exec_rate": round(avg_exec, FX_RATE_DECIMALS),
            "avg_boi_rate": round(avg_ref, FX_RATE_DECIMALS),
            "boi_weighted_agorot": round(((self.boi_ils / self.usd_vol) * 100.0) if self.usd_vol > 0 else 0.0, 2),
            "conversion_count": self.count,
        }


@dataclass
class _CreditsAcc:
    """Running account referral bonuses and positive cash interest."""

    promo_bonus_ils: float = 0.0
    credit_interest_ils: float = 0.0

    def to_dict(self) -> dict[str, float]:
        return {
            "promo_bonus_ils": round(self.promo_bonus_ils, 2),
            "credit_interest_ils": round(self.credit_interest_ils, 2),
            "total_ils": round(self.promo_bonus_ils + self.credit_interest_ils, 2),
        }


@dataclass
class _BrokerDragAcc:
    """Mutable accumulators for brokerage fees, spreads, dividends, and credits."""

    comm: _CommissionAcc = field(default_factory=_CommissionAcc)
    handling: _FeeBucket = field(default_factory=_FeeBucket)
    debit_int: _FeeBucket = field(default_factory=_FeeBucket)
    credits: _CreditsAcc = field(default_factory=_CreditsAcc)
    div: _DividendAcc = field(default_factory=_DividendAcc)
    fx_acc: _FxAcc = field(default_factory=_FxAcc)
    tx_by_year: dict[int, list[sqlite3.Row]] = field(default_factory=lambda: defaultdict(list))

    def apply(self, row: sqlite3.Row, rate: float) -> None:
        """Accumulate fees, spreads, dividends, and credits from one ledger row."""
        self.tx_by_year[int(row["year"])].append(row)
        self._apply_commission(row, rate)
        match (row["category"], row["sub_category"]):
            case (TransactionCategory.HANDLING_FEE, _):
                self.handling.add(abs(float(row["ils_amount"])), rate)
            case (_, TransactionSubCategory.DEBIT_INTEREST):
                self.debit_int.add(abs(float(row["ils_amount"])), rate)
            case (_, TransactionSubCategory.CREDIT_INTEREST):
                self.credits.credit_interest_ils += float(row["ils_amount"])
            case (TransactionCategory.PROMO_BONUS, _):
                self.credits.promo_bonus_ils += float(row["ils_amount"])
            case (TransactionCategory.FX_CONVERSION, sub_category):
                self._apply_fx_conversion(row, sub_category, rate)
            case (TransactionCategory.DIVIDEND, _):
                self._apply_dividend(row, rate)
            case (_, TransactionSubCategory.DIVIDEND_TAX):
                self._apply_dividend_tax(row, rate)

    def _apply_commission(self, row: sqlite3.Row, rate: float) -> None:
        c_amt = float(row["total_commission"])
        if c_amt <= 0:
            return
        self.comm.trade_count += 1
        if row["currency"] == Currency.ILS:
            self.comm.ils_native += c_amt
            self.comm.total_ils += c_amt
            self.comm.total_usd += c_amt / rate
        else:
            self.comm.usd_native += c_amt
            self.comm.total_usd += c_amt
            self.comm.total_ils += c_amt * rate

    def _apply_fx_conversion(self, row: sqlite3.Row, sub_category: str, rate: float) -> None:
        usd_q, ils_v = abs(float(row["quantity"])), abs(float(row["ils_amount"]))
        fair = usd_q * rate
        spread = (ils_v - fair) if sub_category == TransactionSubCategory.BUY_USD else (fair - ils_v)
        self.fx_acc.count += 1
        self.fx_acc.usd_vol += usd_q
        self.fx_acc.ils_vol += ils_v
        self.fx_acc.ref_cost_ils += fair
        self.fx_acc.boi_ils += spread
        self.fx_acc.boi_usd += spread / rate

    def _apply_dividend(self, row: sqlite3.Row, rate: float) -> None:
        self.div.count += 1
        ref = float(row["execution_price"]) if (row["execution_price"] and row["execution_price"] > 0) else rate
        if row["currency"] == Currency.USD:
            d_usd = float(row["fx_amount"])
            self.div.gross_usd += d_usd
            self.div.gross_ils += d_usd * ref
        else:
            d_ils = float(row["ils_amount"])
            self.div.gross_ils += d_ils
            self.div.gross_usd += d_ils / rate

    def _apply_dividend_tax(self, row: sqlite3.Row, rate: float) -> None:
        ref = float(row["execution_price"]) if (row["execution_price"] and row["execution_price"] > 0) else rate
        if row["currency"] == Currency.USD:
            t_usd = abs(float(row["fx_amount"]))
            self.div.tax_usd += t_usd
            self.div.tax_ils += t_usd * ref
        else:
            t_ils = abs(float(row["ils_amount"]))
            self.div.tax_ils += t_ils
            self.div.tax_usd += t_ils / rate


def compute_broker_drag(
    scoped_tx: list[sqlite3.Row],
    fx: FxLookup,
    fx_mode: str,
    manual_agorot: float,
    profit_ils: float,
) -> dict[str, Any]:
    """Sum commissions, fees, interest, FX spread, dividend tax, and capital-gains tax."""
    acc = _BrokerDragAcc()
    for r in scoped_tx:
        acc.apply(r, fx.get(r["date_iso"]))

    fx_spread = acc.fx_acc.to_payload(fx_mode, manual_agorot, fx.has_boi)
    cgt = _compute_cgt_totals(acc.tx_by_year, fx)

    fees_ils = round(acc.comm.total_ils + acc.handling.total_ils + acc.debit_int.total_ils + fx_spread["active_ils"], 2)
    fees_usd = round(acc.comm.total_usd + acc.handling.total_usd + acc.debit_int.total_usd + fx_spread["active_usd"], 2)
    taxes_ils = round(acc.div.tax_ils + cgt["combined_ils"], 2)
    taxes_usd = round(acc.div.tax_usd + cgt["combined_usd"], 2)
    total_ils = round(fees_ils + taxes_ils, 2)
    total_usd = round(fees_usd + taxes_usd, 2)
    gross_pre_drag = round(profit_ils + total_ils, 2)

    return {
        "total_drag_ils": total_ils,
        "total_drag_usd": total_usd,
        "fees_total_ils": fees_ils,
        "fees_total_usd": fees_usd,
        "taxes_total_ils": taxes_ils,
        "taxes_total_usd": taxes_usd,
        "gross_pre_drag_profit_ils": gross_pre_drag,
        "drag_pct_of_gross_profit": round((total_ils / gross_pre_drag) * 100.0, 1) if gross_pre_drag > 0 else None,
        "commissions": acc.comm.to_dict(),
        "handling_fees": acc.handling.to_dict(),
        "debit_interest": acc.debit_int.to_dict(),
        "fx_spread": fx_spread,
        "dividend_tax": acc.div.to_dict(),
        "capital_gains_tax": cgt,
        "account_credits": acc.credits.to_dict(),
    }
