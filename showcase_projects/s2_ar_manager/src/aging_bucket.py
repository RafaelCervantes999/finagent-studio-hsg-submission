"""Aging buckets used by the accounts receivable aging report.

Implements REQ-018.
"""

from __future__ import annotations

from enum import Enum


class AgingBucket(Enum):
    """The five aging buckets an outstanding invoice balance can fall into.

    Every issued or partially paid invoice lands in exactly one bucket,
    based on how many days it is overdue as of the report date. An invoice
    due on the as-of date counts as current.

    Implements REQ-018.
    """

    CURRENT = "Current"
    DAYS_1_30 = "1-30 days"
    DAYS_31_60 = "31-60 days"
    DAYS_61_90 = "61-90 days"
    OVER_90 = "Over 90 days"
