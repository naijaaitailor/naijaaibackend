import secrets
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.commission import CommissionRecord
from app.models.financial_ledger import FinancialRefund, FinancialTransaction
from app.models.provider_finance import ProviderReceivable
from app.models.marketplace import Order
from app.models.marketplace_checkout import MarketplaceCheckout, MarketplaceCheckoutOrder
from app.models.tailor import Tailor
from app.models.tailoring_pricing import TailoringQuotation
from app.models.tailoring_request import TailoringRequest
from app.models.user import User
from app.models.wallet import Wallet
from app.models.wallet_transaction import WalletTransaction
from app.services.commission_service import apply_refund_adjustment
from app.services.financial_ledger_service import account_balance_kobo, post_balanced_transaction
from app.services.paystack_service import paystack_request, paystack_request_data, require_paystack_key


ACTIVE_REFUND_STATUSES = ("requested", "approved", "provider_pending", "succeeded")


def create_refund_request(db: Session, *, source_type: str, source_id: int, customer_id: int,
                          amount_kobo: int, idempotency_key: str, reason: str) -> FinancialRefund:
    if source_type == "marketplace_order":
        order = db.query(Order).filter_by(id=source_id, customer_id=customer_id).with_for_update().first()
        link = db.query(MarketplaceCheckoutOrder).filter_by(order_id=source_id).first()
        checkout = db.query(MarketplaceCheckout).filter_by(id=link.checkout_id).with_for_update().first() if link else None
        if order is None or checkout is None or checkout.status != "success" or order.payment_status != "success":
            raise HTTPException(409, "Refund requests require a paid marketplace checkout order.")
        provider_id, payment_method, payment_reference = order.seller_id, checkout.payment_method, checkout.reference
        order_amount = int(round(float(order.total) * 100))
        checkout_amount = checkout.amount_kobo
        commission = db.query(CommissionRecord).filter_by(source_type="marketplace_order", source_id=order.id).first()
    elif source_type == "tailoring_quotation":
        quote = db.query(TailoringQuotation).filter_by(id=source_id, status="paid").with_for_update().first()
        request = db.query(TailoringRequest).filter_by(id=quote.tailoring_request_id, customer_id=customer_id).with_for_update().first() if quote else None
        if quote is None or request is None or request.payment_status != "success":
            raise HTTPException(409, "Refund requests require a paid tailoring quotation.")
        commission = db.query(CommissionRecord).filter_by(source_type="tailoring_quotation", source_id=quote.id).first()
        if commission is None:
            raise HTTPException(409, "A commission snapshot is required before requesting a refund.")
        provider_id, payment_method = commission.provider_user_id, "wallet"
        payment_reference, order_amount, checkout_amount = f"TAILORQUOTE_{quote.id}", quote.amount_kobo, quote.amount_kobo
    else:
        raise HTTPException(422, "Unsupported refund source.")
    if amount_kobo <= 0 or amount_kobo > order_amount:
        raise HTTPException(422, "Refund amount must be positive and no greater than the source order.")
    if commission is None:
        raise HTTPException(409, "A frozen commission snapshot is required for refund processing.")
    existing = db.query(FinancialRefund).filter_by(idempotency_key=idempotency_key).first()
    if existing:
        if (existing.source_type, existing.source_id, existing.customer_id, existing.amount_kobo) != (source_type, source_id, customer_id, amount_kobo):
            raise HTTPException(409, "Refund idempotency key was used for a different request.")
        return existing
    source_total = db.query(func.coalesce(func.sum(FinancialRefund.amount_kobo), 0)).filter(
        FinancialRefund.source_type == source_type, FinancialRefund.source_id == source_id,
        FinancialRefund.status.in_(ACTIVE_REFUND_STATUSES)).scalar() or 0
    if int(source_total) + amount_kobo > order_amount:
        raise HTTPException(409, "Cumulative refunds cannot exceed the original order amount.")
    if source_type == "marketplace_order":
        checkout_total = db.query(func.coalesce(func.sum(FinancialRefund.amount_kobo), 0)).filter(
            FinancialRefund.payment_reference == payment_reference,
            FinancialRefund.status.in_(ACTIVE_REFUND_STATUSES)).scalar() or 0
        if int(checkout_total) + amount_kobo > checkout_amount:
            raise HTTPException(409, "Cumulative checkout refunds cannot exceed the verified payment.")
    row = FinancialRefund(reference="natref_" + secrets.token_hex(20), idempotency_key=idempotency_key,
        source_type=source_type, source_id=source_id, payment_reference=payment_reference,
        payment_method=payment_method, customer_id=customer_id, provider_user_id=provider_id,
        commission_id=commission.id, amount_kobo=amount_kobo, status="requested",
        reason=reason.strip(), requested_by=customer_id)
    db.add(row)
    db.flush()
    return row


def _post_refund_journal(db: Session, row: FinancialRefund, commission_reversal_kobo: int) -> None:
    provider_net = row.amount_kobo - commission_reversal_kobo
    if provider_net < 0:
        raise HTTPException(409, "Refund commission reversal exceeds the refunded amount.")
    remaining = provider_net
    postings = []
    # Recover pending first, then released balance, then funds currently held
    # for an approved settlement. Any shortfall becomes explicit provider debt.
    for account in ("provider_pending_earnings", "provider_available_earnings", "settlement_liability"):
        balance = max(0, account_balance_kobo(db, account, row.provider_user_id))
        take = min(balance, remaining)
        if take:
            postings.append({"account_code": account, "owner_user_id": row.provider_user_id, "debit_kobo": take})
            remaining -= take
        if not remaining:
            break
    if remaining:
        postings.append({"account_code": "provider_recovery_receivable", "owner_user_id": row.provider_user_id, "debit_kobo": remaining})
        receivable = db.query(ProviderReceivable).filter_by(source_type="refund", source_id=row.id).with_for_update().first()
        if receivable is None:
            db.add(ProviderReceivable(provider_user_id=row.provider_user_id, source_type="refund", source_id=row.id,
                original_amount_kobo=remaining, outstanding_amount_kobo=remaining, status="pending_review"))
        else:
            receivable.original_amount_kobo = remaining
            receivable.outstanding_amount_kobo = remaining
    if commission_reversal_kobo:
        pending_commission = max(0, account_balance_kobo(db, "platform_pending_commission"))
        pending_take = min(pending_commission, commission_reversal_kobo)
        if pending_take:
            postings.append({"account_code": "platform_pending_commission", "debit_kobo": pending_take})
        if commission_reversal_kobo - pending_take:
            postings.append({"account_code": "platform_earned_commission", "debit_kobo": commission_reversal_kobo - pending_take})
    if row.payment_method == "wallet":
        postings.append({"account_code": "customer_wallet_liability", "owner_user_id": row.customer_id, "credit_kobo": row.amount_kobo})
    else:
        postings.append({"account_code": "paystack_clearing", "credit_kobo": row.amount_kobo})
    post_balanced_transaction(db, reference=f"refund:{row.reference}:journal",
        idempotency_key=f"refund:{row.id}:journal", source_type="refund", source_id=row.id,
        description=f"Verified refund {row.reference}", postings=postings,
        metadata={"source_type": row.source_type, "source_id": row.source_id,
                  "amount_kobo": row.amount_kobo, "commission_reversal_kobo": commission_reversal_kobo})


def complete_refund(db: Session, row: FinancialRefund, *, admin_id: int, provider_status: str) -> FinancialRefund:
    row = db.query(FinancialRefund).filter_by(id=row.id).with_for_update().first()
    if row.status == "succeeded":
        return row
    if row.status not in {"approved", "provider_pending"}:
        raise HTTPException(409, "Refund is not approved for completion.")
    commission = db.query(CommissionRecord).filter_by(id=row.commission_id).with_for_update().first()
    if commission is None:
        raise HTTPException(409, "Commission snapshot is missing for this refund.")
    previous_reversal = commission.refunded_commission_kobo
    apply_refund_adjustment(db, commission.id, row.amount_kobo, f"refund:{row.reference}:commission")
    reversal = commission.refunded_commission_kobo - previous_reversal
    if row.payment_method == "wallet":
        wallet = db.query(Wallet).filter_by(user_id=row.customer_id).with_for_update().first()
        if wallet is None:
            raise HTTPException(404, "Customer wallet not found for wallet refund.")
        tx_ref = f"REFUND_{row.reference}"
        existing_tx = db.query(WalletTransaction).filter_by(reference=tx_ref).first()
        if existing_tx is None:
            wallet.balance_kobo += row.amount_kobo
            db.add(WalletTransaction(wallet_id=wallet.id, user_id=row.customer_id, reference=tx_ref,
                transaction_type="refund", status="success", amount_kobo=row.amount_kobo,
                description=f"Approved refund {row.reference}", extra_data={"refund_id": row.id, "approved_by": admin_id}))
    _post_refund_journal(db, row, reversal)
    row.status = "succeeded"
    row.provider_status = provider_status
    row.approved_by = admin_id
    row.completed_at = datetime.now(timezone.utc)
    prior = db.query(func.coalesce(func.sum(FinancialRefund.amount_kobo), 0)).filter(
        FinancialRefund.source_type == row.source_type, FinancialRefund.source_id == row.source_id,
        FinancialRefund.id != row.id, FinancialRefund.status == "succeeded").scalar() or 0
    cumulative = int(prior) + row.amount_kobo
    if row.source_type == "marketplace_order":
        source_order = db.query(Order).filter_by(id=row.source_id).with_for_update().first()
        if source_order:
            source_order.payment_status = "refunded" if cumulative == int(round(float(source_order.total) * 100)) else "partially_refunded"
    elif row.source_type == "tailoring_quotation":
        quote = db.query(TailoringQuotation).filter_by(id=row.source_id).first()
        request = db.query(TailoringRequest).filter_by(id=quote.tailoring_request_id).with_for_update().first() if quote else None
        if request:
            request.payment_status = "refunded" if cumulative == quote.amount_kobo else "partially_refunded"
    db.flush()
    return row


def approve_refund(db: Session, row: FinancialRefund, *, admin_id: int) -> FinancialRefund:
    row = db.query(FinancialRefund).filter_by(id=row.id).with_for_update().first()
    if row.status in {"provider_pending", "succeeded"}:
        return row
    if row.status != "requested":
        raise HTTPException(409, "Only a requested refund can be approved.")
    if row.payment_method == "wallet":
        row.status = "approved"
        return complete_refund(db, row, admin_id=admin_id, provider_status="internal_wallet_credited")
    key = require_paystack_key()
    # This task authorizes sandbox-only provider requests. Never send a real-money refund.
    if not key.startswith("sk_test_"):
        raise HTTPException(503, "External refund requests are disabled unless Paystack test credentials are configured.")
    try:
        response = paystack_request("POST", "/refund", payload={
            "transaction": row.payment_reference, "amount": row.amount_kobo, "currency": "NGN",
            "reference": row.reference, "customer_note": row.reason,
            "merchant_note": f"Naija AI Tailor refund {row.reference}",
        })
    except HTTPException as exc:
        # A timed-out POST may have been accepted. Query the same merchant
        # reference before allowing another attempt; Paystack references are unique.
        if exc.status_code not in {502, 504}:
            raise
        try:
            existing = paystack_request_data("GET", f"/refund?reference={row.reference}")
        except HTTPException:
            raise exc
        matches = [item for item in existing if isinstance(item, dict)] if isinstance(existing, list) else []
        response = next((item for item in matches
            if str(item.get("reference") or "") == row.reference
            and int(item.get("amount", -1)) == row.amount_kobo), None)
        if response is None:
            raise exc
        if response.get("currency") not in (None, "NGN"):
            raise HTTPException(409, "Paystack refund currency does not match NGN.")
    provider_status = str(response.get("status", "pending")).lower()
    row.approved_by = admin_id
    row.provider_refund_id = str(response.get("id") or response.get("refund_reference") or row.reference)
    row.provider_status = provider_status
    row.status = "failed" if provider_status == "failed" else "provider_pending"
    # Paystack's accepted/pending response is not a completed refund.
    if provider_status not in {"pending", "processing", "needs-attention", "failed", "processed"}:
        raise HTTPException(502, "Paystack returned an unsupported refund state.")
    # Even an immediate provider response is reconciled through a subsequent
    # verified webhook or GET; initiation alone never credits the customer.
    # Some callers (including webhook workers) use sessions with autoflush
    # disabled. Persist the state transition into the current transaction so
    # event matching can see this refund before the request commits.
    db.flush()
    return row


def reconcile_paystack_refund(db: Session, row: FinancialRefund, *, admin_id: int) -> FinancialRefund:
    row = db.query(FinancialRefund).filter_by(id=row.id).with_for_update().first()
    if row is None:
        raise HTTPException(404, "Refund request not found.")
    if row.payment_method != "paystack" or row.status not in {"provider_pending", "failed"}:
        raise HTTPException(409, "Only an external refund awaiting reconciliation can be checked.")
    result = paystack_request_data("GET", f"/refund?reference={row.reference}")
    matches = [item for item in result if isinstance(item, dict)] if isinstance(result, list) else []
    data = next((item for item in matches if str(item.get("reference") or "") == row.reference), None)
    if data is None:
        raise HTTPException(404, "Paystack has no refund with this reference.")
    if int(data.get("amount", -1)) != row.amount_kobo or str(data.get("currency", "NGN")).upper() != "NGN":
        raise HTTPException(409, "Paystack refund amount or currency does not match.")
    # List Refunds returns an integer transaction id, while the authenticated
    # request reference already pins this response to the exact refund row.
    data = {**data, "transaction_reference": row.payment_reference}
    state = str(data.get("status") or "").lower()
    if state not in {"pending", "processing", "needs-attention", "failed", "processed"}:
        raise HTTPException(409, "Paystack returned an unsupported refund state.")
    row.provider_refund_id = str(data.get("id") or row.provider_refund_id or row.reference)
    if state == "processed":
        row.status = "provider_pending"
        return complete_refund(db, row, admin_id=admin_id, provider_status=state)
    row.provider_status = state
    row.status = "failed" if state == "failed" else "provider_pending"
    db.flush()
    return row


def reject_refund(db: Session, row: FinancialRefund, *, admin_id: int, reason: str) -> FinancialRefund:
    row = db.query(FinancialRefund).filter_by(id=row.id).with_for_update().first()
    if row.status == "rejected":
        return row
    if row.status != "requested":
        raise HTTPException(409, "Only a requested refund can be rejected.")
    row.status = "rejected"
    row.approved_by = admin_id
    row.provider_status = f"rejected: {reason[:400]}"
    db.flush()
    return row


def apply_paystack_refund_event(db: Session, *, event: str, data: dict) -> FinancialRefund:
    reference = data.get("reference") or data.get("refund_reference")
    row = db.query(FinancialRefund).filter_by(reference=reference).with_for_update().first() if reference else None
    if row is None:
        provider_id = str(data.get("id") or "")
        row = db.query(FinancialRefund).filter_by(provider_refund_id=provider_id).with_for_update().first() if provider_id else None
    if row is None:
        transaction_reference = data.get("transaction_reference")
        if transaction_reference:
            candidates = db.query(FinancialRefund).filter(
                FinancialRefund.payment_reference == str(transaction_reference),
                FinancialRefund.status.in_(("approved", "provider_pending", "failed", "succeeded")),
            ).with_for_update().limit(2).all()
            if len(candidates) == 1:
                row = candidates[0]
            elif len(candidates) > 1:
                try:
                    event_amount = int(data.get("amount", -1))
                except (ValueError, TypeError):
                    event_amount = -1
                matching = [candidate for candidate in candidates if candidate.amount_kobo == event_amount]
                if len(matching) == 1:
                    row = matching[0]
                else:
                    raise HTTPException(409, "Refund event is ambiguous; reconcile by the Paystack refund reference.")
    if row is None:
        raise HTTPException(404, "Refund event does not match a recorded request.")
    event_transaction = data.get("transaction_reference") or data.get("transaction") or row.payment_reference
    if isinstance(event_transaction, dict):
        event_transaction = event_transaction.get("reference") or event_transaction.get("id")
    if str(event_transaction) != row.payment_reference:
        raise HTTPException(409, "Refund event transaction reference does not match.")
    try:
        amount = int(data.get("amount", row.amount_kobo))
    except (ValueError, TypeError):
        amount = -1
    if amount != row.amount_kobo:
        raise HTTPException(409, "Refund event amount does not match the approved amount.")
    if data.get("currency") and str(data["currency"]).upper() != "NGN":
        raise HTTPException(409, "Refund event currency does not match NGN.")
    state = event.removeprefix("refund.").lower()
    # Paystack may redeliver the same processed webhook. Once all identifying
    # fields are validated, keep the completed journal untouched.
    if row.status == "succeeded" and state == "processed":
        return row
    row.provider_status = state
    if state == "processed":
        row.status = "provider_pending"
        return complete_refund(db, row, admin_id=row.approved_by or row.requested_by, provider_status=state)
    if state == "failed":
        if row.status == "succeeded":
            raise HTTPException(409, "A completed refund cannot transition to failed.")
        row.status = "failed"
    elif state in {"pending", "processing", "needs-attention"}:
        row.status = "provider_pending"
    else:
        raise HTTPException(422, "Unsupported Paystack refund event.")
    db.flush()
    return row
