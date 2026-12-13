# Requirements: Personal Expense Tracker

Version 1. 18 requirements (15 must).

## REQ-001 Add an expense

Type: functional | Priority: must

The system shall let the single user add an expense with an amount, a date, a category and an optional description.

Acceptance criteria:

1. Given an empty expense list, when the user adds an expense of 12.50 CHF dated 2024-03-15 in category Food with description "Lunch", then the expense appears in the expense list with amount 12.50 CHF, date 2024-03-15, category Food and description Lunch.
2. Given an expense was just added, when the user reopens the expense list view, then the added expense is shown with the same amount, date, category and description.

Worked examples:

- Inputs: amount = 12.50, date = 2024-03-15, category = Food, description = Lunch. Expected: stored_amount = 12.50, stored_currency = CHF, stored_date = 2024-03-15. (Amount stored as the string "12.50"; no rounding applied.)

Assumptions:

- A single user runs the app locally; no accounts or login.
- All amounts are in CHF; the currency is fixed and not entered per expense.

## REQ-002 Amount validation and exact storage

Type: functional | Priority: must

The system shall accept an expense amount only as a CHF value with at most 2 decimals that is greater than zero, and shall store it exactly as entered without rounding.

Acceptance criteria:

1. Given the add-expense form is open, when the user enters the amount 12.5, then the amount is accepted and stored as "12.50".
2. Given the add-expense form is open, when the user enters the amount 12.555, then the expense is rejected with a clear error message stating that at most 2 decimals are allowed.
3. Given the add-expense form is open, when the user enters the amount 0.00, then the expense is rejected with a clear error message stating that the amount must be greater than zero.
4. Given the add-expense form is open, when the user enters the amount -5.00, then the expense is rejected with a clear error message stating that the amount must be greater than zero.

Worked examples:

- Inputs: entered = 12.5. Expected: stored = 12.50, currency = CHF. (Normalised to 2 decimals, no rounding.)
- Inputs: entered = 12.555. Expected: result = rejected, reason = more than 2 decimals. (No rounding is performed; the input is refused.)

Assumptions:

- Amounts are stored as strings with exactly 2 decimals, e.g. "12.50".
- Totals are exact sums of the stored 2-decimal values, so no rounding rule is needed.

## REQ-003 Date entry with date picker

Type: functional | Priority: must

The system shall let the user pick an expense date with a date picker in YYYY-MM-DD format and shall allow future dates.

Acceptance criteria:

1. Given the add-expense form is open, when the user picks the date 2024-03-15, then the expense is stored with the date 2024-03-15.
2. Given today is 2024-03-15, when the user picks the future date 2024-12-31, then the expense is accepted and stored with the date 2024-12-31.

Assumptions:

- Dates are stored as ISO strings YYYY-MM-DD.

## REQ-004 Category selection with defaults and custom names

Type: functional | Priority: must

The system shall offer the default categories Food, Transport, Housing, Utilities, Entertainment, Health and Other, plus every custom category name already used on stored expenses, and shall let the user type a new custom category name when adding an expense.

Acceptance criteria:

1. Given the stored expenses contain a custom category "Pets", when the user opens the add-expense form, then the category list contains the seven defaults and Pets.
2. Given the add-expense form is open, when the user types the new category name "Gifts" and saves the expense, then the expense is stored with category Gifts and Gifts is offered on the next add-expense form.

Worked examples:

- Inputs: defaults = ['Food', 'Transport', 'Housing', 'Utilities', 'Entertainment', 'Health', 'Other'], stored_custom = ['Pets']. Expected: offered_categories = ['Food', 'Transport', 'Housing', 'Utilities', 'Entertainment', 'Health', 'Other', 'Pets']. (Defaults plus custom names actually present in the data file.)

Assumptions:

- There is no separate category management screen.
- A custom category remains available only while at least one stored expense uses it.

## REQ-005 Optional description

Type: functional | Priority: should

The system shall allow an expense to be saved without a description.

Acceptance criteria:

1. Given the add-expense form is open, when the user enters an amount, a date and a category but no description and saves, then the expense is stored and shown with an empty description.

## REQ-006 View and organise expenses

Type: functional | Priority: must

The system shall display all stored expenses in a list showing amount, date, category and description, sortable by date.

Acceptance criteria:

1. Given expenses dated 2024-03-01, 2024-03-20 and 2024-02-10 are stored, when the user sorts the list by date ascending, then the expenses appear in the order 2024-02-10, 2024-03-01, 2024-03-20.

Assumptions:

- Default list order is by date descending unless the user sorts differently.

## REQ-007 Edit an expense

Type: functional | Priority: must

The system shall let the user edit the amount, date, category and description of an existing expense, applying the same validation rules as when adding.

Acceptance criteria:

1. Given a stored expense of 12.50 CHF dated 2024-03-15 in category Food, when the user changes the amount to 15.70 CHF and saves, then the expense shows 15.70 CHF and the stored value is "15.70".
2. Given a stored expense, when the user changes its amount to 12.555 and saves, then the change is rejected with a clear error message and the stored expense is unchanged.

Worked examples:

- Inputs: before = 12.50, edit_to = 15.70. Expected: after = 15.70, currency = CHF. (Same 2-decimal validation applies to edits.)

Assumptions:

- Editing changes the stored record in place; no history or undo is kept.

## REQ-008 Delete an expense with confirmation

Type: functional | Priority: must

The system shall let the user delete an expense only after the user confirms the deletion.

Acceptance criteria:

1. Given a stored expense of 7.30 CHF, when the user requests deletion and confirms, then the expense is removed from the list and from the data file.
2. Given a stored expense of 7.30 CHF, when the user requests deletion and cancels the confirmation, then the expense remains in the list unchanged.

Assumptions:

- Deletion is permanent; no undo or history is kept.

## REQ-009 Total spending

Type: functional | Priority: must

The system shall calculate the total spending in CHF as the exact sum of the amounts of the expenses matching the active filter, or of all expenses when no filter is active.

Acceptance criteria:

1. Given the expenses 10.00 CHF (2024-03-01, Food), 5.70 CHF (2024-03-15, Food) and 7.30 CHF (2024-03-31, Transport) are stored and no filter is active, when the user views the total spending, then the total spending is 23.00 CHF.
2. Given the same three expenses are stored and the filter category Food is active, when the user views the total spending, then the total spending is 15.70 CHF.

Worked examples:

- Inputs: expenses = ['10.00 CHF 2024-03-01 Food', '5.70 CHF 2024-03-15 Food', '7.30 CHF 2024-03-31 Transport']. Expected: total = 23.00 CHF, food = 15.70 CHF, transport = 7.30 CHF. (Computed with decimal_calc: 15.70 + 7.30 = 23.00; 10.00 + 5.70 + 7.30 = 23.00.)

Assumptions:

- Totals are exact sums of the stored 2-decimal strings; no rounding rule is applied.

## REQ-010 Spending per category

Type: functional | Priority: must

The system shall show the spending per category in CHF for the expenses matching the active filter and shall omit categories with no matching expenses.

Acceptance criteria:

1. Given the expenses 10.00 CHF (Food), 5.70 CHF (Food) and 7.30 CHF (Transport) are stored and no filter is active, when the user views the per-category breakdown, then the breakdown shows Food 15.70 CHF and Transport 7.30 CHF and shows no row for Health.
2. Given the same three expenses are stored and the filter category Transport is active, when the user views the per-category breakdown, then the breakdown shows only Transport 7.30 CHF.

Worked examples:

- Inputs: expenses = ['10.00 CHF Food', '5.70 CHF Food', '7.30 CHF Transport']. Expected: Food = 15.70 CHF, Transport = 7.30 CHF, Health = not shown. (Zero rows are omitted.)

Assumptions:

- The breakdown lists only categories with a non-zero total.

## REQ-011 Filter by inclusive date range

Type: functional | Priority: must

The system shall let the user filter expenses by a start date and an end date, both inclusive.

Acceptance criteria:

1. Given expenses dated 2024-03-01, 2024-03-31 and 2024-04-01 are stored, when the user filters with start date 2024-03-01 and end date 2024-03-31, then the expenses dated 2024-03-01 and 2024-03-31 are listed and the expense dated 2024-04-01 is excluded.

Worked examples:

- Inputs: start = 2024-03-01, end = 2024-03-31, expenses = ['2024-03-01', '2024-03-31', '2024-04-01']. Expected: included = ['2024-03-01', '2024-03-31'], excluded = ['2024-04-01']. (date_calc confirms 2024-03-01 to 2024-03-31 spans 30 days; both endpoints inclusive.)

Assumptions:

- A date range must satisfy start date <= end date; otherwise a clear error is shown.

## REQ-012 Filter by category

Type: functional | Priority: must

The system shall let the user filter expenses by one category chosen from the defaults plus the custom category names present in the stored data.

Acceptance criteria:

1. Given stored expenses include categories Food, Transport and the custom category Pets, when the user opens the category filter, then the filter offers Food, Transport, Pets and the other defaults.
2. Given expenses in Food and Transport are stored, when the user filters by category Transport, then only the Transport expenses are listed.

Assumptions:

- The category filter offers only categories present in the data plus the seven defaults.

## REQ-013 Combined filters drive list and totals

Type: functional | Priority: must

The system shall apply date-range and category filters together and shall base the expense list, the total spending and the per-category breakdown on the same filtered set.

Acceptance criteria:

1. Given the expenses 10.00 CHF (2024-03-01, Food), 5.70 CHF (2024-03-15, Food) and 7.30 CHF (2024-04-05, Transport) are stored, when the user filters by category Food and date range 2024-03-01 to 2024-03-31, then the list shows the 10.00 CHF and 5.70 CHF expenses, the total spending is 15.70 CHF and the breakdown shows Food 15.70 CHF only.

Worked examples:

- Inputs: filter = {'category': 'Food', 'start': '2024-03-01', 'end': '2024-03-31'}, expenses = ['10.00 CHF 2024-03-01 Food', '5.70 CHF 2024-03-15 Food', '7.30 CHF 2024-04-05 Transport']. Expected: list_total = 15.70 CHF, breakdown = Food 15.70 CHF. (decimal_calc: 10.00 + 5.70 = 15.70.)

Assumptions:

- Clearing the filters restores the unfiltered list and totals.

## REQ-014 Persist expenses to a local JSON file

Type: functional | Priority: must

The system shall persist all expenses to the fixed file path data/expenses.json next to the app and shall reload them when the application is restarted.

Acceptance criteria:

1. Given an expense of 12.50 CHF dated 2024-03-15 in category Food is stored, when the user closes and reopens the application, then the expense of 12.50 CHF dated 2024-03-15 in category Food is present in the list.

Assumptions:

- The data file path is fixed at data/expenses.json and is not configurable.
- Single user on one machine; no backup or export is required.

## REQ-015 Missing data file starts empty

Type: functional | Priority: must

The system shall start with an empty expense list when data/expenses.json does not exist and shall create the file on the first save.

Acceptance criteria:

1. Given no file exists at data/expenses.json, when the user opens the application, then the expense list is empty and no error is shown.
2. Given no file exists at data/expenses.json and the list is empty, when the user adds the expense 7.30 CHF dated 2024-03-31 in category Transport, then data/expenses.json is created and contains that expense.

Assumptions:

- The data folder is created automatically if it is missing.

## REQ-016 Corrupt data file is reported and preserved

Type: functional | Priority: must

The system shall show a clear error and refuse to write when data/expenses.json is unreadable or corrupt, without overwriting the file.

Acceptance criteria:

1. Given data/expenses.json contains invalid JSON, when the user opens the application, then a clear error message is shown and the file content is left unchanged.
2. Given data/expenses.json contains invalid JSON, when the user tries to add or delete an expense, then the write is refused with a clear error message and the file content is left unchanged.

Assumptions:

- Recovery is manual: the user fixes or replaces the file outside the app.

## REQ-017 Single currency CHF, no FX

Type: functional | Priority: should

The system shall record and display every amount in CHF only, with no currency conversion.

Acceptance criteria:

1. Given an expense of 12.50 CHF is stored, when the user views the expense list and totals, then the amount is shown as 12.50 CHF and no other currency is offered.

Assumptions:

- No FX source, rate or timestamp is needed because there is only one currency.

## REQ-018 Local single-user Streamlit app

Type: non-functional | Priority: should

The system shall run as a locally executed Streamlit web app for a single user without authentication.

Acceptance criteria:

1. Given the app is installed locally, when the user starts the Streamlit app, then the expense tracker loads in the browser without a login step.

Assumptions:

- No network exposure, multi-user access or access control is in scope.

## Open questions

- Should the expense list default to newest-first, and is a user-selectable sort (date ascending/descending, amount) required?
- When a custom category is no longer used by any stored expense, should it disappear from the category list immediately or be remembered separately?
- Should the app block saving when start date is later than end date in the filter, or silently show an empty result?
- Should the per-category breakdown be shown as a table, a bar chart, or both?
