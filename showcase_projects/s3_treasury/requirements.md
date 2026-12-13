# Requirements: Treasury Cash Position and 90-Day Forecast Dashboard

Version 5. 17 requirements (17 must).

## REQ-001 Bank account registry

Type: functional | Priority: must

The system shall let the treasury user create, edit and delete bank accounts, each stored with account name, bank, currency, current balance and balance date.

Acceptance criteria:

1. Given an empty account store, when the treasury user adds account 'Operating CHF', bank 'ZKB', currency CHF, balance 12500.00, balance date 2026-03-15, then the account appears in the account list with balance 12500.00 CHF and balance date 2026-03-15.
2. Given an existing account with one scheduled flow, when the treasury user edits the account balance to 13000.00, then the account shows 13000.00 CHF and the scheduled flow is unchanged.

Assumptions:

- One account row holds exactly one currency; multi-currency accounts are modelled as separate accounts.

## REQ-002 AR schedule CSV import with per-row report

Type: functional | Priority: must

The system shall import an accounts-receivable schedule from a CSV file with the documented schema (customer, invoice id, currency, amount, expected receipt date) and shall store each valid row as an AR item while reporting every rejected row individually.

Acceptance criteria:

1. Given a CSV file with 2 valid rows and no invalid rows, when the file is imported, then 2 AR items are stored and the report shows 2 imported and 0 rejected rows.
2. Given a CSV file whose row 3 has amount '12.345' and whose other rows are valid, when the file is imported, then row 3 is rejected with its row number and the reason 'more than 2 decimals', the valid rows are imported, and the report shows the rejected row.

Assumptions:

- The CSV schema is fixed and documented in the app; no column mapping UI is provided.
- The CSV amount is never rounded or repaired; an invalid row is rejected.

## REQ-003 Manually entered scheduled flows

Type: functional | Priority: must

The system shall let the treasury user record scheduled flows with description, account, currency, amount, date and direction (inflow or outflow).

Acceptance criteria:

1. Given an existing EUR account, when the treasury user records inflow 'Customer prepayment', EUR 3000.00, date 2026-05-01, then the flow is listed with direction inflow, amount 3000.00 EUR and date 2026-05-01.
2. Given the scheduled flow form, when the treasury user enters date 2026-02-30, then the entry is rejected with a message naming the invalid date and no flow is stored.

## REQ-004 Rejection of invalid typed and imported values

Type: functional | Priority: must

The system shall reject any typed or imported amount that has more than two decimals, is malformed, carries a currency other than CHF, EUR, USD or MXN, or carries an invalid date, showing a clear message and storing nothing for that entry.

Acceptance criteria:

1. Given the account form, when the treasury user enters balance 8000.005 EUR, then the entry is rejected with the message that at most 2 decimals are allowed, and 8000.005 is neither stored nor rounded.
2. Given a CSV row with currency 'GBP', when the file is imported, then that row is rejected with the reason 'unknown currency' and the other valid rows are imported.
3. Given the scheduled flow form, when the treasury user enters amount '1,234.5', then the entry is rejected with the reason 'malformed number' and nothing is stored.

Assumptions:

- Typed and imported values are validated, never rounded; rounding applies only to computed results (see REQ-006).

## REQ-005 FX provider interface with fixed fixture rates valid for any as_of_date

Type: functional | Priority: must

The system shall obtain FX rates through a provider interface whose default implementation is a mock provider holding the fixed fixture rates EUR/CHF 0.9412, USD/CHF 0.8815 and MXN/CHF 0.0440, which apply to any as_of_date the user selects, and shall use the rate returned for the requested as_of_date for every conversion.

Acceptance criteria:

1. Given the default mock provider as wired by App.build_services, holding fixtures EUR/CHF 0.9412, USD/CHF 0.8815 and MXN/CHF 0.0440, when 8000.00 EUR is converted with as_of_date 2026-03-15, then the conversion uses rate 0.9412 with effective date 2026-03-15 and source 'mock', giving 7529.60 CHF.
2. Given the same default mock provider, when 5000.00 USD is converted for an arbitrary as_of_date 2027-11-04 that is not the fixture's own date, then the conversion uses rate 0.8815 with effective date 2027-11-04 and source 'mock', giving 4407.50 CHF.
3. Given the same default mock provider, when 10000.00 MXN is converted for as_of_date 2026-03-15, then the conversion uses rate 0.0440 with effective date 2026-03-15 and source 'mock', giving 440.00 CHF.
4. Given the default mock provider holds no fixture for the pair GBP/CHF, when a GBP amount is converted for as_of_date 2026-03-15, then the system shows a clear message naming the pair GBP/CHF and the as_of_date 2026-03-15 and produces no converted value.
5. Given services built exactly as App.build_services builds them, when EUR, USD and MXN amounts are converted for an arbitrary as_of_date, then each conversion succeeds with its fixture rate and records the pair, the rate, the as_of_date as effective date and source 'mock'.

Worked examples:

- Inputs: amount = 8000.00 EUR, pair = EUR/CHF, as_of_date = 2026-03-15. Expected: rate = 0.9412, effective_date = 2026-03-15, source = mock, chf_equivalent = 7529.60 CHF. (rate from the default fixture table; product computed with decimal_calc, 2 decimals half-up)
- Inputs: amount = 5000.00 USD, pair = USD/CHF, as_of_date = 2027-11-04. Expected: rate = 0.8815, effective_date = 2027-11-04, source = mock, chf_equivalent = 4407.50 CHF. (arbitrary as_of_date, not the fixture's own date; product computed with decimal_calc, 2 decimals half-up)
- Inputs: amount = 10000.00 MXN, pair = MXN/CHF, as_of_date = 2026-03-15. Expected: rate = 0.0440, effective_date = 2026-03-15, source = mock, chf_equivalent = 440.00 CHF. (product computed with decimal_calc, 2 decimals half-up)
- Inputs: amount = 2500.00 MXN, pair = MXN/CHF, as_of_date = 2026-03-15. Expected: rate = 0.0440, effective_date = 2026-03-15, source = mock, chf_equivalent = 110.00 CHF. (product computed with decimal_calc, 2 decimals half-up)
- Inputs: pair = GBP/CHF, as_of_date = 2026-03-15. Expected: converted_value = none, message = no FX rate available for GBP/CHF on 2026-03-15. (pair without a fixture; no fallback and no converted value)

Assumptions:

- The three fixture rates are date-independent: the mock returns the fixture for the requested pair stamped with the requested as_of_date as effective date and source 'mock', so no rate history or date-based lookup is introduced.
- The fixture table is wired into the app's default provider by App.build_services, so the running app converts EUR, USD and MXN for every as_of_date the user selects; the previous behaviour of returning a rate only for the fixture's own date is a defect and is removed.
- The FX provider stays an interface so a real provider can replace the mock later; only the mock is delivered and no live feed is added.
- A pair without a fixture still raises the existing clear ValidationError naming the pair and the as_of_date; there is no fallback to another rate or date.
- Provenance (pair, rate, as_of_date as effective date, source 'mock') is recorded with every converted value as specified in REQ-006; FxService, Money, FxRate, ConversionResult and the rounding rule are unchanged.

## REQ-006 CHF conversion with recorded provenance

Type: functional | Priority: must

The system shall compute each CHF equivalent by multiplying the amount by the rate effective on the as_of_date and rounding the computed result to 2 decimals half-up, recording the currency pair, the rate, the effective date and the source with every converted value.

Acceptance criteria:

1. Given fixture EUR/CHF 0.9412 effective 2026-03-15, when 8000.00 EUR is converted for as_of_date 2026-03-15, then the CHF equivalent is 7529.60 and the pair EUR/CHF, rate 0.9412, effective date 2026-03-15 and source 'mock' are recorded with it.
2. Given fixture USD/CHF 0.8815 effective 2026-03-15, when 5000.00 USD is converted for as_of_date 2026-03-15, then the CHF equivalent is 4407.50.
3. Given an account already held in CHF, when its balance is shown in CHF, then the amount is unchanged and the provenance shows source 'base'.

Worked examples:

- Inputs: amount = 8000.00 EUR, pair = EUR/CHF, rate = 0.9412, as_of_date = 2026-03-15. Expected: chf_equivalent = 7529.60 CHF. (computed with decimal_calc, 2 decimals half-up)
- Inputs: amount = 5000.00 USD, pair = USD/CHF, rate = 0.8815, as_of_date = 2026-03-15. Expected: chf_equivalent = 4407.50 CHF. (computed with decimal_calc, 2 decimals half-up)

## REQ-007 Stale balance flag

Type: functional | Priority: must

The system shall flag an account balance as stale when its balance date is more than 7 days before the as_of_date.

Acceptance criteria:

1. Given an account with balance date 2026-03-01 and as_of_date 2026-03-15, when the cash position overview is displayed, then that account is flagged stale because its balance date is 14 days before the as_of_date.
2. Given an account with balance date 2026-03-08 and as_of_date 2026-03-15, when the cash position overview is displayed, then that account is not flagged stale because its balance date is exactly 7 days before the as_of_date.

Worked examples:

- Inputs: balance_date = 2026-03-01, as_of_date = 2026-03-15, threshold_days = 7. Expected: days_before_as_of = 14, stale = true. (dates computed with date_calc)
- Inputs: balance_date = 2026-03-08, as_of_date = 2026-03-15, threshold_days = 7. Expected: days_before_as_of = 7, stale = false. (dates computed with date_calc)

## REQ-008 90-day daily cash forecast in CHF

Type: functional | Priority: must

The system shall compute a daily cash balance in CHF for 90 days from the as_of_date, starting from the opening account balances and adding AR receipts on their expected receipt dates shifted later by the collections delay of REQ-017 and scheduled flows on their undelayed dates.

Acceptance criteria:

1. Given as_of_date 2026-03-15, when the forecast is generated, then it contains 90 daily points from 2026-03-16 to 2026-06-13 and its opening value is the total cash of 24437.10 CHF.
2. Given an AR item of 10000.00 USD with expected receipt date 2026-03-20 and collections delay 0, when the base forecast for as_of_date 2026-03-15 is generated, then 7933.50 CHF is added on 2026-03-20 and no other day.
3. Given the same AR item of 10000.00 USD with expected receipt date 2026-03-20 and collections delay 10, when the base forecast for as_of_date 2026-03-15 is generated, then 7933.50 CHF is added on 2026-03-30 and no other day.
4. Given a scheduled outflow of 5000.00 CHF on 2026-03-25, when any scenario is generated with any collections delay from 0 to 60, then 5000.00 CHF is deducted on 2026-03-25 and the outflow date is never shifted.
5. Given an AR item with expected receipt date 2026-05-20 and collections delay 60, when the forecast for as_of_date 2026-03-15 is generated, then the item contributes nothing because its shifted receipt date 2026-07-19 lies past the horizon end 2026-06-13.

Worked examples:

- Inputs: as_of_date = 2026-03-15, opening_cash_chf = 24437.10, collections_delay_days = 0, ar_usd_10000_receipt_date = 2026-03-20, ar_chf_20000_receipt_date = 2026-04-10, inflow_eur_3000_date = 2026-05-01, outflow_chf_5000_date = 2026-03-25, scenario = base. Expected: horizon_days = 90, first_day = 2026-03-16, last_day = 2026-06-13, closing_balance = 48194.20 CHF. (dates with date_calc, amounts with decimal_calc)
- Inputs: as_of_date = 2026-03-15, opening_cash_chf = 24437.10, collections_delay_days = 10, ar_usd_10000_receipt_date = 2026-03-20, ar_chf_20000_receipt_date = 2026-04-10, inflow_eur_3000_date = 2026-05-01, outflow_chf_5000_date = 2026-03-25, scenario = base. Expected: horizon_days = 90, first_day = 2026-03-16, last_day = 2026-06-13, shifted_ar_usd_receipt_date = 2026-03-30, shifted_ar_chf_receipt_date = 2026-04-20, outflow_date_unchanged = 2026-03-25, closing_balance = 48194.20 CHF. (shifted dates with date_calc, amounts with decimal_calc, 2 decimals half-up)

Assumptions:

- The collections delay shifts AR receipt dates only; scheduled flows keep their entered dates.

## REQ-009 Three AR collection scenarios

Type: functional | Priority: must

The system shall compute three forecast scenarios that differ only in AR collection, collecting 90 percent (base), 100 percent (optimistic) and 75 percent (pessimistic) of each AR amount after its expected receipt date has been shifted later by the collections delay of REQ-017, while counting every scheduled flow in full on its undelayed date.

Acceptance criteria:

1. Given one AR item of 10000.00 USD, i.e. 8815.00 CHF at 0.8815, and collections delay 0, when the three scenarios are generated for as_of_date 2026-03-15, then the collected amount is 7933.50 CHF in base, 8815.00 CHF in optimistic and 6611.25 CHF in pessimistic.
2. Given the same AR item of 10000.00 USD and collections delay 10, when the three scenarios are generated for as_of_date 2026-03-15, then the collected amounts 7933.50 CHF, 8815.00 CHF and 6611.25 CHF are booked on 2026-03-30 and on no other day.
3. Given a scheduled inflow of 3000.00 EUR and an outflow of 5000.00 CHF, when the three scenarios are compared for any collections delay from 0 to 60, then both flows appear unchanged on their original dates in all three scenarios.
4. Given an AR item whose shifted receipt date lies past the horizon end 2026-06-13, when the three scenarios are generated for as_of_date 2026-03-15, then the item is collected in none of the three scenarios.

Worked examples:

- Inputs: ar_amount = 10000.00 USD, rate_usd_chf = 0.8815, as_of_date = 2026-03-15, collections_delay_days = 0. Expected: ar_in_chf = 8815.00 CHF, base_90pct = 7933.50 CHF, optimistic_100pct = 8815.00 CHF, pessimistic_75pct = 6611.25 CHF. (computed with decimal_calc, 2 decimals half-up)
- Inputs: ar_amount = 10000.00 USD, rate_usd_chf = 0.8815, as_of_date = 2026-03-15, collections_delay_days = 10. Expected: ar_in_chf = 8815.00 CHF, base_90pct = 7933.50 CHF, optimistic_100pct = 8815.00 CHF, pessimistic_75pct = 6611.25 CHF, collection_date = 2026-03-30. (collection date with date_calc, amounts with decimal_calc, 2 decimals half-up)

Assumptions:

- The collection percentage is applied to the CHF equivalent of the AR item after the receipt date shift; the percentage itself is unchanged by the delay.

## REQ-010 30/60/90-day summary

Type: functional | Priority: must

The system shall summarise each scenario as the forecast balance at 30, 60 and 90 days after the as_of_date, computed from AR receipts shifted by the collections delay of REQ-017, and shall display the collections delay used with the summary.

Acceptance criteria:

1. Given as_of_date 2026-03-15, collections delay 0 and the base scenario, when the summary is displayed, then it shows 45370.60 CHF at 30 days (2026-04-14), 48194.20 CHF at 60 days (2026-05-14) and 48194.20 CHF at 90 days (2026-06-13).
2. Given as_of_date 2026-03-15, collections delay 0 and the optimistic and pessimistic scenarios, when the summary is displayed, then it shows 51075.70 CHF for optimistic at 90 days and 43871.95 CHF for pessimistic at 90 days.
3. Given as_of_date 2026-03-15, collections delay 10 and the base scenario, when the summary is displayed, then it shows 27370.60 CHF at 30 days (2026-04-14), 48194.20 CHF at 60 days (2026-05-14) and 48194.20 CHF at 90 days (2026-06-13), and the summary displays 'collections delay 10 days'.
4. Given as_of_date 2026-03-15, collections delay 60 and the base scenario, when the summary is displayed, then it shows 19437.10 CHF at 30 days (2026-04-14), 22260.70 CHF at 60 days (2026-05-14) and 48194.20 CHF at 90 days (2026-06-13), and the summary displays 'collections delay 60 days'.

Worked examples:

- Inputs: as_of_date = 2026-03-15, opening_cash_chf = 24437.10, collections_delay_days = 0, ar_usd_10000_chf = 8815.00, ar_chf_20000 = 20000.00, inflow_eur_3000_chf = 2823.60, outflow_chf_5000 = 5000.00. Expected: base_30d = 45370.60 CHF, base_60d = 48194.20 CHF, base_90d = 48194.20 CHF, optimistic_90d = 51075.70 CHF, pessimistic_90d = 43871.95 CHF, day_30 = 2026-04-14, day_60 = 2026-05-14, day_90 = 2026-06-13. (dates with date_calc, amounts with decimal_calc, 2 decimals half-up)
- Inputs: as_of_date = 2026-03-15, opening_cash_chf = 24437.10, collections_delay_days = 10, ar_usd_10000_chf = 8815.00, ar_chf_20000 = 20000.00, inflow_eur_3000_chf = 2823.60, outflow_chf_5000 = 5000.00. Expected: base_30d = 27370.60 CHF, base_60d = 48194.20 CHF, base_90d = 48194.20 CHF, optimistic_90d = 51075.70 CHF, pessimistic_90d = 43871.95 CHF, day_30 = 2026-04-14, day_60 = 2026-05-14, day_90 = 2026-06-13, delay_displayed = collections delay 10 days. (dates with date_calc, amounts with decimal_calc, 2 decimals half-up; base_60d includes the delayed AR receipts of 7933.50 CHF on 2026-03-30 and 18000.00 CHF on 2026-04-20 plus the undelayed EUR inflow of 2823.60 CHF on 2026-05-01)
- Inputs: as_of_date = 2026-03-15, opening_cash_chf = 24437.10, collections_delay_days = 60, ar_usd_10000_chf = 8815.00, ar_chf_20000 = 20000.00, inflow_eur_3000_chf = 2823.60, outflow_chf_5000 = 5000.00. Expected: base_30d = 19437.10 CHF, base_60d = 22260.70 CHF, base_90d = 48194.20 CHF, optimistic_90d = 51075.70 CHF, pessimistic_90d = 43871.95 CHF, shifted_ar_usd_receipt_date = 2026-05-19, shifted_ar_chf_receipt_date = 2026-06-09, delay_displayed = collections delay 60 days. (dates with date_calc, amounts with decimal_calc, 2 decimals half-up)

Assumptions:

- The delay shown with the summary is the delay used for that forecast run; it is not persisted with the figures.

## REQ-011 SQLite persistence of core data

Type: functional | Priority: must

The system shall store accounts, scheduled flows and imported AR items in a SQLite database, without snapshot history, forecast versions or audit trail.

Acceptance criteria:

1. Given accounts, scheduled flows and imported AR items already stored, when the application is restarted, then all of them are present again with identical values.
2. Given the SQLite database schema, when it is inspected, then it contains no history, version or audit tables.

## REQ-012 Deterministic rule-based forecast

Type: non-functional | Priority: must

The system shall compute every forecast value with the same rule-based arithmetic for identical inputs, without any model-based prediction.

Acceptance criteria:

1. Given identical accounts, AR items, scheduled flows, as_of_date, collections delay and fixture rates, when the forecast is generated twice, then both runs produce the identical daily series and summary values.
2. Given the forecast component, when it is inspected, then it contains no model or ML dependency and no random element.

## REQ-013 Exact decimal arithmetic

Type: non-functional | Priority: must

The system shall perform all monetary arithmetic in exact decimal arithmetic and shall round only computed results to 2 decimals half-up.

Acceptance criteria:

1. Given amounts 12500.00, 7529.60 and 4407.50 CHF, when the total cash is computed, then the result is exactly 24437.10 CHF with no floating-point residue.
2. Given a converted value with more than 2 decimals before rounding, when it is displayed, then only the computed result is rounded half-up to 2 decimals and the stored rate and amount keep their exact values.

## REQ-014 Single-user local application scope

Type: non-functional | Priority: must

The system shall run as a single-user local application without roles, logins or approval workflow, and shall exclude budget-versus-actual, live bank connections, user accounts and payments.

Acceptance criteria:

1. Given the application is started locally, when the treasury user opens it, then no login or role selection is requested and the dashboard is reachable directly.
2. Given the delivered feature set, when it is reviewed, then it contains no budget-versus-actual, bank connection, user management or payment function.

## REQ-015 Cash position overview as of the as_of_date

Type: functional | Priority: must

The system shall show a cash position overview as of the as_of_date that lists every account with its balance in its own currency and its CHF equivalent, a subtotal per currency and the total cash in CHF, with the stale-balance flag shown per account.

Acceptance criteria:

1. Given CHF account 12500.00 (2026-03-15), EUR account 8000.00 (2026-03-01), USD account 5000.00 (2026-03-15), fixtures EUR/CHF 0.9412 and USD/CHF 0.8815, as_of_date 2026-03-15, when the cash position overview is displayed, then each account shows its own-currency balance and CHF equivalent, the currency subtotals are 12500.00 CHF, 8000.00 EUR and 5000.00 USD, and the total cash is 24437.10 CHF.
2. Given the same accounts and as_of_date, when the overview is displayed, then the EUR account shows the stale flag while the two CHF and USD accounts do not.
3. Given the same accounts, when a converted row is inspected, then the pair, rate, effective date and source are visible for each CHF equivalent.

Worked examples:

- Inputs: accounts = {'Operating CHF': '12500.00 CHF (2026-03-15)', 'EUR account': '8000.00 EUR (2026-03-01)', 'USD account': '5000.00 USD (2026-03-15)'}, rates = {'EUR/CHF': '0.9412', 'USD/CHF': '0.8815'}, as_of_date = 2026-03-15. Expected: chf_equivalent_eur = 7529.60 CHF, chf_equivalent_usd = 4407.50 CHF, subtotal_chf = 12500.00 CHF, subtotal_eur = 8000.00 EUR, subtotal_usd = 5000.00 USD, total_cash = 24437.10 CHF, stale_flag = EUR account only. (conversions and total computed with decimal_calc, 2 decimals half-up; dates with date_calc)

Assumptions:

- Converted values are for display only and do not change stored balances.
- Accounts without a CHF equivalent (missing fixture rate) are shown with their own-currency balance and an explicit message instead of a CHF figure.

## REQ-016 Streamlit dashboard with four sections

Type: functional | Priority: must

The system shall provide a Streamlit dashboard with an as_of_date chosen by the user and sections for the cash position overview, entry of accounts and scheduled flows, the AR CSV import with its per-row report, and the 90-day forecast shown as a three-scenario chart together with the 30/60/90-day summary table.

Acceptance criteria:

1. Given the Streamlit application is running, when the treasury user selects as_of_date 2026-03-15, then the sections for cash positions, accounts and scheduled flows entry, AR CSV import and 90-day forecast are all reachable and use 2026-03-15.
2. Given the forecast section with as_of_date 2026-03-15, collections delay 0 and the fixture data, when it is displayed, then the chart shows the base, optimistic and pessimistic series and the summary table shows 45370.60 CHF (30 days), 48194.20 CHF (60 days) and 48194.20 CHF (90 days) for base, 51075.70 CHF for optimistic at 90 days and 43871.95 CHF for pessimistic at 90 days.
3. Given a CSV file with one invalid row, when it is imported in the AR import section, then the per-row report is displayed in the same section showing the imported and rejected rows with reasons.

Worked examples:

- Inputs: as_of_date = 2026-03-15, scenario_series = base, optimistic, pessimistic, summary_horizons = 30, 60, 90 days. Expected: base_summary = 45370.60 / 48194.20 / 48194.20 CHF, optimistic_90d = 51075.70 CHF, pessimistic_90d = 43871.95 CHF, chart_series = 3. (values from REQ-010, computed with decimal_calc)

Assumptions:

- Sections are Streamlit pages or tabs; no further navigation or theming is required.

## REQ-017 Collections-delay assumption for the forecast

Type: functional | Priority: must

The system shall let the treasurer enter a collections delay in whole days from 0 to 60 (default 0) on the Forecast page and shall shift every AR item's expected receipt date later by that many days before the scenario collection percentages are applied, dropping items whose shifted receipt date falls past the 90-day horizon, never delaying scheduled flows, and showing the delay used with the 30/60/90-day summary.

Acceptance criteria:

1. Given the Forecast page is opened for the first time, when the treasurer views the collections-delay input, then it shows the default of 0 whole days and the generated forecast equals the current baseline output.
2. Given as_of_date 2026-03-15, the fixture AR items of 10000.00 USD (receipt 2026-03-20) and 20000.00 CHF (receipt 2026-04-10), and collections delay 10, when the base forecast is generated, then the AR receipts are booked on 2026-03-30 and 2026-04-20, and the summary shows 27370.60 CHF at 30 days (2026-04-14), 48194.20 CHF at 60 days (2026-05-14) and 48194.20 CHF at 90 days (2026-06-13) together with 'collections delay 10 days'.
3. Given an AR item with expected receipt date 2026-05-20 and collections delay 60, when the forecast for as_of_date 2026-03-15 is generated, then the shifted receipt date 2026-07-19 lies past the horizon end 2026-06-13 and the item is excluded from all three scenarios.
4. Given a scheduled outflow of 5000.00 CHF on 2026-03-25 and any collections delay from 0 to 60, when the forecast is generated, then the outflow is deducted on 2026-03-25 unchanged in all three scenarios.
5. Given the collections-delay input on the Forecast page, when the treasurer enters 61, -1 or 2.5, then the entry is rejected with a message naming the allowed range of whole days 0 to 60, the value is neither rounded nor stored, and the previously valid delay stays in effect.
6. Given collections delay 0 and the fixture data, when the forecast is generated for as_of_date 2026-03-15, then the daily series and the 30/60/90-day summary values are identical to the current baseline output (base 45370.60 / 48194.20 / 48194.20 CHF).

Worked examples:

- Inputs: as_of_date = 2026-03-15, opening_cash_chf = 24437.10, collections_delay_days = 0, ar_usd_10000_receipt_date = 2026-03-20, ar_chf_20000_receipt_date = 2026-04-10, inflow_eur_3000_date = 2026-05-01, outflow_chf_5000_date = 2026-03-25. Expected: base_30d = 45370.60 CHF, base_60d = 48194.20 CHF, base_90d = 48194.20 CHF, delay_displayed = collections delay 0 days. (dates with date_calc, amounts with decimal_calc, 2 decimals half-up; identical to the baseline forecast)
- Inputs: as_of_date = 2026-03-15, opening_cash_chf = 24437.10, collections_delay_days = 10, ar_usd_10000_receipt_date = 2026-03-20, ar_chf_20000_receipt_date = 2026-04-10, inflow_eur_3000_date = 2026-05-01, outflow_chf_5000_date = 2026-03-25. Expected: shifted_ar_usd_receipt_date = 2026-03-30, shifted_ar_chf_receipt_date = 2026-04-20, base_30d = 27370.60 CHF, base_60d = 48194.20 CHF, base_90d = 48194.20 CHF, delay_displayed = collections delay 10 days. (dates with date_calc, amounts with decimal_calc, 2 decimals half-up; base_60d = 24437.10 + 7933.50 - 5000.00 + 18000.00 + 2823.60 = 48194.20)
- Inputs: as_of_date = 2026-03-15, opening_cash_chf = 24437.10, collections_delay_days = 60, ar_usd_10000_receipt_date = 2026-03-20, ar_chf_20000_receipt_date = 2026-04-10, inflow_eur_3000_date = 2026-05-01, outflow_chf_5000_date = 2026-03-25. Expected: shifted_ar_usd_receipt_date = 2026-05-19, shifted_ar_chf_receipt_date = 2026-06-09, base_30d = 19437.10 CHF, base_60d = 22260.70 CHF, base_90d = 48194.20 CHF, delay_displayed = collections delay 60 days. (dates with date_calc, amounts with decimal_calc, 2 decimals half-up)
- Inputs: as_of_date = 2026-03-15, horizon_end = 2026-06-13, collections_delay_days = 60, ar_item_receipt_date = 2026-05-20, ar_item_amount = 1000.00 CHF. Expected: shifted_receipt_date = 2026-07-19, included_in_forecast = false, contribution_all_scenarios = 0.00 CHF. (shift and horizon comparison with date_calc; 2026-07-19 is 36 days past the horizon end)

Assumptions:

- The delay is a whole number of calendar days applied to AR expected receipt dates only; scheduled flows, FX conversion, the cash position overview and account management are unchanged.
- The horizon end is as_of_date + 90 days, i.e. 2026-06-13 for as_of_date 2026-03-15; an item shifted exactly onto 2026-06-13 is still included.
- The delay value is not persisted and no forecast run or assumption history is stored.
- With a delay of 0 the forecast code path is unchanged, so the output is identical to the current baseline.

## Open questions

- The requirements artifact was empty when read, so REQ-001 to REQ-014 were reconstructed from the developer's answers: please confirm they match the 14 previously approved requirements and their worked examples.
- Should an FX conversion fall back to the most recent fixture rate before the as_of_date when no rate is effective on that date, or is rejecting the conversion (as specified in REQ-005) the intended behaviour?
- Is the first forecast day 2026-03-16 (the day after the as_of_date) or the as_of_date itself?
- Are AR items whose expected receipt date has already passed at the as_of_date still counted on that past date, or excluded?
- Does deleting an account also delete its scheduled flows, or is deletion blocked while flows exist?
- Are balances dated after the as_of_date accepted, and if so how are they shown in the cash position overview?
- Should the collections delay of REQ-017 be remembered between sessions or per user? Currently out of scope: the delay is not persisted.
