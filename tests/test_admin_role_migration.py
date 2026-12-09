import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text


def test_admin_role_migration_is_additive_and_backfills_existing_admins():
    migration_path = Path(__file__).parents[1] / "alembic" / "versions" / "d1f6a9c3b420_admin_roles.py"
    spec = importlib.util.spec_from_file_location("admin_role_migration", migration_path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, phone_number VARCHAR(20), is_admin BOOLEAN NOT NULL)"))
        connection.execute(text("INSERT INTO users (id, phone_number, is_admin) VALUES (1, '+2348000000001', 1), (2, '+2348000000002', 0)"))
        context = MigrationContext.configure(connection)
        with Operations.context(context):
            migration.upgrade()
        result = connection.execute(text("SELECT id, phone_number, is_admin, admin_role FROM users ORDER BY id")).all()
        assert result == [(1, "+2348000000001", 1, "operations_admin"), (2, "+2348000000002", 0, None)]
        with Operations.context(context):
            migration.downgrade()
        assert connection.execute(text("SELECT id, phone_number, is_admin FROM users ORDER BY id")).all() == [
            (1, "+2348000000001", 1), (2, "+2348000000002", 0)
        ]
    engine.dispose()
