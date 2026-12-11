FROM python:3.12-slim

WORKDIR /app

# git: the Review, Explain and Git tabs read this repo's real history at
# runtime (git log / show / blame). Without the binary they can only say
# "unavailable".
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

# Runtime + dev dependencies, read from pyproject.toml so the image can't
# drift from it. Dev tools are needed at runtime: the Telemetry tab runs
# the real ruff/mypy/pytest/radon/bandit/pip-audit on this checkout.
# (Not `pip install .[dev]` - pyproject declares no [build-system]; the
# app runs straight from source.)
COPY pyproject.toml .
RUN python -c "import tomllib; p = tomllib.load(open('pyproject.toml', 'rb'))['project']; print('\n'.join(p['dependencies'] + p['optional-dependencies']['dev']))" > /tmp/requirements.txt \
    && pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

# Source, tests and .git (real history) - see .dockerignore for what stays out.
COPY . .
RUN git config --global --add safe.directory /app

EXPOSE 8321

CMD ["python", "app.py"]
