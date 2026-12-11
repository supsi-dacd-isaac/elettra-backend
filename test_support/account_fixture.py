"""Seed a disposable account for tests of existing business data and sessions."""
import os
from uuid import UUID

import asyncpg
from app.core.auth import get_password_hash


async def seed_account(dsn, email, password, company_id):
    if os.getenv('ELETTRA_TESTING') != '1':
        raise RuntimeError('Account fixtures require the test environment')
    agency = UUID(str(company_id))
    connection = await asyncpg.connect(dsn)
    try:
        async with connection.transaction():
            owner = await connection.fetchval("""
                INSERT INTO public.users(company_id,email,full_name,password_hash,role)
                VALUES($1,$2,'Test user',$3,'analyst') RETURNING id
            """, agency, email, get_password_hash(password))
            if await connection.fetchval("SELECT to_regclass('public.email_verification_accounts') IS NOT NULL"):
                await connection.execute("""INSERT INTO public.email_verification_accounts(user_id,email,state,verified_at)
                    VALUES($1,$2,'verified_active',statement_timestamp())""", owner, email)
            if await connection.fetchval("SELECT to_regclass('public.personal_workspaces') IS NOT NULL"):
                await connection.execute('INSERT INTO public.personal_workspaces(owner_user_id,agency_id) VALUES($1,$2)', owner, agency)
        return {'id': str(owner), 'email': email, 'password': password}
    finally:
        await connection.close()
