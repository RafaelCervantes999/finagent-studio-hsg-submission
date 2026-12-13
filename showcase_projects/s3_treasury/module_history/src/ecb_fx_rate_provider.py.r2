'''Live ECB FX rate provider for the treasury dashboard (REQ-018, REQ-005).'''

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from xml.etree import ElementTree as ET

import requests

from src.fx_rate import FxRate
from src.fx_rate_provider import FxRateProvider
from src.validation_error import ValidationError


_DEFAULT_FEED_URL = 'https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml'
_SIX_DECIMALS = Decimal('0.000001')


class EcbFxRateProvider(FxRateProvider):
    '''Live ECB FX rate provider selected when FX_PROVIDER is 'ecb' (REQ-018, REQ-005).

    The provider reads the public eurofxref-daily XML feed without an API key,
    derives CHF rates for EUR, USD and MXN, and records the ECB reference date
    and source 'ECB' as the rate provenance. When the feed cannot be reached
    within the configured timeout or cannot be parsed, it raises ValidationError
    naming the ECB feed and stores nothing (REQ-018).
    '''

    def __init__(
        self,
        feed_url: str = _DEFAULT_FEED_URL,
        timeout_seconds: int = 10,
    ) -> None:
        '''Create the provider with the ECB feed URL and a 10-second timeout (REQ-018).'''
        self.feed_url: str = feed_url
        self.timeout_seconds: int = timeout_seconds

    def get_rate(self, pair: str, as_of_date: date) -> FxRate:
        '''Return the CHF rate for the pair from the ECB feed (REQ-018, REQ-005).

        Args:
            pair: The currency pair written as 'BASE/CHF' (for example 'EUR/CHF').
            as_of_date: The date for which the effective rate is requested.

        Returns:
            The FxRate carrying the derived CHF rate, the ECB reference date as
            its effective date, and source 'ECB'.

        Raises:
            ValidationError: If the pair is not a CHF pair, if the ECB feed
                cannot be reached within the timeout, if the feed content cannot
                be parsed, or if the feed does not contain the required rates.
        '''
        if not isinstance(pair, str):
            raise ValidationError(
                'pair',
                'Please provide the currency pair in the form BASE/CHF, for example EUR/CHF.',
            )
        parts = pair.split('/')
        if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
            raise ValidationError(
                'pair',
                'Please provide the currency pair in the form BASE/CHF, for example EUR/CHF.',
            )
        base = parts[0].strip().upper()
        quote = parts[1].strip().upper()
        if quote != 'CHF':
            raise ValidationError(
                'pair',
                f'The ECB provider supplies CHF rates only; {pair} is not supported.',
            )

        xml_text = self._fetch_feed()
        reference_date, eur_rates = self._parse_feed(xml_text)
        rate = self._derive_chf_rate(base, eur_rates)
        return FxRate(
            pair=f'{base}/{quote}',
            rate=rate,
            effective_date=reference_date,
            source='ECB',
        )

    def _fetch_feed(self) -> str:
        '''Return the raw eurofxref-daily XML text fetched with a 10-second timeout (REQ-018).

        Returns:
            The raw XML text of the ECB feed.

        Raises:
            ValidationError: If the feed does not respond within the timeout or
                cannot be reached; the message names the ECB feed and, for a
                timeout, states that the request timed out and names the timeout.
        '''
        try:
            response = requests.get(self.feed_url, timeout=self.timeout_seconds)
            response.raise_for_status()
        except requests.exceptions.Timeout as exc:
            raise ValidationError(
                'ECB feed',
                f'The ECB feed timed out: no response within the {self.timeout_seconds}-second timeout.',
            ) from exc
        except requests.exceptions.RequestException as exc:
            raise ValidationError(
                'ECB feed',
                'The ECB feed could not be reached.',
            ) from exc
        return response.text

    def _parse_feed(self, xml_text: str) -> tuple[date, dict[str, Decimal]]:
        '''Return the ECB reference date and EUR-based rates parsed from the feed (REQ-018).

        Args:
            xml_text: The raw XML text of the eurofxref-daily feed.

        Returns:
            A tuple of the ECB reference date and a dictionary of EUR-based
            rates keyed by currency code.

        Raises:
            ValidationError: If the feed content cannot be parsed or does not
                contain a reference date and at least one rate; the message
                names the ECB feed.
        '''
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError as exc:
            raise ValidationError(
                'ECB feed',
                'The ECB feed content could not be parsed.',
            ) from exc

        reference_date: date | None = None
        rates: dict[str, Decimal] = {}
        for element in root.iter():
            if not isinstance(element.tag, str):
                continue
            tag_name = element.tag.rsplit('}', 1)[-1]
            if tag_name != 'Cube':
                continue
            time_value = element.attrib.get('time')
            if time_value is not None and reference_date is None:
                try:
                    reference_date = date.fromisoformat(time_value)
                except ValueError as exc:
                    raise ValidationError(
                        'ECB feed',
                        'The ECB feed content could not be parsed.',
                    ) from exc
            currency = element.attrib.get('currency')
            rate_value = element.attrib.get('rate')
            if currency is not None and rate_value is not None:
                try:
                    rates[currency.upper()] = Decimal(rate_value)
                except (InvalidOperation, ValueError) as exc:
                    raise ValidationError(
                        'ECB feed',
                        'The ECB feed content could not be parsed.',
                    ) from exc

        if reference_date is None or not rates:
            raise ValidationError(
                'ECB feed',
                'The ECB feed content could not be parsed.',
            )
        return reference_date, rates

    def _derive_chf_rate(self, currency: str, eur_rates: dict[str, Decimal]) -> Decimal:
        '''Return the CHF rate for the currency derived from the EUR-based feed rates (REQ-018).

        Args:
            currency: The base currency code (for example 'EUR', 'USD' or 'MXN').
            eur_rates: The EUR-based rates keyed by currency code, as parsed from
                the ECB feed.

        Returns:
            The CHF rate for one unit of ``currency``, rounded half-up to 6
            decimals for derived cross rates; EUR/CHF is taken directly from the
            feed.

        Raises:
            ValidationError: If the feed does not contain the CHF rate or the
                rate for ``currency``; the message names the ECB feed.
        '''
        currency_code = currency.upper()
        if currency_code == 'CHF':
            return Decimal('1')
        if 'CHF' not in eur_rates:
            raise ValidationError(
                'ECB feed',
                'The ECB feed does not contain a CHF reference rate.',
            )
        chf_per_eur = eur_rates['CHF']
        if currency_code == 'EUR':
            return chf_per_eur
        if currency_code not in eur_rates:
            raise ValidationError(
                'ECB feed',
                f'The ECB feed does not contain a rate for {currency_code}.',
            )
        base_per_eur = eur_rates[currency_code]
        if base_per_eur == 0:
            raise ValidationError(
                'ECB feed',
                f'The ECB feed contains an invalid rate for {currency_code}.',
            )
        return (chf_per_eur / base_per_eur).quantize(
            _SIX_DECIMALS,
            rounding=ROUND_HALF_UP,
        )
