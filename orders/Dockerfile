# One image for every orders service; the ROLE variable picks the service (P1.4b).
# The base image is pinned by version and digest, and every Python package by
# version and hash. README.md, "Dependencies", says how to update them.
FROM python:3.14.10-slim-trixie@sha256:9aaa474097d094040649f2162a627c0049b408f52138d980916788d80f04802f AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1 PIP_ROOT_USER_ACTION=ignore
WORKDIR /app
COPY requirements.txt ./
RUN pip install --require-hashes --only-binary=:all: -r requirements.txt

# Lint and unit tests. Build this stage with --target test and run it with
# networking off (README.md, "Tests and lint"); the runtime image never contains it.
FROM base AS test
COPY requirements-dev.txt ./
RUN pip install --require-hashes --only-binary=:all: -r requirements-dev.txt
COPY ruff.toml ./
COPY orders_app ./orders_app
COPY tests ./tests
USER 10001:10001
CMD ["sh", "-c", "ruff check --no-cache . && ruff format --no-cache --check . && python -m unittest discover -s tests -v"]

# The runtime image: the last stage, so a plain build produces it.
FROM base AS runtime
COPY orders_app ./orders_app
USER 10001:10001
CMD ["python", "-m", "orders_app"]
