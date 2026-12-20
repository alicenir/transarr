import os
import tempfile
from pathlib import Path

import pytest

# Isolate config/DB before any app module reads settings.
_TMP = Path(tempfile.mkdtemp(prefix="ivritsub-test-"))
os.environ["IVRISUB_CONFIG_DIR"] = str(_TMP / "config")
os.environ["IVRISUB_MEDIA_DIR"] = str(_TMP / "media")
os.environ.pop("IVRISUB_SECRET_KEY", None)

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES


@pytest.fixture
async def db_session(tmp_path):
    from app import db as dbmod

    engine = dbmod.make_engine(f"sqlite+aiosqlite:///{(tmp_path / 't.db').as_posix()}")
    dbmod.set_engine(engine)
    await dbmod.init_db()
    async with dbmod.session_factory()() as s:
        yield s
    await engine.dispose()
