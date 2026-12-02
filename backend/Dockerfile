# Sidwell API. One image for Sidwell's hosted service and for a customer's
# own environment; settings decide the difference (docs/deployment/).
#
#   API replicas:   docker run sidwell-api
#   worker (1):     docker run -e SCHEDULER_ENABLED=true sidwell-api
#   migrations:     docker run sidwell-api migrate        (a release job)

# --- build: compile wheels with the toolchain, which the final image never gets
FROM python:3.11-slim AS build
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
RUN apt-get update && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /build
COPY requirements.txt constraints.txt ./
# -c pins the resolved versions to the set the suite is green against. The CI
# job already does this; without it here, the image that actually serves
# production resolves whatever requirements.txt's upper bounds allow on build
# day, so a green CI run says nothing about what shipped.
RUN pip wheel --wheel-dir /wheels -r requirements.txt -c constraints.txt

# --- runtime ---------------------------------------------------------------------
FROM python:3.11-slim
# Empty by default so the runtime falls through to the platform's own commit
# variable (Render sets RENDER_GIT_COMMIT). A literal default here is what
# made every image report "local".
ARG SIDWELL_BUILD=
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8080 \
    SIDWELL_BUILD=${SIDWELL_BUILD} \
    # The hosted service migrates on start (one instance); a customer install
    # sets this to false and runs `migrate` as a release job instead.
    RUN_MIGRATIONS_ON_START=true \
    WEB_CONCURRENCY=2

RUN groupadd --system --gid 10001 sidwell \
    && useradd --system --uid 10001 --gid sidwell --home-dir /app --shell /usr/sbin/nologin sidwell

WORKDIR /app
COPY --from=build /wheels /wheels
RUN pip install --no-cache-dir --no-index --find-links=/wheels /wheels/* && rm -rf /wheels

COPY --chown=sidwell:sidwell . .
RUN chmod +x /app/docker-entrypoint.sh

USER 10001:10001
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8080\")}/api/health/live', timeout=4)" || exit 1

ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["serve"]
