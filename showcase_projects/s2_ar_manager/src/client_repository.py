'''Client repository for the Global Accounts Receivable Manager.

Implements REQ-001 (client profiles), REQ-002 (case-insensitive duplicate-name
lookup), REQ-003 (client deletion) and REQ-021 (local persistence).
'''

from __future__ import annotations

from typing import Any

from src.client import Client
from src.currency import Currency
from src.json_store import JsonStore
from src.validation_error import ValidationError


class ClientRepository:
    '''Persists and queries client profiles in the local JSON data file.

    Implements REQ-001, REQ-002, REQ-003 and REQ-021.
    '''

    json_store: JsonStore

    def __init__(self, json_store: JsonStore) -> None:
        '''Create a repository backed by the given JSON store (REQ-021).'''
        self.json_store = json_store

    def save(self, client: Client) -> None:
        '''Persist a client profile, replacing an existing entry with the same id.

        Implements REQ-001 and REQ-021.
        '''
        data = self.json_store.load()
        records = self._client_records(data)
        record = self._client_to_record(client)

        for index, existing in enumerate(records):
            if existing.get('id') == client.id:
                records[index] = record
                break
        else:
            records.append(record)

        data['clients'] = records
        self.json_store.save(data)

    def get(self, client_id: str) -> Client:
        '''Return the client with the given identifier (REQ-001).'''
        data = self.json_store.load()
        for client in self._clients_from_data(data):
            if client.id == client_id:
                return client
        raise ValidationError('client_id', 'The requested client could not be found.')

    def list_all(self) -> list[Client]:
        '''Return all stored clients (REQ-001).'''
        return self._clients_from_data(self.json_store.load())

    def delete(self, client_id: str) -> None:
        '''Remove the client with the given identifier from storage (REQ-003).'''
        data = self.json_store.load()
        records = self._client_records(data)
        remaining = [record for record in records if record.get('id') != client_id]
        if len(remaining) == len(records):
            return
        data['clients'] = remaining
        self.json_store.save(data)

    def exists_by_name(self, name: str, exclude_id: str) -> bool:
        '''Return whether a client with the given name already exists (REQ-002).

        The comparison is case-insensitive and ignores leading or trailing
        whitespace. The client with identifier exclude_id is ignored, which
        lets an edit keep its own name.
        '''
        target = name.strip().casefold()
        for client in self._clients_from_data(self.json_store.load()):
            if exclude_id and client.id == exclude_id:
                continue
            if client.name.strip().casefold() == target:
                return True
        return False

    def _clients_from_data(self, data: dict[str, Any]) -> list[Client]:
        '''Build client objects from the stored data (REQ-001).'''
        return [self._client_from_record(record) for record in self._client_records(data)]

    def _client_records(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        '''Return the raw client records, validating their shape (REQ-021).'''
        if 'clients' not in data:
            return []

        raw_clients = data['clients']
        if not isinstance(raw_clients, list):
            raise ValidationError(
                self.json_store.path,
                'The data file '
                + self.json_store.path
                + ' has an invalid clients section. It has been left untouched.',
            )

        records: list[dict[str, Any]] = []
        for raw_client in raw_clients:
            if not isinstance(raw_client, dict):
                raise ValidationError(
                    self.json_store.path,
                    'The data file '
                    + self.json_store.path
                    + ' contains a client entry that is not an object. It has been left untouched.',
                )
            self._client_from_record(raw_client)
            records.append(raw_client)
        return records

    def _client_from_record(self, record: dict[str, Any]) -> Client:
        '''Build one client from a stored record (REQ-001).'''
        try:
            client_id = record['id']
            name = record['name']
            country = record['country']
            contact_email = record['contact_email']
            currency_value = record['billing_currency']
            default_terms_days = record['default_terms_days']
        except KeyError as exc:
            raise ValidationError(
                self.json_store.path,
                'The data file '
                + self.json_store.path
                + ' contains a client record missing the field '
                + str(exc.args[0])
                + '. It has been left untouched.',
            ) from exc

        if (
            not isinstance(client_id, str)
            or not isinstance(name, str)
            or not isinstance(country, str)
            or not isinstance(contact_email, str)
        ):
            raise ValidationError(
                self.json_store.path,
                'The data file '
                + self.json_store.path
                + ' contains a client record with invalid text fields. It has been left untouched.',
            )

        if not isinstance(currency_value, str):
            raise ValidationError(
                self.json_store.path,
                'The data file '
                + self.json_store.path
                + ' contains a client record with an invalid billing currency. It has been left untouched.',
            )

        try:
            billing_currency = Currency(currency_value)
        except ValueError as exc:
            raise ValidationError(
                self.json_store.path,
                'The data file '
                + self.json_store.path
                + ' contains a client record with an unsupported billing currency. It has been left untouched.',
            ) from exc

        if isinstance(default_terms_days, bool) or not isinstance(default_terms_days, int):
            raise ValidationError(
                self.json_store.path,
                'The data file '
                + self.json_store.path
                + ' contains a client record with invalid default terms. It has been left untouched.',
            )

        return Client(
            id=client_id,
            name=name,
            country=country,
            contact_email=contact_email,
            billing_currency=billing_currency,
            default_terms_days=default_terms_days,
        )

    @staticmethod
    def _client_to_record(client: Client) -> dict[str, Any]:
        '''Convert a client into a JSON-serialisable record (REQ-021).'''
        return {
            'id': client.id,
            'name': client.name,
            'country': client.country,
            'contact_email': client.contact_email,
            'billing_currency': client.billing_currency.value,
            'default_terms_days': client.default_terms_days,
        }
