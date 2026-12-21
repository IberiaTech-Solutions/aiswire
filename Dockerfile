# The stream server's image: the aiswire package and its three dependencies, nothing else. The build context is
# whitelisted by .dockerignore: no tests, no docs, no migrations, no env files.
FROM python:3.14-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /srv/aiswire

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY aiswire/*.py ./aiswire/

RUN useradd --system --no-create-home aiswire
USER aiswire

EXPOSE 8080
CMD ["python", "-m", "aiswire"]
