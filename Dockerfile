# knowha-fusion: ein Container für API und Oberfläche.
# Bauen:  docker build -t <registry>/knowha-fusion:<tag> .
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    DATA_DIR=/data

WORKDIR /app

# Abhängigkeiten zuerst (eigene Schicht, ändert sich selten), genau nach uv.lock, ohne Testwerkzeuge
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project

COPY app/ app/
COPY web/ web/

RUN useradd --uid 10001 --create-home appuser
USER 10001

EXPOSE 8000
# Ein Prozess: SQLite und später die Embedding-Modelle sollen nicht doppelt im Speicher liegen
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
