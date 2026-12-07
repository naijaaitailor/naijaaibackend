from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.financial_ledger import FinancialPosting, FinancialTransaction
from app.models.marketplace_checkout import MarketplaceCheckout
from app.models.tailoring_pricing import TailoringQuotation
from app.models.wallet import Wallet


def financial_reconciliation_report(db: Session) -> dict:
    """Read-only comparison; this function never changes a balance or history row."""
    debit, credit = db.query(
        func.coalesce(func.sum(FinancialPosting.debit_kobo), 0),
        func.coalesce(func.sum(FinancialPosting.credit_kobo), 0),
    ).one()
    balances = {}
    for code, owner_id, debit_total, credit_total in db.query(
        FinancialPosting.account_code, FinancialPosting.owner_user_id,
        func.sum(FinancialPosting.debit_kobo), func.sum(FinancialPosting.credit_kobo),
    ).group_by(FinancialPosting.account_code, FinancialPosting.owner_user_id).all():
        balances[f"{code}:{owner_id}" if owner_id is not None else code] = int(credit_total - debit_total)

    wallet_posted = {
        owner_id: int(credit_total - debit_total)
        for owner_id, debit_total, credit_total in db.query(
            FinancialPosting.owner_user_id, func.sum(FinancialPosting.debit_kobo),
            func.sum(FinancialPosting.credit_kobo),
        ).filter(FinancialPosting.account_code == "customer_wallet_liability",
                 FinancialPosting.owner_user_id.is_not(None))
        .group_by(FinancialPosting.owner_user_id).all()
    }
    wallet_rows = db.query(Wallet).order_by(Wallet.id).all()
    wallet_discrepancies = [
        {"wallet_id": wallet.id, "user_id": wallet.user_id, "wallet_balance_kobo": wallet.balance_kobo,
         "ledger_balance_kobo": wallet_posted.get(wallet.user_id, 0),
         "difference_kobo": wallet.balance_kobo - wallet_posted.get(wallet.user_id, 0)}
        for wallet in wallet_rows if wallet.balance_kobo != wallet_posted.get(wallet.user_id, 0)
    ]

    paid_checkouts = db.query(MarketplaceCheckout).filter_by(status="success").all()
    missing_marketplace = [checkout.reference for checkout in paid_checkouts if not db.query(FinancialTransaction.id).filter_by(source_type="marketplace_checkout", source_id=checkout.id).first()]
    paid_quotes = db.query(TailoringQuotation).filter_by(status="paid").all()
    missing_tailoring = [quote.id for quote in paid_quotes if not db.query(FinancialTransaction.id).filter_by(source_type="tailoring_quotation", source_id=quote.id).first()]
    unallocated_wallet_payments = balances.get("unallocated_wallet_payment_clearing", 0)
    refund_liability = balances.get("customer_refund_liability", 0)
    issues = []
    if int(debit) != int(credit): issues.append("ledger_is_unbalanced")
    if wallet_discrepancies: issues.append("wallet_balances_do_not_match_ledger")
    if missing_marketplace: issues.append("paid_marketplace_checkouts_missing_ledger_entries")
    if missing_tailoring: issues.append("paid_tailoring_quotes_missing_ledger_entries")
    if unallocated_wallet_payments: issues.append("wallet_payments_need_order_allocation")
    if refund_liability: issues.append("verified_payments_awaiting_refund")
    return {
        "read_only": True,
        "currency": "NGN",
        "ledger_debits_kobo": int(debit),
        "ledger_credits_kobo": int(credit),
        "ledger_balanced": int(debit) == int(credit),
        "account_balances_kobo": balances,
        "wallet_count": len(wallet_rows),
        "wallet_discrepancies": wallet_discrepancies[:100],
        "missing_marketplace_ledger_references": missing_marketplace[:100],
        "missing_tailoring_ledger_quotation_ids": missing_tailoring[:100],
        "unallocated_wallet_payment_kobo": unallocated_wallet_payments,
        "refund_liability_kobo": refund_liability,
        "issue_codes": issues,
    }
