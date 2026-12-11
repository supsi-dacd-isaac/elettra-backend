from hashlib import sha256
import hmac
import json

import pytest
from app.core.password_recovery_config import key_bytes
from app.services.recovery_crypto import binding
from app.services.recovery_worker import user_snapshot
from app.services.verification_crypto import credential_binding
from test_workspace_api_pg import active, lifecycle, database
from test_email_verification_mail import verification_settings


@pytest.mark.asyncio
async def test_pretransition_bindings_survive_selection_but_not_authority_change(active):
    x = active
    cfg = verification_settings()
    version = cfg.active_binding_key
    async def snapshot():
        async with x.db.sessions() as session:
            return await user_snapshot(session, x.user)
    original = await snapshot()
    key = key_bytes(cfg.binding_keys[version])
    def old_digest(domain):
        fields = [domain, str(x.user), original['email'].strip().casefold(), original['password_hash'],
                  original['role'], str(x.agency), original['recovery_generation']]
        return hmac.new(key, json.dumps(fields, separators=(',', ':')).encode(), sha256).digest()
    recovery = old_digest('elettra-password-recovery-binding-v1')
    verification = old_digest('elettra-email-credential-v1')
    second = await x.client.post('/api/v1/workspaces', headers=x.auth, json={'agency_id': str(x.other_agency)})
    assert second.status_code == 200
    assert (await x.client.put('/api/v1/workspaces/preference/' + second.json()['id'], headers=x.auth)).status_code == 204
    selected = await snapshot()
    assert binding(selected, cfg, version) == recovery.hex()
    assert credential_binding(selected, cfg, version) == verification
    await x.c.execute("UPDATE public.users SET role='admin' WHERE id=$1", x.user)
    changed = await snapshot()
    assert binding(changed, cfg, version) != recovery.hex()
    assert credential_binding(changed, cfg, version) != verification
