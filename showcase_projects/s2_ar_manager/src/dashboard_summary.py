'''Dashboard aggregates for the Global Accounts Receivable Manager.

Implements REQ-020 (dashboard totals and currencies).
'''

from __future__ import annotations

from datetime import date

from src.money import Money


class DashboardSummary:
    '''Aggregated receivables for one as-of date (REQ-020).'''

    as_of_date: date
    total_receivables_chf: Money
    overdue_chf: Money
    overdue_by_currency: dict[str, Money]
    receivables_by_client: dict[str, Money]
    receivables_by_currency: dict[str, Money]
    totals_by_currency: dict[str, Money]

    def __init__(
        self,
        as_of_date: date,
        total_receivables_chf: Money,
        overdue_chf: Money,
        overdue_by_currency: dict[str, Money],
        receivables_by_client: dict[str, Money],
        receivables_by_currency: dict[str, Money],
        totals_by_currency: dict[str, Money],
    ) -> None:
        '''Create a dashboard summary for the given date (REQ-020).'''
        self.as_of_date = as_of_date
        self.total_receivables_chf = total_receivables_chf
        self.overdue_chf = overdue_chf
        self.overdue_by_currency = overdue_by_currency
        self.receivables_by_client = receivables_by_client
        self.receivables_by_currency = receivables_by_currency
        self.totals_by_currency = totals_by_currency
