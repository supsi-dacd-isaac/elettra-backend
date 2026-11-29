"""Adversarial stored JSON and policy validation, without any database."""

from decimal import Decimal
import json
from uuid import uuid4

from pydantic import ValidationError
import pytest

from app.core.supervision_config import SupervisionSettings
from app.services.supervision_privacy import event_metadata, saved_json


@pytest.mark.parametrize('action', ['auth.session_revoked', 'account.created', 'account.agency_changed', 'account.role_changed', 'auth.authorization_denied', 'simulation.submitted',
                                   'simulation.failed', 'supervision.detail_viewed', 'work.updated'])
def test_malformed_legacy_metadata_is_filtered_without_crashing_or_echoing_it(action):
    metadata = {'reason': [], 'role': {}, 'previous_role': [], 'section': {}, 'status': [], 'dimension': {},
                'endpoint': '/private/customer-secret', 'run_count': True, 'runs': [{'type': [], 'id': []}],
                'changed_fields': ['name', {}, 'arbitrary-secret'], 'token': 'must-not-escape'}
    result = event_metadata(action, metadata)
    assert 'secret' not in json.dumps(result) and 'must-not-escape' not in json.dumps(result)


def test_event_metadata_accepts_only_registered_route_templates_and_typed_values():
    data = {'endpoint': '/api/v1/user/bus-models/{model_id}', 'dimension': 'account'}
    assert event_metadata('auth.authorization_denied', data, allowed_endpoints={data['endpoint']}) == data
    assert event_metadata('auth.authorization_denied', data) == {'dimension': 'account'}
    rid = str(uuid4())
    assert event_metadata('simulation.submitted', {'run_count': 1, 'runs': [{'id': rid, 'type': 'prediction_run', 'secret': 'hidden'}]}) == {
        'run_count': 1, 'runs': [{'id': rid, 'type': 'prediction_run'}]}


def test_saved_json_removes_private_data_links_diagnostics_and_nonfinite_values_without_mutation():
    data = {'energy_kwh': 100, 'parameters': {'min_soc': .2, 'password_hash': 'secret', 'API_KEY': 'secret'},
            'download_url': '/private/bucket/file', 'headers': {'Authorization': 'secret'}, 'ip_address': '127.0.0.1',
            'execution': {'pid': 123, 'temporary_file': '/tmp/secret'}, 'error': 'private exception',
            'notes': 'https://private.invalid/object?signature=secret', 'jwt': 'eyJfake.signature.payload',
            'values': [float('nan'), Decimal('NaN'), float('inf'), 1.5], '_owner_user_id': str(uuid4())}
    result = saved_json(data)
    assert result['energy_kwh'] == 100 and result['parameters'] == {'min_soc': .2}
    assert result['values'] == [None, None, None, 1.5]
    assert 'secret' not in json.dumps(result) and 'eyJ' not in json.dumps(result)
    assert 'password_hash' in data['parameters'] and data['error'] == 'private exception'


@pytest.mark.parametrize('field,value', [('activity_retention_days', 0), ('security_retention_days', -1),
                                        ('ended_session_retention_days', 3651), ('unknown_policy', 30)])
def test_retention_policy_rejects_invalid_or_unknown_configuration(field, value):
    with pytest.raises(ValidationError):
        SupervisionSettings(**{field: value})


def test_operator_transition_metadata_exposes_typed_history_without_credentials_or_free_text():
    agency = str(uuid4())
    metadata = {'previous_role': 'analyst', 'role': 'supervisor', 'previous_agency_id': agency,
                'previous_agency_name': 'Historical agency', 'agency_id': None, 'agency_name': None,
                'preserved_resources': 8, 'revoked_sessions': 2, 'reason': 'private-reason-canary',
                'operator_db_role': 'private-operator-canary', 'password_hash': 'private-hash-canary'}
    for action in ('account.role_changed', 'account.agency_changed'):
        result = event_metadata(action, metadata)
        assert result['previous_agency_id'] == agency and result['agency_id'] is None
        assert result['preserved_resources'] == 8
        assert 'canary' not in json.dumps(result)
    assert event_metadata('account.created', {'role': 'supervisor', 'reason': 'private'}) == {'role': 'supervisor'}
    assert event_metadata('account.agency_changed', {'previous_agency_id': 'invalid', 'previous_agency_name': 'hidden'}) == {}
