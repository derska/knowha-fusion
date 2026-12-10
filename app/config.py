"""Konfiguration aus Umgebungsvariablen bzw. der .env im Repo-Root.

Muster übernommen aus duke-knowha (backend/app/config.py). Gleicher Code für DEV und PROD,
nur die Werte unterscheiden sich. Bereits gesetzte Umgebungsvariablen haben Vorrang vor der Datei.
"""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = REPO_ROOT / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    # Sprachmodell über strata (OpenAI-kompatibel), z. B. http://<host>:8080/v1
    llm_base_url: str = "http://localhost:8080/v1"
    llm_api_key: str = ""
    llm_model: str = ""
    llm_timeout_s: float = 300.0
    # Versuche je Anfrage bei HTTP 429; danach gilt die Anfrage als fehlgeschlagen
    llm_max_attempts: int = 3

    # Ablage für Datenbank und Exporte. Liegt nie im Repo (siehe .gitignore).
    data_dir: Path = REPO_ROOT / "data"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "knowha.sqlite"


@lru_cache
def get_settings() -> Settings:
    return Settings()
