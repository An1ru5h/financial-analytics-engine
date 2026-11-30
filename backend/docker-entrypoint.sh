#!/bin/sh
# Container entrypoint.
#   serve    run the API (default). Migrates first only if RUN_MIGRATIONS_ON_START=true.
#   migrate  bring the database schema up to this version, then exit (release job).
#   check    print the settings problems that would stop the API starting, then exit.
#   *        run anything else (a shell, a one-off script).
set -eu

case "${1:-serve}" in
  migrate)
    exec alembic upgrade head
    ;;
  check)
    exec python -c "from app.core.config import check_settings, settings; p = check_settings(settings); print('\n'.join(p) or 'Settings OK'); raise SystemExit(1 if p else 0)"
    ;;
  serve)
    if [ "${RUN_MIGRATIONS_ON_START:-false}" = "true" ]; then
      alembic upgrade head
    fi
    # The scheduler lives inside the API process, so an instance running it
    # gets one worker; otherwise every worker would run each scheduled pull.
    workers="${WEB_CONCURRENCY:-2}"
    case "$(echo "${SCHEDULER_ENABLED:-true}" | tr '[:upper:]' '[:lower:]')" in
      false|0|no|off) ;;
      *) workers=1 ;;
    esac
    exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8080}" \
      --workers "$workers" --proxy-headers --forwarded-allow-ips="${FORWARDED_ALLOW_IPS:-127.0.0.1}" \
      --no-server-header
    ;;
  *)
    exec "$@"
    ;;
esac
