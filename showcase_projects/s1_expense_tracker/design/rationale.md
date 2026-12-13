# Design rationale (v2)

Removed FxRateProvider and FixedChfFxRateProvider because REQ-017 excludes FX, so no design element covers currency conversion; Money stays a CHF-only value object with Decimal and currency. Dependencies are now explicit attributes: ExpenseService holds repository: ExpenseRepository and catalog: CategoryCatalog, ExpenseApp holds service: ExpenseService, and JsonExpenseRepository keeps file_path. All other classes, methods, traces and the eight sequence diagrams are unchanged, and validate_design passes.
