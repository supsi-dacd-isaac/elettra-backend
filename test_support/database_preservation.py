"""Read every typed value on an isolated DB; retain hashes, never row contents."""
from hashlib import sha256


def identifier(value):
    return '"' + value.replace('"', '""') + '"'


async def _copy_digest(connection, query):
    digest = sha256()
    size = 0

    async def consume(chunk):
        nonlocal size
        digest.update(chunk)
        size += len(chunk)

    status = await connection.copy_from_query(query, output=consume, format='binary')
    return {'rows': int(status.split()[-1]), 'bytes': size, 'sha256': digest.hexdigest()}


async def database_snapshot(connection, *, projection=None, progress=None):
    """Hash full COPY BINARY streams, ordered by PK (or complete rows if keyless).

    `projection` is the baseline manifest: original columns are compared even
    when a migration adds nullable columns. This performs no writes and does not
    load an entire large simulation/result table into Python memory.
    """
    tables = await connection.fetch("""
        SELECT n.nspname AS schema,c.relname AS name,c.oid FROM pg_class c
        JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
          AND c.relkind IN ('r','p','m','f') ORDER BY n.nspname,c.relname
    """)
    if await connection.fetchval("SELECT EXISTS(SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.relkind='f' AND n.nspname !~ '^pg_')"):
        raise ValueError('Foreign-table contents require an explicit offline-copy procedure.')
    result = {'tables': {}, 'sequences': {}, 'foreign_keys': []}
    await connection.execute("SET timezone='UTC'; SET extra_float_digits=3")
    for table in tables:
        key = table['schema'] + '.' + table['name']
        if key in result['tables']:
            raise ValueError('Ambiguous schema/table names require an explicit comparison mapping.')
        columns = await connection.fetch("""
            SELECT a.attname AS name,format_type(a.atttypid,a.atttypmod) AS type
            FROM pg_attribute a WHERE a.attrelid=$1 AND a.attnum>0 AND NOT a.attisdropped
            ORDER BY a.attnum
        """, table['oid'])
        selected = [dict(c) for c in columns]
        if projection and key in projection['tables']:
            original = projection['tables'][key]['columns']
            actual = {c['name']: c['type'] for c in columns}
            if any(actual.get(c['name']) != c['type'] for c in original):
                raise AssertionError('An original column or type changed: ' + key)
            selected = original
        names = ','.join(identifier(c['name']) for c in selected)
        primary = await connection.fetch("""
            SELECT a.attname FROM pg_index i CROSS JOIN LATERAL
            unnest(i.indkey) WITH ORDINALITY k(attnum,ord)
            JOIN pg_attribute a ON a.attrelid=i.indrelid AND a.attnum=k.attnum
            WHERE i.indrelid=$1 AND i.indisprimary ORDER BY k.ord
        """, table['oid'])
        order = ','.join(identifier(c['attname']) for c in primary)
        if not order:
            order = 'ROW(' + names + ')::text COLLATE "C"'
        query = f'SELECT {names} FROM {identifier(table["schema"])}.{identifier(table["name"])} ORDER BY {order}'
        data = await _copy_digest(connection, query)
        result['tables'][key] = {'columns': selected, **data}
        if progress:
            progress(key, data['rows'])
    sequences = await connection.fetch("""
        SELECT * FROM pg_sequences WHERE schemaname !~ '^pg_' ORDER BY schemaname,sequencename
    """)
    for row in sequences:
        name = identifier(row['schemaname']) + '.' + identifier(row['sequencename'])
        state = await connection.fetchrow(f'SELECT last_value,is_called FROM {name}')
        result['sequences'][name] = {'definition': dict(row), 'state': dict(state)}
    keys = await connection.fetch("""
        SELECT n.nspname AS schema,c.relname AS name,k.conname,
               pg_get_constraintdef(k.oid) AS definition,k.convalidated
        FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE k.contype='f' AND n.nspname !~ '^pg_' ORDER BY n.nspname,c.relname,k.conname
    """)
    result['foreign_keys'] = [dict(row) for row in keys]
    result['large_object_metadata'] = await _copy_digest(connection,
        'SELECT oid,lomowner,lomacl::text FROM pg_largeobject_metadata ORDER BY oid')
    result['large_object_pages'] = await _copy_digest(connection,
        'SELECT loid,pageno,data FROM pg_largeobject ORDER BY loid,pageno')
    return result


def assert_database_preserved(before, after, *, new_empty_tables=()):
    allowed = set(new_empty_tables)
    if set(after['tables']) != set(before['tables']) | allowed:
        raise AssertionError('Unexpected added or missing database table.')
    for name, old in before['tables'].items():
        if old != after['tables'][name]:
            raise AssertionError('Existing typed row contents changed: ' + name)
    for name in allowed:
        if after['tables'][name]['rows'] != 0:
            raise AssertionError('Unexpected provenance backfill: ' + name)
    for field in ('sequences', 'foreign_keys', 'large_object_metadata', 'large_object_pages'):
        if before[field] != after[field]:
            raise AssertionError('Existing database state changed: ' + field)
