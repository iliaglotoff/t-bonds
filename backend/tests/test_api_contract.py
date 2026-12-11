"""Shared consumer examples + structural compatibility mutations; no external APIs."""
from copy import deepcopy
import json
from pathlib import Path
import re

import pytest
from jsonschema import Draft202012Validator
from fastapi.exceptions import ResponseValidationError

import mobile_api
from bond_agent.api_contract import compatibility_errors, schema_changes
from bond_agent.api_v1 import stream_event
from test_mobile_api import client, _login  # shared isolated SQLite/auth fixture

ROOT = Path(__file__).resolve().parents[2]
BASELINE = json.loads((ROOT / "api/openapi-v1.json").read_text())
FIXTURES = json.loads((ROOT / "api/fixtures/v1.json").read_text())


def validator(schema):
    return Draft202012Validator({**schema, "components": BASELINE["components"]})


def test_exported_schema_matches_runtime_and_has_typed_all_operations():
    assert mobile_api.app.openapi() == BASELINE
    assert compatibility_errors(BASELINE, mobile_api.app.openapi()) == []
    covered = {(case['method'].lower(), case['path']) for case in FIXTURES['cases']}
    covered.add(('post', '/v1/chat/stream'))
    operations = {(method, path) for path, item in BASELINE['paths'].items()
                  for method in item if method in {'get', 'put', 'post', 'delete', 'patch'}}
    assert operations == covered  # new endpoints need a native consumer example too
    for method, path in operations - {('post', '/v1/chat/stream')}:
        schema = BASELINE['paths'][path][method]['responses']['200']['content']['application/json']['schema']
        assert '$ref' in schema  # no untyped `dict` responses


@pytest.mark.parametrize('case', FIXTURES['cases'], ids=lambda c: c['id'])
def test_shared_response_examples_match_server_contract(case):
    schema = BASELINE['paths'][case['path']][case['method'].lower()]['responses']['200']['content']['application/json']['schema']
    validator(schema).validate(case['response'])


def test_native_resource_is_exact_copy_of_shared_examples():
    native = ROOT / 'ios/BondAgentKit/Tests/BondAgentKitTests/Fixtures/v1.json'
    assert native.read_bytes() == (ROOT / 'api/fixtures/v1.json').read_bytes()


def test_native_routes_are_declared():
    source = (ROOT / 'ios/BondAgentKit/Sources/BondAgentKit/Product/Data/AgentBackend.swift').read_text()
    paths = re.findall(r'"(/v1/[^"\n]+)"', source)
    assert len(paths) >= 40
    def declared(path):
        """Путь клиента → путь контракта: `\\(id)` совпадает с параметром любого имени."""
        pattern = re.compile('^' + re.escape(path.split('?')[0]).replace(re.escape(r'\(id)'), r'\{[a-z_]+\}') + '$')
        return next((known for known in BASELINE['paths'] if pattern.match(known)), None)

    for path in paths:
        assert declared(path), path

    # Check the actual verb as well as the URL (e.g. accidentally PUT instead of GET).
    literal_calls = re.findall(r'send\("([A-Z]+)",\s*"(/v1/[^"\n]+)"', source)
    assert len(literal_calls) >= 35
    for method, path in literal_calls:
        assert method.lower() in BASELINE['paths'][declared(path)], (method, path)
    stream = source.split('func streamChat(', 1)[1]
    method = re.search(r'request.httpMethod = "([A-Z]+)"', stream).group(1)
    assert method.lower() in BASELINE['paths']['/v1/chat/stream']
    auth = source.split('func authenticate(', 1)[1].split('func me()', 1)[0]
    method = re.search(r'send\("([A-Z]+)"', auth).group(1)
    for path in ('/v1/auth/login', '/v1/auth/register'):
        assert method.lower() in BASELINE['paths'][path]


@pytest.mark.parametrize('change', ['remove_route', 'remove_method', 'remove_field', 'field_type',
                                    'nullable_output', 'required_input', 'narrow_input', 'default',
                                    'auth', 'status', 'stream_type', 'stream_semantics'])
def test_breaking_changes_are_detected_even_if_schema_is_regenerated(change):
    new = deepcopy(BASELINE)
    schemas = new['components']['schemas']
    if change == 'remove_route': del new['paths']['/v1/health']
    elif change == 'remove_method': del new['paths']['/v1/state']['put']
    elif change == 'remove_field': del schemas['Session']['properties']['token']
    elif change == 'field_type': schemas['Account']['properties']['balance'] = {'type':'string'}
    elif change == 'nullable_output': schemas['Session']['properties']['token'] = {'anyOf':[{'type':'string'},{'type':'null'}]}
    elif change == 'required_input': schemas['Credentials']['properties']['captcha'] = {'type':'string'}; schemas['Credentials']['required'].append('captcha')
    elif change == 'narrow_input': schemas['ChatMessage']['properties']['content']['maxLength'] = 100
    elif change == 'default': schemas['ConfirmFlag']['properties']['confirm']['default'] = True
    elif change == 'auth': new['paths']['/v1/accounts']['get']['security'] = []
    elif change == 'status': del new['paths']['/v1/state']['put']['responses']['409']
    elif change == 'stream_type': schemas['StreamText']['properties']['text'] = {'type':'array','items':{'type':'string'}}
    elif change == 'stream_semantics': new['paths']['/v1/chat/stream']['post']['x-stream-semantics']['text'] = 'delta'
    assert compatibility_errors(BASELINE, new), change


def test_additive_changes_and_wider_inputs_are_compatible():
    new = deepcopy(BASELINE)
    schemas = new['components']['schemas']
    schemas['Session']['properties']['expires_at'] = {'type':'number'}
    schemas['Credentials']['properties']['device_name'] = {'type':'string','default':''}
    schemas['ChatMessage']['properties']['content']['maxLength'] += 100
    new['paths']['/v1/new-read-endpoint'] = deepcopy(new['paths']['/v1/health'])
    assert compatibility_errors(BASELINE, new) == []


def test_unknown_schema_constraint_changes_fail_closed():
    assert schema_changes({'type':'string'}, {'type':'string','pattern':'abc'}, {}, {}, 'input', request=True)


def test_stream_examples_and_terminal_shape_are_valid():
    schema = BASELINE['paths']['/v1/chat/stream']['post']['x-stream-event']
    for item in [*FIXTURES['stream'], FIXTURES['stream_error']]:
        validator(schema).validate(item)
        stream_event.validate_python(item)
    assert FIXTURES['stream'][-1]['type'] == 'done'
    assert FIXTURES['stream'][-1]['result']['events'] == []
    broken = deepcopy(FIXTURES['stream'][-1])
    broken['result']['events'] = [{'tool':'private'}]
    with pytest.raises(ValueError): stream_event.validate_python(broken)


def test_error_examples_cover_legacy_detail_formats():
    for case in FIXTURES['errors']:
        schema = BASELINE['paths']['/v1/state']['put']['responses'][str(case['status'])]['content']['application/json']['schema']
        validator(schema).validate(case['response'])


def test_invalid_response_is_rejected_instead_of_coercing_and_hiding_a_break(client, monkeypatch):
    h = _login(client)
    monkeypatch.setattr(mobile_api, 'model_options', lambda *args: [123])
    with pytest.raises(ResponseValidationError): client.get('/v1/model', headers=h)


def test_opaque_profile_payload_is_preserved_without_cleaning_unknown_keys(client):
    h = _login(client)
    state = {'version':1,'future':{'nested':[True,None,12.5,{'x':'value'}]},'purchases':['bond1']}
    assert client.put('/v1/state', headers=h, json={'revision':0,'state':state}).status_code == 200
    assert client.get('/v1/state', headers=h).json()['state'] == state
    conflict = client.put('/v1/state', headers=h, json={'revision':0,'state':{}})
    assert conflict.status_code == 409 and isinstance(conflict.json()['detail'], str)


@pytest.mark.parametrize('method,path', [
    (method.upper(), path) for path, item in BASELINE['paths'].items()
    for method, operation in item.items()
    if method in {'get','put','post','delete','patch'} and operation.get('security')
])
def test_every_private_operation_actually_requires_bearer_session(client, method, path):
    path = path.replace('{account_id}', 'foreign-account').replace('{order_id}', 'foreign-order')
    response = client.request(method, path)
    assert response.status_code == 401, (method, path, response.text)
    assert isinstance(response.json()['detail'], str)
