"""Shared domain StrEnums across the IBI brokerage tracker."""

from enum import StrEnum


class TransactionCategory(StrEnum):
    """Normalized IBI ledger transaction categories."""

    DEPOSIT = "DEPOSIT"
    WITHDRAWAL = "WITHDRAWAL"
    BUY = "BUY"
    SELL = "SELL"
    FX_CONVERSION = "FX_CONVERSION"
    DIVIDEND = "DIVIDEND"
    TAX = "TAX"
    HANDLING_FEE = "HANDLING_FEE"
    INTEREST = "INTEREST"
    STOCK_SPLIT = "STOCK_SPLIT"
    PROMO_BONUS = "PROMO_BONUS"
    TAX_MEMO = "TAX_MEMO"
    OTHER = "OTHER"


class TransactionSubCategory(StrEnum):
    """Normalized IBI ledger transaction sub-categories."""

    US_BUY = "US_BUY"
    US_SELL = "US_SELL"
    TASE_BUY = "TASE_BUY"
    TASE_SELL = "TASE_SELL"
    ILS_BUY = "ILS_BUY"
    ILS_SELL = "ILS_SELL"
    BONUS_SPLIT_SHARES = "BONUS_SPLIT_SHARES"
    ILS_BANK_DEPOSIT = "ILS_BANK_DEPOSIT"
    ILS_BANK_WITHDRAWAL = "ILS_BANK_WITHDRAWAL"
    USD_WIRE_DEPOSIT = "USD_WIRE_DEPOSIT"
    USD_WIRE_WITHDRAWAL = "USD_WIRE_WITHDRAWAL"
    ILS_DEPOSIT = "ILS_DEPOSIT"
    ILS_WITHDRAWAL = "ILS_WITHDRAWAL"
    BUY_USD = "BUY_USD"
    SELL_USD = "SELL_USD"
    CAPITAL_GAINS_TAX = "CAPITAL_GAINS_TAX"
    TAX_REFUND = "TAX_REFUND"
    DIVIDEND_TAX = "DIVIDEND_TAX"
    TAX_PAYABLE_ACCRUAL = "TAX_PAYABLE_ACCRUAL"
    TAX_SHIELD_ACCRUAL = "TAX_SHIELD_ACCRUAL"
    FUTURE_TAX_MEMO = "FUTURE_TAX_MEMO"
    INTERNAL_TAX_MEMO = "INTERNAL_TAX_MEMO"
    INTERNAL_MEMO = "INTERNAL_MEMO"
    MONTHLY_CUSTODY_FEE = "MONTHLY_CUSTODY_FEE"
    US_DIVIDEND = "US_DIVIDEND"
    ILS_DIVIDEND = "ILS_DIVIDEND"
    DEBIT_INTEREST = "DEBIT_INTEREST"
    CREDIT_INTEREST = "CREDIT_INTEREST"
    REFERRAL_BONUS = "REFERRAL_BONUS"
    UNCLASSIFIED = "UNCLASSIFIED"


class Currency(StrEnum):
    """Supported brokerage account currencies."""

    ILS = "ILS"
    USD = "USD"


class Market(StrEnum):
    """Security trading venues."""

    TASE = "TASE"
    US = "US"


class DealStatus(StrEnum):
    """Completion state of a reconstructed buy/sell cycle."""

    CLOSED = "closed"
    PARTIAL = "partial"


class ValuationMode(StrEnum):
    """Portfolio valuation method used to compute performance."""

    PORTFOLIO_MTM = "portfolio_mtm"
    LEDGER_COST_BASIS = "ledger_cost_basis"
    EMPTY = "empty"


class FxSpreadMode(StrEnum):
    """FX conversion markup calculation mode."""

    BOI = "boi"
    MANUAL = "manual"


class FxSource(StrEnum):
    """Origin of cached or active USD/ILS exchange rates."""

    BOI = "boi"
    LOCAL_IBI_FILES = "local_ibi_files"
    IBI_REF = "ibi_ref"
    IBI_FX_IMPLIED = "ibi_fx_implied"
