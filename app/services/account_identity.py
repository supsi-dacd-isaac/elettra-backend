"""Resolve normalized account addresses consistently, including pre-migration spellings."""
import hashlib

from sqlalchemy import func, or_, select, text

from app.models import Users


async def matching_account_ids(db, email):
    normalized = email.strip().casefold()
    # PostgreSQL 16 lower() cannot express every Unicode case fold. Check the
    # small set of non-ASCII historical spellings in Python on both PG versions.
    ascii_whitespace = ' \t\r\n\f\v\x1c\x1d\x1e\x1f'
    query = select(Users.id, Users.email).where(or_(
        func.lower(func.btrim(Users.email, ascii_whitespace).collate('C')) == normalized,
        func.octet_length(Users.email) != func.char_length(Users.email),
    )).execution_options(yield_per=128)
    await db.execute(text("SET LOCAL statement_timeout='5s'"))
    rows = await db.stream(query)
    matches = []
    try:
        async for user_id, stored in rows:
            if stored.strip().casefold() == normalized:
                matches.append(user_id)
                if len(matches) == 2:
                    break
    finally:
        await rows.close()
    return matches


async def lock_email(db, email):
    # One lock for all purposes and key versions. Lock keys never carry plaintext.
    key = int.from_bytes(hashlib.sha256(('elettra:email:' + email).encode()).digest()[:8], 'big', signed=True)
    await db.execute(text("SET LOCAL lock_timeout='5s'"))
    await db.execute(select(func.pg_advisory_xact_lock(key)))
