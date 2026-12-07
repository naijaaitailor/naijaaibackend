from collections import defaultdict

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.financial_ledger import FinancialPosting, FinancialTransaction


def post_balanced_transaction(
    db: Session, *, reference: str, idempotency_key: str, source_type: str,
    source_id: int | None, description: str, postings: list[dict], metadata: dict | None = None,
) -> FinancialTransaction:
    """Add one immutable, balanced journal transaction inside the caller's DB transaction."""
    if not reference or len(reference) > 120 or not idempotency_key or len(idempotency_key) > 160:
        raise HTTPException(422, "A valid financial reference and idempotency key are required.")
    normalized = []
    debit_total = credit_total = 0
    for line in postings:
        account = str(line["account_code"])
        debit, credit = int(line.get("debit_kobo", 0)), int(line.get("credit_kobo", 0))
        owner = line.get("owner_user_id")
        if not account or min(debit, credit) < 0 or (debit > 0) == (credit > 0):
            raise HTTPException(422, "Each financial posting must contain exactly one positive side.")
        normalized.append((account, owner, debit, credit))
        debit_total += debit
        credit_total += credit
    if len(normalized) < 2 or debit_total <= 0 or debit_total != credit_total:
        raise HTTPException(422, "Financial transactions must have equal positive debits and credits.")
    normalized.sort(key=lambda line: (line[0], line[1] or 0, line[2], line[3]))
    existing = db.query(FinancialTransaction).filter(
        (FinancialTransaction.idempotency_key == idempotency_key) |
        (FinancialTransaction.reference == reference)
    ).with_for_update().first()
    if existing:
        old = sorted((p.account_code, p.owner_user_id, p.debit_kobo, p.credit_kobo) for p in existing.postings)
        if existing.idempotency_key != idempotency_key or existing.reference != reference or old != normalized:
            raise HTTPException(409, "Financial reference or idempotency key was reused with different accounting entries.")
        return existing
    row = FinancialTransaction(reference=reference, idempotency_key=idempotency_key,
        source_type=source_type, source_id=source_id, description=description[:255], metadata_json=metadata)
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
            db.add_all([FinancialPosting(transaction_id=row.id, account_code=account, owner_user_id=owner,
                debit_kobo=debit, credit_kobo=credit) for account, owner, debit, credit in normalized])
            db.flush()
        return row
    except IntegrityError:
        existing = db.query(FinancialTransaction).filter(
            (FinancialTransaction.idempotency_key == idempotency_key) |
            (FinancialTransaction.reference == reference)
        ).first()
        if existing:
            old = sorted((p.account_code, p.owner_user_id, p.debit_kobo, p.credit_kobo) for p in existing.postings)
            if existing.idempotency_key == idempotency_key and existing.reference == reference and old == normalized:
                return existing
        raise HTTPException(409, "Financial reference or idempotency key is already in use.")


def account_balance_kobo(db: Session, account_code: str, owner_user_id: int | None = None) -> int:
    query = db.query(
        func.coalesce(func.sum(FinancialPosting.credit_kobo - FinancialPosting.debit_kobo), 0)
    ).filter(FinancialPosting.account_code == account_code)
    query = query.filter(FinancialPosting.owner_user_id.is_(None)) if owner_user_id is None else query.filter(FinancialPosting.owner_user_id == owner_user_id)
    return int(query.scalar() or 0)


def record_order_payment_allocation(db: Session, *, payment_reference: str, customer_id: int,
                                    allocations: list[dict], payment_method: str, source_type: str,
                                    source_id: int, total_kobo: int, processing_fee_kobo: int = 0) -> None:
    """Record receipt and split gross into provider payable and platform commission."""
    cash_account = "customer_wallet_liability" if payment_method == "wallet" else "paystack_clearing"
    post_balanced_transaction(db, reference=f"{payment_reference}:receipt",
        idempotency_key=f"{source_type}:{source_id}:receipt", source_type=source_type, source_id=source_id,
        description=f"Verified {payment_method} receipt {payment_reference}", postings=[
            {"account_code": cash_account, "owner_user_id": customer_id, "debit_kobo": total_kobo},
            {"account_code": "pending_order_funds", "credit_kobo": total_kobo},
        ], metadata={"payment_reference": payment_reference, "payment_method": payment_method})
    postings = [{"account_code": "pending_order_funds", "debit_kobo": total_kobo}]
    allocated = 0
    for allocation in allocations:
        gross, commission = int(allocation["gross_kobo"]), int(allocation["commission_kobo"])
        net = gross - commission
        if gross <= 0 or commission < 0 or net < 0:
            raise HTTPException(409, "Invalid frozen commission allocation.")
        allocated += gross
        postings.append({"account_code": "provider_pending_earnings", "owner_user_id": allocation["provider_user_id"], "credit_kobo": net})
        if commission:
            postings.append({"account_code": "platform_pending_commission", "credit_kobo": commission})
    if allocated != total_kobo:
        raise HTTPException(409, "Payment allocation does not equal the verified customer payment.")
    post_balanced_transaction(db, reference=f"{payment_reference}:allocation",
        idempotency_key=f"{source_type}:{source_id}:allocation", source_type=source_type, source_id=source_id,
        description=f"Allocate verified payment {payment_reference}", postings=postings,
        metadata={"provider_count": len(allocations)})
    if payment_method == "paystack" and processing_fee_kobo:
        record_paystack_processing_fee(db, reference=payment_reference, source_type=source_type,
            source_id=source_id, fee_kobo=processing_fee_kobo)


def record_unallocated_external_payment(db: Session, *, reference: str, source_type: str,
                                        source_id: int, amount_kobo: int, reason: str) -> None:
    """Book a verified external receipt that cannot safely be applied to an order."""
    post_balanced_transaction(db, reference=f"{reference}:unallocated", idempotency_key=f"{source_type}:{source_id}:unallocated",
        source_type=source_type, source_id=source_id, description="Verified receipt awaiting refund/reconciliation", postings=[
            {"account_code": "paystack_clearing", "debit_kobo": amount_kobo},
            {"account_code": "customer_refund_liability", "credit_kobo": amount_kobo},
        ], metadata={"payment_reference": reference, "reason": reason})


def record_wallet_funding(db: Session, *, reference: str, transaction_id: int,
                          owner_user_id: int, amount_kobo: int) -> None:
    post_balanced_transaction(db, reference=f"{reference}:wallet-funding",
        idempotency_key=f"wallet-funding:{transaction_id}", source_type="wallet_funding",
        source_id=transaction_id, description="Verified Paystack wallet funding", postings=[
            {"account_code": "paystack_clearing", "debit_kobo": amount_kobo},
            {"account_code": "customer_wallet_liability", "owner_user_id": owner_user_id, "credit_kobo": amount_kobo},
        ], metadata={"payment_reference": reference})


def record_paystack_processing_fee(db: Session, *, reference: str, source_type: str,
                                   source_id: int, fee_kobo: int) -> None:
    if fee_kobo < 0:
        raise HTTPException(409, "Paystack processing fee cannot be negative.")
    if fee_kobo == 0:
        return
    post_balanced_transaction(db, reference=f"{reference}:processing-fee",
        idempotency_key=f"{source_type}:{source_id}:processing-fee", source_type=source_type,
        source_id=source_id, description="Verified Paystack processing fee", postings=[
            {"account_code": "payment_processing_fee_expense", "debit_kobo": fee_kobo},
            {"account_code": "paystack_clearing", "credit_kobo": fee_kobo},
        ], metadata={"payment_reference": reference, "fee_kobo": fee_kobo})


def record_wallet_expense(db: Session, *, reference: str, source_type: str,
                          source_id: int, owner_user_id: int, amount_kobo: int,
                          revenue_account: str, description: str) -> None:
    post_balanced_transaction(db, reference=f"{reference}:journal",
        idempotency_key=f"{source_type}:{source_id}:journal", source_type=source_type,
        source_id=source_id, description=description, postings=[
            {"account_code": "customer_wallet_liability", "owner_user_id": owner_user_id, "debit_kobo": amount_kobo},
            {"account_code": revenue_account, "credit_kobo": amount_kobo},
        ], metadata={"wallet_reference": reference})


def release_provider_earnings(db: Session, *, source_type: str, source_id: int,
                              provider_user_id: int, net_kobo: int, commission_kobo: int,
                              payment_source_type: str | None = None,
                              payment_source_id: int | None = None) -> FinancialTransaction:
    """Move order-specific pending payable and commission into available/earned balances once."""
    gross = int(net_kobo) + int(commission_kobo)
    if gross <= 0:
        raise HTTPException(409, "No positive eligible earnings are available to release.")
    existing_release = db.query(FinancialTransaction).filter_by(idempotency_key=f"release:{source_type}:{source_id}").first()
    if existing_release:
        return existing_release
    if payment_source_type is None:
        payment_source_type, payment_source_id = source_type, source_id
    payment_allocation = db.query(FinancialTransaction.id).filter_by(
        source_type=payment_source_type, source_id=payment_source_id
    ).filter(FinancialTransaction.idempotency_key.like("%:allocation")).first()
    if payment_allocation is None:
        raise HTTPException(409, "The payment has no verified ledger allocation; earnings cannot be released.")
    if account_balance_kobo(db, "provider_pending_earnings", provider_user_id) < net_kobo:
        raise HTTPException(409, "Pending provider liability is insufficient for this release.")
    if account_balance_kobo(db, "platform_pending_commission") < commission_kobo:
        raise HTTPException(409, "Pending commission liability is insufficient for this release.")
    from app.models.provider_finance import ProviderReceivable
    receivables = db.query(ProviderReceivable).filter_by(provider_user_id=provider_user_id, status="approved").filter(
        ProviderReceivable.outstanding_amount_kobo > 0).order_by(ProviderReceivable.created_at, ProviderReceivable.id).with_for_update().all()
    recovery_left = min(net_kobo, sum(r.outstanding_amount_kobo for r in receivables))
    postings = [{"account_code": "provider_pending_earnings", "owner_user_id": provider_user_id, "debit_kobo": net_kobo}]
    recovered = recovery_left
    for receivable in receivables:
        if not recovery_left:
            break
        take = min(receivable.outstanding_amount_kobo, recovery_left)
        postings.append({"account_code": "provider_recovery_receivable", "owner_user_id": provider_user_id, "credit_kobo": take})
        receivable.outstanding_amount_kobo -= take
        if not receivable.outstanding_amount_kobo:
            receivable.status = "recovered"
        recovery_left -= take
    if net_kobo - recovered:
        postings.append({"account_code": "provider_available_earnings", "owner_user_id": provider_user_id, "credit_kobo": net_kobo - recovered})
    if commission_kobo:
        postings.extend([
            {"account_code": "platform_pending_commission", "debit_kobo": commission_kobo},
            {"account_code": "platform_earned_commission", "credit_kobo": commission_kobo},
        ])
    return post_balanced_transaction(db, reference=f"release:{source_type}:{source_id}",
        idempotency_key=f"release:{source_type}:{source_id}", source_type=source_type,
        source_id=source_id, description=f"Release completed {source_type} earnings", postings=postings)
