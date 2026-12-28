# The API, the migrations and the alert job. docker-compose.prod.yml runs one
# container of this image for each.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv

# Only the dependencies, so that a code change does not install them again.
COPY pyproject.toml .
RUN python -c "import tomllib; print(*tomllib.load(open('pyproject.toml', 'rb'))['project']['dependencies'], sep='\n')" > requirements.txt \
    && pip install --no-cache-dir -r requirements.txt

COPY alembic.ini .
COPY migrations migrations
COPY app app

RUN useradd --system --no-create-home tracking
USER tracking

EXPOSE 8000
# The web server forwards /api/... without the prefix. --root-path tells the
# API about it, so that the interactive docs work at /api/docs. The API port is
# never published, so forwarded headers can only come from our web server.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", \
     "--root-path", "/api", "--forwarded-allow-ips", "*"]
