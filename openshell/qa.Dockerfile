FROM ghcr.io/astral-sh/uv:0.9.29@sha256:db9370c2b0b837c74f454bea914343da9f29232035aa7632a1b14dc03add9edb AS uv
FROM node:24.24.0-trixie-slim@sha256:dba4ec110a0d6a2f5c030319586a231e634325e344b80577e25f9cbf303aa6f7 AS claw
RUN npm install --global --prefix /usr/local --ignore-scripts --no-audit --no-fund openclaw@2026.12.13
RUN openclaw --version

FROM python:3.13-slim-trixie@sha256:70729b46c69b4f1e97c4822c1af3df53a1476cf5ddc6c087c0c10bc3a5678c2f AS base
RUN groupadd -g 1000 sandbox && useradd -u 1000 -g sandbox -d /sandbox -s /bin/bash sandbox \
 && install -d -m 0700 -o sandbox -g sandbox /sandbox

FROM base AS app
WORKDIR /app
COPY --from=uv /uv /usr/bin/uv
COPY pyproject.toml uv.lock ./
COPY src/payout_detective/ src/payout_detective/
RUN UV_PYTHON_DOWNLOADS=never uv sync --locked --no-dev --no-editable && chmod -R a+rX /app/.venv

FROM base AS probe
COPY --chmod=0444 openshell/workload.py openshell/reader_guard.py /app/
COPY fixtures/internal/ /evidence/internal/
COPY fixtures/provider/ /evidence/provider/
COPY fixtures/ingress/ /evidence/ingress/
RUN chmod 0555 /app && find /evidence -type f -exec chmod 0444 {} + && find /evidence -type d -exec chmod 0555 {} + \
 && test "$(find /evidence -type f | wc -l)" = 18
ENV HOME=/sandbox TMPDIR=/sandbox PYTHONDONTWRITEBYTECODE=1
USER sandbox
WORKDIR /sandbox
CMD ["/bin/sleep", "infinity"]

FROM probe AS workload
COPY --from=claw /usr/local/bin/node /usr/local/bin/node
COPY --link --from=claw /usr/local/lib/node_modules/openclaw /usr/local/lib/node_modules/openclaw
COPY --from=app /app/.venv /app/.venv
COPY runtime/openclaw/prompt/ /app/runtime/openclaw/prompt/
USER root
RUN chmod -R a+rX /app/runtime && ln -s ../lib/node_modules/openclaw/openclaw.mjs /usr/local/bin/openclaw \
 && printf '/app\nimport reader_guard; reader_guard.activate()\n' > /app/.venv/lib/python3.13/site-packages/payout-reader.pth
ENV PATH="/app/.venv/bin:/usr/local/bin:/usr/bin:/bin"
USER sandbox
