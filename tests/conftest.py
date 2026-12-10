from pathlib import Path

import pytest

from app.config import Settings

DATA = Path(__file__).parent / "data"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Einstellungen für Tests: Datenbank im Temp-Ordner, kein echter strata-Host, .env wird nicht gelesen."""
    return Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        llm_base_url="http://127.0.0.1:9/v1",
        llm_api_key="",
        llm_model="testmodell",
    )
