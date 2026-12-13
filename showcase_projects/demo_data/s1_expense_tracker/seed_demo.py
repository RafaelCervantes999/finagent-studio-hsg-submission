'''Fill an empty Personal Expense Tracker with realistic demo data.

Run from the application folder:
    python seed_demo_data.py [YYYY-MM-DD]

Every record is created through ExpenseService so the app's own validation
and persistence apply. Nothing is rendered and no file is written directly.
'''

import sys
from datetime import date, timedelta

from src.category_catalog import CategoryCatalog
from src.expense_filter import ExpenseFilter
from src.expense_service import ExpenseService
from src.json_expense_repository import JsonExpenseRepository

AS_OF = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else date.today()


def days_ago(days: int) -> date:
    '''Return the date that is the given number of days before AS_OF.'''
    return AS_OF - timedelta(days=days)


repository = JsonExpenseRepository('data/expenses.json')
service = ExpenseService(repository, CategoryCatalog())

if service.load_expenses():
    sys.exit('The app already has data; demo data is only added to an empty app.')

# (days before AS_OF, amount text, category, description)
RECORDS = [
    (3, '12.50', 'Food', 'Lunch at the campus canteen'),
    (5, '4.80', 'Transport', 'Tram ticket to the office'),
    (8, '1450.00', 'Housing', 'Monthly rent'),
    (9, '89.90', 'Utilities', 'Electricity bill'),
    (12, '24.00', 'Entertainment', 'Cinema ticket'),
    (15, '62.30', 'Health', 'Pharmacy - cold medicine'),
    (18, '7.30', 'Transport', 'Bus fare'),
    (21, '38.75', 'Food', 'Groceries at the market'),
    (24, '15.70', 'Food', 'Lunch with a colleague'),
    (27, '120.00', 'Pets', 'Vet visit for the cat'),
    (30, '45.00', 'Gifts', 'Birthday present for a friend'),
    (33, '1450.00', 'Housing', 'Monthly rent'),
    (36, '74.20', 'Utilities', 'Internet subscription'),
    (40, '19.90', 'Entertainment', 'Streaming subscription'),
    (44, '10.00', 'Food', 'Coffee and croissant'),
    (48, '55.60', 'Health', 'Doctor visit'),
    (52, '32.40', 'Pets', 'Pet food and litter'),
    (57, '6.40', 'Transport', 'Tram ticket'),
    (61, '96.15', 'Food', 'Weekly groceries'),
    (66, '1450.00', 'Housing', 'Monthly rent'),
    (70, '68.00', 'Utilities', 'Water bill'),
    (75, '27.50', 'Entertainment', 'Concert ticket'),
    (80, '14.20', 'Food', ''),
    (85, '41.00', 'Other', 'Household items'),
    (90, '22.80', 'Pets', 'Grooming appointment'),
    (96, '5.60', 'Transport', 'Bus fare'),
    (102, '88.90', 'Food', 'Groceries for the week'),
    (110, '1450.00', 'Housing', 'Monthly rent'),
    (118, '59.90', 'Utilities', 'Heating bill'),
    (125, '33.00', 'Health', 'Physiotherapy session'),
    (133, '18.50', 'Entertainment', 'Museum entry'),
    (140, '12.00', 'Gifts', 'Thank-you card and flowers'),
    (150, '47.30', 'Food', 'Dinner with family'),
    (160, '9.90', 'Other', 'Stationery'),
    (170, '1450.00', 'Housing', 'Monthly rent'),
]

created = []
for days, amount_text, category, description in RECORDS:
    created.append(
        service.add_expense(amount_text, days_ago(days), category, description)
    )

# One corrected entry so the edit path is visible in the demo.
service.edit_expense(
    created[0].expense_id,
    '15.70',
    days_ago(3),
    'Food',
    'Lunch at the campus canteen (corrected amount)',
)

all_expenses = service.load_expenses()
total = service.total_spending(ExpenseFilter())
breakdown = service.spending_by_category(ExpenseFilter())
categories = service.offered_categories()

print(
    f'Demo data created: {len(all_expenses)} expenses in '
    f'{len(breakdown)} categories ({len(categories)} offered), '
    f'total spending {total.to_string()}, '
    f'date range {min(e.expense_date for e in all_expenses).isoformat()} '
    f'to {max(e.expense_date for e in all_expenses).isoformat()}.'
)
