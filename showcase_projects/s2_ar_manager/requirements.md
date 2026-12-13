# Requirements: Global Accounts Receivable Manager

Version 1. 27 requirements (26 must).

## REQ-001 Client profiles

Type: functional | Priority: must

The system shall let the user create and edit client profiles holding name, country, contact email, billing currency and default payment terms in days.

Acceptance criteria:

1. Given no clients exist, when the user creates client 'Acme GmbH', country 'Germany', email 'billing@acme.de', currency EUR, default terms 30, then the client is saved and listed with exactly those values.
2. Given client 'Acme GmbH' exists with default terms 30, when the user edits the default terms to 45, then the client stores 45 days and previously issued invoices keep their snapshotted terms.

Assumptions:

- Default payment terms are an integer number of days; 0 means due on receipt.

## REQ-002 Client field validation

Type: functional | Priority: must

The system shall validate client input: name required and unique case-insensitively (max 100 characters), country required (max 60 characters), contact email mandatory and of the form something@domain.tld, billing currency from the fixed list CHF, EUR, USD, GBP, JPY, and default terms an integer from 0 to 365.

Acceptance criteria:

1. Given an existing client named 'Acme GmbH', when the user creates another client named 'acme gmbh', then the save is rejected with a duplicate-name error.
2. Given the client form is open, when the user enters email 'acme.de' and default terms 366, then the save is rejected with an invalid-email error and an out-of-range terms error.
3. Given the client form is open, when the user selects billing currency 'SEK', then the currency is not offered because only CHF, EUR, USD, GBP and JPY are allowed.

Assumptions:

- Email validation is a format check only, not a deliverability check.

## REQ-003 Client deletion restriction

Type: functional | Priority: must

The system shall allow deleting a client only when that client has no invoices.

Acceptance criteria:

1. Given client 'Acme GmbH' has one invoice, when the user attempts to delete the client, then the deletion is rejected and the client remains.
2. Given client 'Beta Ltd' has no invoices, when the user deletes the client, then the client is removed from the client list.

## REQ-004 Scope of client changes

Type: functional | Priority: must

The system shall apply changes to a client's billing currency or default terms only to invoices created afterwards, while a draft invoice keeps the currency it was created with and takes the client's terms at the moment it is issued.

Acceptance criteria:

1. Given client 'Acme GmbH' is EUR with terms 30 and has a draft invoice in EUR, when the user changes the client currency to USD and terms to 45, then the existing draft stays in EUR and, when issued, uses 45 days.
2. Given an issued invoice for 'Acme GmbH' with terms 30, when the user changes the client default terms to 45, then the issued invoice keeps its snapshotted 30 days and due date.

## REQ-005 Invoice numbering

Type: functional | Priority: must

The system shall assign continuous invoice numbers INV-0001, INV-0002, ... when a draft is created and shall never reuse a number, even after a draft is deleted.

Acceptance criteria:

1. Given no invoices exist, when the user creates a draft, then the draft is numbered INV-0001.
2. Given draft INV-0001 was created and then deleted, when the user creates a new draft, then the new draft is numbered INV-0002.

## REQ-006 Line items and invoice total

Type: functional | Priority: must

The system shall compute each line total as quantity times unit price rounded half-up to 2 decimals and stored, and the invoice total as the sum of the stored line totals, with quantity greater than zero and up to 2 decimals and unit price greater than zero with 2 decimals.

Acceptance criteria:

1. Given a draft invoice, when the user adds a line with quantity 2.5 and unit price 100.00, then the line total is stored as 250.00.
2. Given a draft invoice, when the user enters quantity 0 or unit price 0.00, then the line is rejected with a validation error.
3. Given a draft invoice with no lines, when the user tries to issue it, then issuing is rejected because at least one line is required.

Worked examples:

- Inputs: line1_quantity = 10, line1_unit_price = 150.00 EUR, line2_quantity = 1, line2_unit_price = 99.99 EUR. Expected: line1_total = 1500.00 EUR, line2_total = 99.99 EUR, invoice_total = 1599.99 EUR. (Computed with decimal_calc, ROUND_HALF_UP to 2 decimals.)

## REQ-007 Invoice editing and voiding

Type: functional | Priority: must

The system shall allow editing and deleting draft invoices, allow issued invoices to change only their notes (max 500 characters), allow voiding an issued invoice that has no payments, and never allow a void invoice to be re-issued.

Acceptance criteria:

1. Given an issued invoice, when the user attempts to change a line or the currency, then the change is rejected.
2. Given an issued invoice with no payments, when the user voids it, then its status becomes void and it cannot be re-issued.
3. Given an issued invoice with one payment, when the user attempts to void it, then the void is rejected.
4. Given an issued invoice, when the user enters notes of 501 characters, then the save is rejected.

## REQ-008 Issue date validation

Type: functional | Priority: must

The system shall default the invoice issue date to today and allow a past issue date but never a future one.

Acceptance criteria:

1. Given the invoice form is open on 2026-01-10, when the user leaves the issue date untouched, then the issue date is 2026-01-10.
2. Given the invoice form is open on 2026-01-10, when the user sets the issue date to 2026-01-11, then the save is rejected because the issue date is in the future.
3. Given the invoice form is open on 2026-01-10, when the user sets the issue date to 2025-12-01, then the past issue date is accepted.

## REQ-009 Payment terms snapshot and due date

Type: functional | Priority: must

The system shall snapshot the client's payment terms in days and the due date on the invoice when it is issued, with due date equal to issue date plus the terms in calendar days.

Acceptance criteria:

1. Given a draft for a client with Net 30 terms, when the user issues it with issue date 2026-01-10, then the invoice stores terms 30 and due date 2026-02-09.

Worked examples:

- Inputs: issue_date = 2026-01-10, terms_days = 30. Expected: due_date = 2026-02-09. (Computed with date_calc (calendar days).)

## REQ-010 Exchange rate maintenance

Type: functional | Priority: must

The system shall let the user maintain manual exchange rates expressed as units of CHF per 1 unit of foreign currency, greater than zero with up to 6 decimals, at most one rate per currency per effective date, allowing future effective dates, with CHF to CHF fixed at 1.

Acceptance criteria:

1. Given a rate for EUR effective 2026-01-01 exists, when the user enters a second EUR rate for 2026-01-01, then the save is rejected as a duplicate.
2. Given the rate form is open, when the user enters rate 0 or a rate with 7 decimals, then the save is rejected.
3. Given the rate form is open on 2026-01-10, when the user enters a EUR rate effective 2026-03-01, then the future-dated rate is accepted and applies only from 2026-03-01.

## REQ-011 Rate selection and snapshot on issue

Type: functional | Priority: must

The system shall use for an invoice the latest exchange rate whose effective date is on or before the invoice date, store that rate and its effective date on the invoice when issued, and refuse to issue an invoice when no such rate exists.

Acceptance criteria:

1. Given EUR rates 0.9400 effective 2026-01-01 and 0.9425 effective 2026-01-05, when an invoice dated 2026-01-10 is issued, then the invoice stores rate 0.9425 with effective date 2026-01-05.
2. Given no EUR rate effective on or before the invoice date, when the user tries to issue a EUR invoice, then issuing is rejected.
3. Given an issued invoice storing rate 0.9425, when the user later adds a newer EUR rate, then the issued invoice's stored rate and CHF value are unchanged.

## REQ-012 Rate edit and delete restriction

Type: functional | Priority: must

The system shall allow editing or deleting an exchange rate only when no issued invoice uses it.

Acceptance criteria:

1. Given an issued invoice stores the EUR rate effective 2026-01-05, when the user attempts to delete that rate, then the deletion is rejected.
2. Given a EUR rate effective 2026-03-01 is used by no issued invoice, when the user edits or deletes it, then the change is accepted.

## REQ-013 Invoice CHF value

Type: functional | Priority: must

The system shall compute an issued invoice's CHF value as its invoice total in the invoice currency multiplied by the stored issue rate, rounded half-up to 2 decimals.

Acceptance criteria:

1. Given an issued EUR invoice totalling 1599.99 EUR with stored rate 0.9425, when the invoice is displayed, then its CHF value is 1507.99 CHF.

Worked examples:

- Inputs: invoice_total = 1599.99 EUR, stored_rate = 0.9425. Expected: chf_value = 1507.99 CHF. (1599.99 x 0.9425 = 1507.990575, ROUND_HALF_UP to 2 decimals, computed with decimal_calc.)

## REQ-014 Recording payments

Type: functional | Priority: must

The system shall record each payment against exactly one issued or partially paid invoice in that invoice's currency, allow partial payments, reject a payment exceeding the outstanding balance, and reject payment dates before the invoice issue date or in the future.

Acceptance criteria:

1. Given an issued invoice with 999.99 EUR outstanding, when the user records a payment of 1000.00 EUR, then the payment is rejected because it exceeds the outstanding balance.
2. Given an issued invoice dated 2026-01-10, when the user records a payment dated 2026-01-09 or a future date, then the payment is rejected.
3. Given a draft invoice, when the user attempts to record a payment, then the payment is rejected.
4. Given an issued invoice with 1599.99 EUR outstanding, when the user records a payment of 600.00 EUR dated 2026-02-01, then the payment is saved and the outstanding balance becomes 999.99 EUR.

Worked examples:

- Inputs: invoice_total = 1599.99 EUR, payment = 600.00 EUR. Expected: outstanding_eur = 999.99 EUR, outstanding_chf = 942.49 CHF. (999.99 x 0.9425 = 942.490575, ROUND_HALF_UP to 2 decimals, computed with decimal_calc.)

## REQ-015 Payment deletion and derived status

Type: functional | Priority: must

The system shall not allow editing a payment but shall allow deleting it, and shall always derive invoice status from its payments as draft, issued, partially paid, paid or void.

Acceptance criteria:

1. Given a paid invoice, when the user deletes its only payment, then the status reverts to issued.
2. Given a partially paid invoice, when the user deletes one of several payments so that the outstanding balance is still above zero, then the status remains partially paid.
3. Given a recorded payment, when the user attempts to edit its amount or date, then editing is not offered; only deletion is available.

## REQ-016 Outstanding balance

Type: functional | Priority: must

The system shall show each invoice's outstanding balance in the invoice currency and in CHF, where the CHF outstanding is the invoice-currency outstanding multiplied by the stored issue rate, rounded half-up to 2 decimals.

Acceptance criteria:

1. Given an issued EUR invoice totalling 1599.99 EUR with stored rate 0.9425 and one payment of 600.00 EUR, when the invoice is displayed, then the outstanding balance is 999.99 EUR and 942.49 CHF.

Worked examples:

- Inputs: invoice_total = 1599.99 EUR, payment = 600.00 EUR, stored_rate = 0.9425. Expected: outstanding_eur = 999.99 EUR, outstanding_chf = 942.49 CHF. (Computed with decimal_calc, ROUND_HALF_UP to 2 decimals.)

## REQ-017 Overdue invoices list

Type: functional | Priority: must

The system shall list, for a chosen as-of date defaulting to today, every issued or partially paid invoice with days overdue greater than zero, sorted by days overdue descending, showing invoice number, client, due date, days overdue, outstanding in the invoice currency and outstanding in CHF.

Acceptance criteria:

1. Given INV-0001 is due 2026-02-09 with 999.99 EUR outstanding and INV-0002 is due 2026-03-01 with 500.00 EUR outstanding, when the user views the overdue list as of 2026-03-15, then INV-0001 is listed first with 34 days overdue and INV-0002 second with 14 days overdue, each showing outstanding in EUR and CHF.
2. Given an invoice is due on the as-of date, when the user views the overdue list, then that invoice is not listed.

Worked examples:

- Inputs: due_date = 2026-02-09, as_of_date = 2026-03-15. Expected: days_overdue = 34, bucket = 31-60. (Computed with date_calc (days between).)

## REQ-018 Aging report

Type: functional | Priority: must

The system shall produce an aging report for a chosen as-of date defaulting to today, placing each issued or partially paid invoice's CHF outstanding into exactly one bucket of current, 1-30, 31-60, 61-90 or over 90 days overdue, excluding draft, paid and void invoices, and treating an invoice due on the as-of date as current.

Acceptance criteria:

1. Given INV-0001 is due 2026-02-09 with 942.49 CHF outstanding, when the aging report is run as of 2026-03-15, then INV-0001 appears in the 31-60 bucket with 942.49 CHF.
2. Given an invoice due on the as-of date, when the aging report is run, then the invoice is in the current bucket.
3. Given a paid invoice, a draft invoice and a void invoice, when the aging report is run, then none of them appears in any bucket.

Worked examples:

- Inputs: due_date = 2026-02-09, as_of_date = 2026-03-15, outstanding_chf = 942.49 CHF. Expected: days_overdue = 34, bucket = 31-60. (Computed with date_calc and decimal_calc.)

## REQ-019 Aging CSV export

Type: functional | Priority: must

The system shall export the aging report as a CSV file named aging_<as-of-date>.csv with columns invoice number, client, currency, outstanding in invoice currency, outstanding CHF, due date, days overdue and bucket, followed by one total row per bucket.

Acceptance criteria:

1. Given the aging report is run as of 2026-03-15, when the user downloads the CSV, then the file is named aging_2026-03-15.csv and contains the eight columns plus one total row per bucket.

## REQ-020 Dashboard

Type: functional | Priority: must

The system shall show a dashboard for the same as-of date as the aging report with total receivables in CHF, overdue amounts in CHF and per currency, receivables by client and by currency, and totals per currency in the original currency.

Acceptance criteria:

1. Given issued invoices in EUR and USD with outstanding balances, when the user opens the dashboard as of 2026-03-15, then total receivables in CHF, overdue amounts in CHF and per currency, and receivables by client and currency are shown, plus EUR and USD totals in their original currencies.
2. Given the user changes the as-of date on the dashboard, when the dashboard refreshes, then the aging report uses the same as-of date.

## REQ-021 Local persistence

Type: functional | Priority: must

The system shall persist all data in a single local JSON file written atomically so that data survives application restarts.

Acceptance criteria:

1. Given clients, invoices, payments and rates were entered, when the application is closed and reopened, then all data is present unchanged.
2. Given a save is interrupted, when the application restarts, then the previous complete JSON file is intact.

## REQ-022 Invoice list search and sort

Type: functional | Priority: must

The system shall let the user search the invoice list by client name or invoice number and shall sort the list newest invoice number first.

Acceptance criteria:

1. Given invoices INV-0001 to INV-0005 exist, when the user opens the invoice list, then INV-0005 is shown first and INV-0001 last.
2. Given invoices for 'Acme GmbH' and 'Beta Ltd' exist, when the user searches 'acme', then only the Acme GmbH invoices are listed.

## REQ-023 Void invoice display

Type: functional | Priority: must

The system shall keep a void invoice visible in the invoice list with status void, its stored CHF value and an outstanding balance of 0.00, and shall exclude it from the aging report and dashboard.

Acceptance criteria:

1. Given an issued invoice with stored CHF value 1507.99 CHF is voided, when the invoice list is viewed, then the invoice shows status void, 1507.99 CHF and outstanding 0.00.
2. Given a void invoice, when the aging report or dashboard is viewed, then the void invoice is not included.

## REQ-024 Exact decimal arithmetic

Type: non-functional | Priority: must

The system shall perform all money calculations with exact decimal arithmetic, never using binary floating point, applying ROUND_HALF_UP to 2 decimals at each line total, invoice total, conversion and payment.

Acceptance criteria:

1. Given an invoice total of 1599.99 EUR and a stored rate of 0.9425, when the CHF value is computed, then the result is exactly 1507.99 CHF, not 1507.990575.
2. Given any money input, when it is stored or computed, then no binary floating-point value is used.

## REQ-025 Money storage precision

Type: non-functional | Priority: must

The system shall store every monetary amount with 2 decimals in every supported currency, including JPY.

Acceptance criteria:

1. Given a JPY invoice, when amounts are stored and displayed, then they are shown with 2 decimals.

## REQ-026 Field length limits

Type: functional | Priority: must

The system shall enforce maximum lengths of 100 characters for client name, 60 for country and 500 for invoice notes.

Acceptance criteria:

1. Given the client form is open, when the user enters a 101-character client name or a 61-character country, then the save is rejected.
2. Given an issued invoice, when the user enters 500-character notes, then the notes are saved.

## REQ-027 Single-user operation

Type: non-functional | Priority: should

The system shall operate as a single-user local application without logins or roles.

Acceptance criteria:

1. Given the application is started, when the user opens it, then no login is requested and all functions are available.

## Open questions

- Should the overdue-invoices list also be exportable to CSV, or is on-screen display sufficient?
- Should void invoices be included in the dashboard's per-currency original-currency totals, or only in the invoice list?
