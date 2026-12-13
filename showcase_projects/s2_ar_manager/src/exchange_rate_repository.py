'''Repository for manual exchange rates (REQ-010, REQ-011, REQ-012, REQ-021).'''

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from src.currency import Currency
from src.exchange_rate import ExchangeRate
from src.json_store import JsonStore
from src.validation_error import ValidationError

_RATES_KEY = 'exchange_rates'


class ExchangeRateRepository:
    '''Stores manual exchange rates and resolves the latest applicable rate.

    Implements REQ-010, REQ-011, REQ-012 and REQ-021.
    '''

    json_store: JsonStore

    def __init__(self, json_store: JsonStore) -> None:
        '''Create a repository backed by the given JSON store (REQ-021).'''
        self.json_store = json_store

    def save(self, rate: ExchangeRate) -> None:
        '''Validate and persist an exchange rate (REQ-010, REQ-021).

        A rate is rejected when it violates the rate rules or when another rate
        for the same currency and effective date already exists. Saving a rate
        with an existing identifier updates that rate.
        '''
        errors = rate.validate()
        if errors:
            raise ValidationError('rate', ' '.join(errors))

        data = self.json_store.load()
        rates = self._read_rates(data)

        if self._has_duplicate(rates, rate.currency, rate.effective_date, rate.id):
            raise ValidationError(
                'effective_date',
                'A rate for '
                + rate.currency.value
                + ' effective '
                + rate.effective_date.isoformat()
                + ' already exists.',
            )

        replaced = False
        for index, existing in enumerate(rates):
            if existing.id == rate.id:
                rates[index] = rate
                replaced = True
                break

        if not replaced:
            rates.append(rate)

        data[_RATES_KEY] = [self._serialize_rate(item) for item in rates]
        self.json_store.save(data)

    def get(self, rate_id: str) -> ExchangeRate:
        '''Return the exchange rate with the given identifier (REQ-012).

        Raises:
            ValidationError: when no such rate exists.
        '''
        data = self.json_store.load()
        rates = self._read_rates(data)

        for rate in rates:
            if rate.id == rate_id:
                return rate

        raise ValidationError('rate_id', 'The requested exchange rate was not found.')

    def list_all(self) -> list[ExchangeRate]:
        '''Return every stored exchange rate (REQ-010).'''
        data = self.json_store.load()
        rates = self._read_rates(data)
        return sorted(
            rates,
            key=lambda item: (item.currency.value, item.effective_date, item.id),
        )

    def delete(self, rate_id: str) -> None:
        '''Delete the exchange rate with the given identifier (REQ-012).

        Raises:
            ValidationError: when no such rate exists.
        '''
        data = self.json_store.load()
        rates = self._read_rates(data)
        remaining = [rate for rate in rates if rate.id != rate_id]

        if len(remaining) == len(rates):
            raise ValidationError('rate_id', 'The requested exchange rate was not found.')

        data[_RATES_KEY] = [self._serialize_rate(item) for item in remaining]
        self.json_store.save(data)

    def find_latest_on_or_before(
        self,
        currency: Currency,
        as_of_date: date,
    ) -> ExchangeRate:
        '''Return the latest rate for the currency effective on or before the date (REQ-011).

        Raises:
            ValidationError: when no applicable rate exists.
        '''
        data = self.json_store.load()
        rates = self._read_rates(data)
        candidates = [
            rate
            for rate in rates
            if rate.currency == currency and rate.effective_date <= as_of_date
        ]

        if not candidates:
            raise ValidationError(
                'currency',
                'No exchange rate for '
                + currency.value
                + ' is effective on or before '
                + as_of_date.isoformat()
                + '.',
            )

        return max(candidates, key=lambda item: item.effective_date)

    def exists(
        self,
        currency: Currency,
        effective_date: date,
        exclude_id: str,
    ) -> bool:
        '''Return whether a rate already exists for the currency and date (REQ-010).

        The rate with identifier ``exclude_id`` is ignored, which allows an
        existing rate to be edited without being treated as its own duplicate.
        '''
        data = self.json_store.load()
        rates = self._read_rates(data)
        return self._has_duplicate(rates, currency, effective_date, exclude_id)

    def _read_rates(self, data: dict) -> list[ExchangeRate]:
        '''Read and validate the stored exchange rates from the JSON payload (REQ-021).'''
        raw = data.get(_RATES_KEY, [])

        if not isinstance(raw, list):
            raise ValidationError(
                _RATES_KEY,
                'The data file '
                + self.json_store.path
                + ' contains an invalid exchange rate list.',
            )

        rates: list[ExchangeRate] = []

        for entry in raw:
            if not isinstance(entry, dict):
                raise ValidationError(
                    _RATES_KEY,
                    'The data file '
                    + self.json_store.path
                    + ' contains an exchange rate entry that cannot be read.',
                )

            try:
                rate_id = entry['id']
                if not isinstance(rate_id, str):
                    raise ValueError('rate identifier is not text')

                currency = Currency(entry['currency'])

                rate_value = entry['rate']
                if not isinstance(rate_value, str):
                    raise ValueError('rate value is not text')

                rate = Decimal(rate_value)
                effective_date = date.fromisoformat(entry['effective_date'])
            except (KeyError, ValueError, TypeError, InvalidOperation) as exc:
                raise ValidationError(
                    _RATES_KEY,
                    'The data file '
                    + self.json_store.path
                    + ' contains an exchange rate entry that cannot be read.',
                ) from exc

            exchange_rate = ExchangeRate(rate_id, currency, rate, effective_date)
            errors = exchange_rate.validate()
            if errors:
                raise ValidationError(
                    _RATES_KEY,
                    'The data file '
                    + self.json_store.path
                    + ' contains an invalid exchange rate entry: '
                    + ' '.join(errors),
                )

            rates.append(exchange_rate)

        return rates

    def _serialize_rate(self, rate: ExchangeRate) -> dict:
        '''Convert an exchange rate to its JSON representation (REQ-021).'''
        return {
            'id': rate.id,
            'currency': rate.currency.value,
            'rate': str(rate.rate),
            'effective_date': rate.effective_date.isoformat(),
        }

    def _has_duplicate(
        self,
        rates: list[ExchangeRate],
        currency: Currency,
        effective_date: date,
        exclude_id: str,
    ) -> bool:
        '''Return whether another rate uses the same currency and effective date (REQ-010).'''
        for rate in rates:
            if rate.id == exclude_id:
                continue
            if rate.currency == currency and rate.effective_date == effective_date:
                return True
        return False
