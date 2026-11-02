import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))

_tmp = tempfile.mkdtemp(prefix="autofix-tests-")
os.environ.update({
    "ENVIRONMENT": "test",
    "DATABASE_URL": f"sqlite+aiosqlite:///{_tmp}/test.db",
    "CHECKPOINT_DATABASE_URL": "",
    "UPSTASH_REDIS_REST_URL": "",
    "UPSTASH_REDIS_REST_TOKEN": "",
    "APP_API_KEY": "test-key",
    "GITHUB_WEBHOOK_SECRET": "whsec",
    "GITHUB_READ_TOKEN": "",
    "GITHUB_WRITE_TOKEN": "",
    "GEMINI_API_KEYS": "",
    "GEMINI_API_KEY": "",
    "OPENROUTER_API_KEY": "",
    "SANDBOX_BACKEND": "local_trusted",
    "ALLOW_LOCAL_TRUSTED_SANDBOX": "true",
    "LANGFUSE_PUBLIC_KEY": "",
    "LANGFUSE_SECRET_KEY": "",
})

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
async def _isolate():
    from app.config import get_settings
    from app.db.base import reset_engine_for_tests
    from app.llm import router as router_mod
    from app.llm.router import set_router
    from app.queue import set_queue
    from app.sandbox import set_sandbox_override

    get_settings.cache_clear()
    await reset_engine_for_tests()
    db = Path(_tmp) / "test.db"
    if db.exists():
        db.unlink()
    set_queue(None)
    set_router(None)
    set_sandbox_override(None)
    router_mod._GLOBAL_BREAKERS = None
    yield
    await reset_engine_for_tests()


@pytest.fixture
def calc_repo() -> Path:
    return FIXTURES / "calc_repo"


@pytest.fixture
def calc_log() -> str:
    return (FIXTURES / "calc_failure.log").read_text()
