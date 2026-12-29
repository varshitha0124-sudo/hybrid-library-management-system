import os
import tempfile
from pathlib import Path


TEST_ROOT = Path(tempfile.mkdtemp(prefix="hybrid-library-tests-"))
os.environ["LIBRARY_DATA_DIR"] = str(TEST_ROOT / "data")
os.environ["LIBRARY_UPLOAD_DIR"] = str(TEST_ROOT / "uploads")
os.environ["LIBRARY_SECRET_KEY"] = "test-secret-key"
os.environ["SUPER_ADMIN_SETUP_TOKEN"] = "test-setup-token"

import pytest

from app import app as flask_app, db


@pytest.fixture
def app():
    flask_app.config.update(TESTING=True, WTF_CSRF_ENABLED=True)
    with flask_app.app_context():
        yield flask_app
        db.session.remove()


@pytest.fixture
def client(app):
    return app.test_client()
