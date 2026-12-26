"""Reset small fixtures on the disposable, migrated PostgreSQL test database."""

from relayna_studio.database import StudioDatabase, _incident_history, audit_log, metadata


async def reset_database(database: StudioDatabase) -> None:
    # TRUNCATE rewrites every table and index, even when the table is already empty.
    # Delete children first, reserving TRUNCATE for nonempty append-only tables.
    # All identifiers come from Studio's static SQLAlchemy metadata.
    commands = []
    for table in reversed(metadata.sorted_tables):
        if table in (audit_log, _incident_history):
            commands.append(f'IF EXISTS (SELECT FROM "{table.name}") THEN TRUNCATE "{table.name}"; END IF;')
        else:
            commands.append(f'DELETE FROM "{table.name}";')
        column = table.autoincrement_column
        if column is not None:
            commands.append(
                f"EXECUTE 'ALTER SEQUENCE ' || pg_get_serial_sequence('{table.name}', '{column.name}') || ' RESTART';"
            )

    # Send one command over the Docker connection. Sequence restarts roll back with the rows.
    async with database.engine.begin() as connection:
        await connection.exec_driver_sql("DO $$ BEGIN " + " ".join(commands) + " END $$")
