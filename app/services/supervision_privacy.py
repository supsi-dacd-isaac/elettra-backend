"""Public projections of saved data; never serialize an ORM object wholesale."""

import re
import math
from decimal import Decimal
from datetime import datetime
from uuid import UUID

from app.core.supervision_definitions import SESSION_END_REASONS, STORED_ROLES
from app.models import Base


SENSITIVE = re.compile(r'password|passwd|token|secret|credential|authorization|cookie|header|pseudonym|hashkey|iphash|subjecthash|privatekey|accesskey|apikey|captcha|stacktrace|traceback|rawrequest|rawresponse|requestbody|responsebody|signedurl|presigned|objecturl|objectkey|storagekey', re.I)
PRIVATE_STRING = re.compile(r'https?://|s3://|file://|Bearer\s|Basic\s|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.|\$2[aby]\$|(?:\d{1,3}\.){3}\d{1,3}|/(?:home|tmp|mnt|var|workspace)/', re.I)
FIELDS = {c.name for table in Base.metadata.tables.values() for c in table.columns} | {'location', 'structures', 'password'}


def saved_json(value):
    """Preserve business values while removing credentials, raw errors and links."""
    if isinstance(value, dict):
        result = {}
        for key, child in value.items():
            normalized = re.sub(r'[^a-z0-9]', '', str(key).lower())
            if (str(key).startswith('_') or SENSITIVE.search(normalized)
                or normalized in {'email', 'ip', 'ipaddress', 'useragent', 'pid', 'execution', 'objectname', 'outputobjectname'}
                or isinstance(child, str) and normalized.endswith(('url', 'uri', 'path'))):
                continue
            if normalized in {'error', 'lasterror', 'exception', 'errormessage'}:
                result[key] = 'Stored error; diagnostic details withheld.' if child is not None else None
            else:
                result[key] = saved_json(child)
        return result
    if isinstance(value, list):
        return [saved_json(item) for item in value]
    if isinstance(value, str) and PRIVATE_STRING.search(value):
        return '[redacted]'
    if isinstance(value, Decimal) and not value.is_finite():
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def event_metadata(action, metadata, *, allowed_endpoints=()):
    """Revalidate old/operator events too; unknown metadata never escapes."""
    metadata = metadata if isinstance(metadata, dict) else {}
    result = {}
    workspace = metadata.get('workspace_id')
    if action.startswith(('work.', 'simulation.')) and isinstance(workspace, str):
        try:
            result['workspace_id'] = str(UUID(workspace))
        except ValueError:
            pass
    if action == 'account.password_changed' and metadata.get('method') == 'password_recovery':
        result['method']='password_recovery'
    if action in {'account.updated', 'work.created', 'work.updated'}:
        fields = metadata.get('changed_fields')
        if isinstance(fields, list):
            result['changed_fields'] = sorted({f for f in fields if isinstance(f, str) and f in FIELDS})
    if action in {'account.created', 'auth.login_succeeded'} and isinstance(metadata.get('captcha_verified'), bool):
        result['captcha_verified'] = metadata['captcha_verified']
    if action == 'auth.login_succeeded' and isinstance(metadata.get('expires_at'), str):
        try:
            parsed = datetime.fromisoformat(metadata['expires_at'])
            if parsed.tzinfo is not None:
                result['expires_at'] = parsed.isoformat()
        except ValueError:
            pass
    if action == 'auth.session_revoked' and metadata.get('reason') in SESSION_END_REASONS:
        result['reason'] = metadata['reason']
    if action in {'account.created', 'account.role_changed', 'account.agency_changed'}:
        result.update({key: metadata[key] for key in ('previous_role', 'role') if metadata.get(key) in STORED_ROLES})
        if isinstance(metadata.get('revoked_sessions'), int) and not isinstance(metadata['revoked_sessions'], bool):
            result['revoked_sessions'] = max(0, metadata['revoked_sessions'])
        if isinstance(metadata.get('preserved_resources'), int) and not isinstance(metadata['preserved_resources'], bool):
            result['preserved_resources'] = max(0, metadata['preserved_resources'])
        for prefix in ('previous_agency', 'agency'):
            agency_id, name = metadata.get(prefix + '_id'), metadata.get(prefix + '_name')
            if prefix + '_id' not in metadata or prefix + '_name' not in metadata:
                continue
            if agency_id is None and name is None:
                result.update({prefix + '_id': None, prefix + '_name': None})
            elif isinstance(agency_id, str) and isinstance(name, str) and name.strip():
                try:
                    result.update({prefix + '_id': str(UUID(agency_id)), prefix + '_name': saved_json(name[:500])})
                except ValueError:
                    pass
    if action.startswith('auth.'):
        endpoint = metadata.get('endpoint')
        if isinstance(endpoint, str) and (endpoint in {'login', 'register', 'password_reset_request', 'password_reset_confirm', 'email_verification_confirm'} or endpoint in allowed_endpoints):
            result['endpoint'] = endpoint
        if isinstance(metadata.get('dimension'), str) and metadata['dimension'] in {'ip', 'account', 'pair'}:
            result['dimension'] = metadata['dimension']
    if action == 'simulation.submitted':
        count = metadata.get('run_count')
        if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
            result['run_count'] = count
        runs = []
        for item in metadata.get('runs', [])[:64] if isinstance(metadata.get('runs'), list) else []:
            if not isinstance(item, dict) or item.get('type') not in ('prediction_run', 'optimization_run'):
                continue
            try:
                runs.append({'id': str(UUID(item['id'])), 'type': item['type']})
            except (ValueError, KeyError, TypeError, AttributeError):
                pass
        result['runs'] = runs
    if action in {'simulation.started', 'simulation.completed', 'simulation.failed'} and metadata.get('status') in ('pending', 'running', 'completed', 'failed'):
        result['status'] = metadata['status']
    if action == 'supervision.detail_viewed' and metadata.get('section') in ('user', 'event', 'run', 'analysis', 'resource'):
        result['section'] = metadata['section']
    return result
