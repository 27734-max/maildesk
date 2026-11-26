from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

TEST_ROOT = Path(tempfile.mkdtemp(prefix="maildesk-tests-"))
os.environ["MAILDESK_DATA_DIR"] = str(TEST_ROOT / "data")
os.environ["MAILDESK_PORT"] = "8765"

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import create_app


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_root():
    yield
    shutil.rmtree(TEST_ROOT, ignore_errors=True)


@pytest.fixture()
def client():
    application = create_app(testing=True)
    with TestClient(application) as test_client:
        # Clear application data but keep the schema and local encryption key.
        with db.connection() as conn:
            conn.execute("DELETE FROM messages")
            conn.execute("DELETE FROM folders")
            conn.execute("DELETE FROM accounts")
            conn.execute("DELETE FROM oauth_clients")
        test_client.headers["X-MailDesk-Token"] = application.state.token
        yield test_client
