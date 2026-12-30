import psycopg
import pytest
import stack


@pytest.fixture(scope="session")
def cfg():
    return stack.settings()


@pytest.fixture(scope="session")
def test_db_url(cfg):
    """A throwaway database on the configured server, so SQL tests never touch the real one."""
    name = "intake_sql_tests"
    with psycopg.connect(cfg["DATABASE_URL"], autocommit=True) as admin:
        admin.execute(f"DROP DATABASE IF EXISTS {name}")
        admin.execute(f"CREATE DATABASE {name}")
    parts = psycopg.conninfo.conninfo_to_dict(cfg["DATABASE_URL"])
    url = psycopg.conninfo.make_conninfo(**{**parts, "dbname": name})
    stack.load_schema({"DATABASE_URL": url})
    yield url
    with psycopg.connect(cfg["DATABASE_URL"], autocommit=True) as admin:
        admin.execute(f"DROP DATABASE {name}")
