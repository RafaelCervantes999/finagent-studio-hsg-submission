"""Exchange-rate screen (REQ-010, REQ-012).

This module renders the page on which the user maintains the manual
CHF-per-unit exchange rates and edits or deletes the rates that no issued
invoice uses.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

import streamlit as st

from src.currency import Currency
from src.exchange_rate import ExchangeRate
from src.fx_rate_service import FxRateService
from src.validation_error import ValidationError

_MESSAGE_KEY = 'rate_view_message'


class RateView:
    """Exchange-rate screen for maintaining manual CHF-per-unit rates (REQ-010, REQ-012)."""

    fx_rate_service: FxRateService

    def __init__(self, fx_rate_service: FxRateService) -> None:
        """Create the view with the rate service it drives (REQ-010, REQ-012)."""
        self.fx_rate_service = fx_rate_service

    def render_rate_list(self) -> None:
        """Render the exchange-rate page with its create, edit and delete actions (REQ-010, REQ-012)."""
        st.header('Exchange rates')
        st.caption(
            'Maintain the manual CHF-per-unit rates used to convert '
            'foreign-currency invoices.'
        )
        self._show_message()

        try:
            rates = self.fx_rate_service.list_rates()
        except Exception as exc:  # noqa: BLE001 - the store names the failing file
            st.error(str(exc))
            return

        ordered = sorted(
            rates,
            key=lambda rate: (rate.currency.value, -rate.effective_date.toordinal()),
        )

        st.subheader('Stored rates')
        if not ordered:
            st.info(
                'No exchange rates are stored yet. Add the first rate with the '
                'form below.'
            )
        else:
            try:
                rows = [self._rate_row(rate) for rate in ordered]
            except Exception as exc:  # noqa: BLE001 - the store names the failing file
                st.error(str(exc))
            else:
                st.dataframe(rows, hide_index=True, width='stretch')
        st.caption('The Swiss franc is fixed at 1.000000 and needs no stored rate.')

        st.subheader('Add a rate')
        with st.form('rate_create_form'):
            currency = st.selectbox(
                'Currency',
                [member for member in Currency if member is not Currency.CHF],
                format_func=lambda member: member.value,
                key='rate_create_currency',
            )
            rate_text = st.text_input(
                'Rate in CHF per 1 unit',
                key='rate_create_value',
                placeholder='0.951200',
            )
            effective_date = st.date_input(
                'Effective date',
                value=date.today(),
                key='rate_create_date',
            )
            create_submitted = st.form_submit_button('Save rate')

        if create_submitted:
            parsed = self._parse_rate(rate_text)
            if parsed is None:
                self._set_message(
                    'error',
                    'Enter the rate as a number greater than zero, for example '
                    '0.9512.',
                )
                st.rerun()
            else:
                self.submit_rate(currency, parsed, effective_date)

        if not ordered:
            return

        labels = {self._rate_label(rate): rate for rate in ordered}

        st.subheader('Edit a rate')
        with st.form('rate_edit_form'):
            edit_label = st.selectbox(
                'Rate to edit',
                list(labels.keys()),
                key='rate_edit_choice',
            )
            new_rate_text = st.text_input(
                'New rate in CHF per 1 unit',
                key='rate_edit_value',
                placeholder='0.951200',
            )
            new_effective_date = st.date_input(
                'New effective date',
                value=labels[edit_label].effective_date,
                key='rate_edit_date',
            )
            edit_submitted = st.form_submit_button('Save changes')

        if edit_submitted:
            target = labels[edit_label]
            parsed = self._parse_rate(new_rate_text)
            if parsed is None:
                self._set_message(
                    'error',
                    'Enter the rate as a number greater than zero, for example '
                    '0.9512.',
                )
                st.rerun()
            else:
                try:
                    self.fx_rate_service.update_rate(
                        target.id,
                        parsed,
                        new_effective_date,
                    )
                except ValidationError as exc:
                    self._set_message('error', exc.message)
                except Exception as exc:  # noqa: BLE001 - the store names the failing file
                    self._set_message('error', str(exc))
                else:
                    self._set_message(
                        'success',
                        'The '
                        + target.currency.value
                        + ' rate effective '
                        + new_effective_date.isoformat()
                        + ' was updated.',
                    )
                st.rerun()

        st.subheader('Delete a rate')
        with st.form('rate_delete_form'):
            delete_label = st.selectbox(
                'Rate to delete',
                list(labels.keys()),
                key='rate_delete_choice',
            )
            confirmed = st.checkbox(
                'I confirm that this rate should be deleted.',
                key='rate_delete_confirm',
            )
            delete_submitted = st.form_submit_button('Delete rate')

        if delete_submitted:
            if not confirmed:
                self._set_message(
                    'error',
                    'Tick the confirmation box before deleting a rate.',
                )
                st.rerun()
            else:
                self.delete_rate(labels[delete_label].id)

    def submit_rate(
        self,
        currency: Currency,
        rate: Decimal,
        effective_date: date,
    ) -> None:
        """Create a manual exchange rate from the form input (REQ-010)."""
        try:
            self.fx_rate_service.create_rate(currency, rate, effective_date)
        except ValidationError as exc:
            self._set_message('error', exc.message)
        except Exception as exc:  # noqa: BLE001 - the store names the failing file
            self._set_message('error', str(exc))
        else:
            self._set_message(
                'success',
                'The '
                + currency.value
                + ' rate effective '
                + effective_date.isoformat()
                + ' was saved.',
            )
        st.rerun()

    def delete_rate(self, rate_id: str) -> None:
        """Delete an exchange rate that no issued invoice uses (REQ-012)."""
        try:
            self.fx_rate_service.delete_rate(rate_id)
        except ValidationError as exc:
            self._set_message('error', exc.message)
        except Exception as exc:  # noqa: BLE001 - the store names the failing file
            self._set_message('error', str(exc))
        else:
            self._set_message('success', 'The exchange rate was deleted.')
        st.rerun()

    def _rate_row(self, rate: ExchangeRate) -> dict[str, str]:
        """Build one readable table row for a stored rate (REQ-010, REQ-012)."""
        in_use = self.fx_rate_service.is_rate_in_use(
            rate.currency,
            rate.effective_date,
        )
        return {
            'Currency': rate.currency.value,
            'Rate (CHF per 1 unit)': f'{rate.rate:.6f}',
            'Effective date': rate.effective_date.isoformat(),
            'Used by an issued invoice': 'Yes' if in_use else 'No',
        }

    def _rate_label(self, rate: ExchangeRate) -> str:
        """Return the business label used to select a rate on screen (REQ-010)."""
        return (
            rate.currency.value
            + ' rate effective '
            + rate.effective_date.isoformat()
            + ' ('
            + f'{rate.rate:.6f}'
            + ' CHF per 1 unit)'
        )

    def _parse_rate(self, text: str) -> Decimal | None:
        """Parse the typed rate text into a finite decimal, or None (REQ-010)."""
        try:
            value = Decimal(text.strip())
        except (InvalidOperation, ValueError):
            return None
        if not value.is_finite():
            return None
        return value

    def _set_message(self, kind: str, text: str) -> None:
        """Keep the outcome of an action for the next page render (REQ-010, REQ-012)."""
        st.session_state[_MESSAGE_KEY] = (kind, text)

    def _show_message(self) -> None:
        """Show the kept outcome of the last action at the top of the page (REQ-010, REQ-012)."""
        message = st.session_state.pop(_MESSAGE_KEY, None)
        if message is None:
            return
        kind, text = message
        if kind == 'error':
            st.error(text)
        else:
            st.success(text)
