"""Invoice status enumeration for the Global Accounts Receivable Manager.

Requirement IDs implemented by this module:
- REQ-015: invoice status is always derived from its payments.
- REQ-023: void invoices remain visible with status void.
"""

from enum import Enum


class InvoiceStatus(str, Enum):
    """Status of an invoice, always derived from its payments (REQ-015, REQ-023).

    The status is never persisted independently of the payments: it is
    recomputed whenever payments are added or deleted, so deleting the only
    payment of a paid invoice reverts the invoice to issued (REQ-015). A void
    invoice keeps the void status and is excluded from aging and dashboard
    figures while its stored value and an outstanding balance of zero remain
    displayed (REQ-023).
    """

    DRAFT = "DRAFT"
    ISSUED = "ISSUED"
    PARTIALLY_PAID = "PARTIALLY_PAID"
    PAID = "PAID"
    VOID = "VOID"
