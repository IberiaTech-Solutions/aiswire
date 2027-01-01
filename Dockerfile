# The stream server's image: the aiswire package and its three dependencies, nothing else. The build context is
# whitelisted by .dockerignore: no tests, no docs, no migrations, no env files.
# Pinned to a digest (the Dec 21, 2026 security audit); Dependabot proposes the next one.
FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /srv/aiswire

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY aiswire/*.py ./aiswire/
COPY aiswire/certs/ ./aiswire/certs/

RUN useradd --system --no-create-home aiswire
USER aiswire

EXPOSE 8080
CMD ["python", "-m", "aiswire"]
