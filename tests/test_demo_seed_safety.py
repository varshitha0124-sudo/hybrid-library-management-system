import pytest

from src.demo_seed_safety import configure_demo_seed_environment


def test_demo_seed_forces_isolated_local_sqlite_paths():
    environment = {"DATABASE_URL": "", "LIBRARY_DEMO_MODE": "0"}
    configure_demo_seed_environment(environment, "demo_data", "demo_uploads")
    assert environment["DATABASE_URL"] == ""
    assert environment["LIBRARY_DATA_DIR"] == "demo_data"
    assert environment["LIBRARY_UPLOAD_DIR"] == "demo_uploads"
    assert environment["LIBRARY_DEMO_MODE"] == "1"


def test_demo_seed_refuses_any_configured_database_url_without_echoing_it():
    private_url = "postgresql://private-user:private-password@prod-host.example/db"
    environment = {"DATABASE_URL": private_url}
    with pytest.raises(RuntimeError) as error:
        configure_demo_seed_environment(environment, "demo_data", "demo_uploads")
    assert private_url not in str(error.value)
    assert environment["DATABASE_URL"] == private_url
