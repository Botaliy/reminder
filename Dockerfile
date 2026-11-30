# The page: built with node, only the static files go on.
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web ./
RUN npm run build

FROM python:3.12-slim

WORKDIR /app

RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock ./
COPY app ./app
COPY --from=web /web/dist ./web/dist

RUN uv sync --frozen --no-dev --compile-bytecode

# Run the venv directly: "uv run" would keep an extra process in memory.
ENV PATH="/app/.venv/bin:$PATH"

# Not root: the data directory on the host belongs to uid 1000
# (chown -R 1000:1000 data once, see the README).
RUN useradd --uid 1000 --no-create-home --shell /usr/sbin/nologin app
USER app

CMD ["python", "-m", "app.main"]
