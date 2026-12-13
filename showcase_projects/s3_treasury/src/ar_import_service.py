"""AR schedule CSV import service (REQ-002, REQ-004)."""

from __future__ import annotations

import csv

from src.ar_item import ArItem
from src.ar_item_repository import ArItemRepository
from src.import_report import ImportReport
from src.rejected_row import RejectedRow
from src.validation_error import ValidationError
from src.value_parser import ValueParser

_HEADER_ALIASES: dict[str, frozenset[str]] = {
    "customer": frozenset({"customer", "client", "client name"}),
    "invoice_id": frozenset({"invoice id", "invoice", "invoice number", "invoice no"}),
    "currency": frozenset({"currency", "ccy"}),
    "amount": frozenset({"amount"}),
    "expected_receipt_date": frozenset(
        {
            "expected receipt date",
            "receipt date",
            "expected date",
            "due date",
            "date",
        }
    ),
}


class ArImportService:
    """Service that imports the fixed-schema AR CSV and reports every rejected row (REQ-002, REQ-004)."""

    ar_item_repository: ArItemRepository
    value_parser: ValueParser

    def __init__(
        self,
        ar_item_repository: ArItemRepository,
        value_parser: ValueParser,
    ) -> None:
        """Create the import service with its repository and value parser (REQ-002, REQ-004)."""
        self.ar_item_repository = ar_item_repository
        self.value_parser = value_parser

    def import_csv(self, file_path: str) -> ImportReport:
        """Returns the per-row import report with the imported count and every rejected row with its row number and reason (REQ-002, REQ-004)."""
        if not file_path or not file_path.strip():
            raise RuntimeError("Please provide the path of the AR schedule CSV file.")

        rows: list[list[str]]
        try:
            with open(file_path, "r", encoding="utf-8-sig", newline="") as handle:
                reader = csv.reader(handle)
                try:
                    header = next(reader)
                except StopIteration:
                    raise RuntimeError(
                        f"Could not parse AR schedule file '{file_path}': the file is empty."
                    ) from None
                column_indexes = self._column_indexes(header, file_path)
                rows = list(reader)
        except FileNotFoundError as exc:
            raise RuntimeError(
                f"Could not read AR schedule file '{file_path}': the file does not exist."
            ) from exc
        except IsADirectoryError as exc:
            raise RuntimeError(
                f"Could not read AR schedule file '{file_path}': please provide a file, not a directory."
            ) from exc
        except OSError as exc:
            raise RuntimeError(
                f"Could not read AR schedule file '{file_path}'."
            ) from exc
        except UnicodeError as exc:
            raise RuntimeError(
                f"Could not read AR schedule file '{file_path}'."
            ) from exc
        except csv.Error as exc:
            raise RuntimeError(
                f"Could not parse AR schedule file '{file_path}'."
            ) from exc

        imported_items: list[ArItem] = []
        rejected_rows: list[RejectedRow] = []

        for offset, row in enumerate(rows):
            row_number = offset + 2
            if not any(cell.strip() for cell in row):
                continue
            try:
                item = self._parse_row(row, column_indexes)
            except ValidationError as exc:
                rejected_rows.append(
                    RejectedRow(row_number, self._user_reason(exc))
                )
                continue
            imported_items.append(item)

        if imported_items:
            self.ar_item_repository.save_many(imported_items)

        return ImportReport(
            imported_count=len(imported_items),
            rejected_rows=rejected_rows,
        )

    def _column_indexes(self, header: list[str], file_path: str) -> dict[str, int]:
        """Returns the column index of each required AR CSV field or raises an error naming the file (REQ-002)."""
        normalized_header = [self._normalize_header(cell) for cell in header]
        indexes: dict[str, int] = {}
        for field_name, aliases in _HEADER_ALIASES.items():
            for index, column_name in enumerate(normalized_header):
                if column_name in aliases:
                    indexes[field_name] = index
                    break
            else:
                raise RuntimeError(
                    f"Could not parse AR schedule file '{file_path}': the header must contain the columns customer, invoice id, currency, amount and expected receipt date."
                )
        return indexes

    def _normalize_header(self, text: str) -> str:
        """Returns a normalized header name for matching the documented AR schema (REQ-002)."""
        cleaned = text.strip().lower()
        cleaned = cleaned.replace("_", " ").replace("-", " ")
        return " ".join(cleaned.split())

    def _parse_row(self, row: list[str], column_indexes: dict[str, int]) -> ArItem:
        """Returns the AR item of one valid CSV row or raises ValidationError for an invalid row (REQ-002, REQ-004)."""
        customer = self._value(row, column_indexes, "customer")
        if not customer:
            raise ValidationError("Customer", "Please enter a customer name.")

        invoice_id = self._value(row, column_indexes, "invoice_id")
        if not invoice_id:
            raise ValidationError("Invoice id", "Please enter an invoice id.")

        amount_text = self._value(row, column_indexes, "amount")
        if not amount_text:
            raise ValidationError("Amount", "Please enter an amount.")

        currency_text = self._value(row, column_indexes, "currency")
        if not currency_text:
            raise ValidationError("Currency", "Please enter a currency.")

        date_text = self._value(row, column_indexes, "expected_receipt_date")
        if not date_text:
            raise ValidationError("Expected receipt date", "Please enter a date.")

        money = self.value_parser.parse_amount(
            f"{amount_text} {currency_text}", "Amount"
        )
        expected_receipt_date = self.value_parser.parse_date(
            date_text, "Expected receipt date"
        )

        return ArItem(
            ar_item_id=invoice_id,
            customer=customer,
            invoice_id=invoice_id,
            currency=money.currency,
            amount=money,
            expected_receipt_date=expected_receipt_date,
        )

    def _value(
        self,
        row: list[str],
        column_indexes: dict[str, int],
        field_name: str,
    ) -> str:
        """Returns the stripped text of a CSV field, or an empty string when the row is short (REQ-002)."""
        index = column_indexes[field_name]
        if index >= len(row):
            return ""
        return row[index].strip()

    def _user_reason(self, error: ValidationError) -> str:
        """Returns the user-facing rejection reason for a validation error (REQ-002, REQ-004)."""
        if "too many decimals" in error.message:
            return "The amount has more than 2 decimals: at most 2 decimals are allowed."
        return error.message
