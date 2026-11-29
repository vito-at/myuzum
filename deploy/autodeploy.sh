#!/bin/sh
# Автообновление: если в ветке появились новые коммиты — подтянуть и пересобрать систему.
# Запускается таймером systemd раз в 2 минуты (см. deploy/install-autodeploy.sh).
set -eu
APP_DIR=/opt/myuzum
BRANCH=claude/uzum-market-sales-system-r0upoc
LOG=/var/log/myuzum-deploy.log

cd "$APP_DIR"
exec 9>/tmp/myuzum-autodeploy.lock
flock -n 9 || exit 0   # предыдущее обновление ещё идёт

git fetch -q origin "$BRANCH"
LOCAL=$(git rev-parse HEAD)
REMOTE=$(git rev-parse FETCH_HEAD)
[ "$LOCAL" = "$REMOTE" ] && exit 0

{
  echo "$(date -Is) обновление $(git rev-parse --short "$LOCAL") -> $(git rev-parse --short "$REMOTE")"
  git merge --ff-only -q FETCH_HEAD
  GIT_COMMIT=$(git rev-parse --short HEAD) docker compose -f docker-compose.yml -f deploy/docker-compose.shared.yml \
    up -d --build --remove-orphans
  docker image prune -f >/dev/null
  echo "$(date -Is) готово: $(git log --oneline -1)"
} >>"$LOG" 2>&1 || { echo "$(date -Is) ОШИБКА обновления, см. выше" >>"$LOG"; exit 1; }
