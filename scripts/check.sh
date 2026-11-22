#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
root=$(pwd)
if [ "${OS:-}" = "Windows_NT" ]; then
    root=$(pwd -W)
    export MSYS_NO_PATHCONV=1
fi

project="counter-check-$(date +%s)-$$"
image="$project-runner"
stage="подготовка проверки"
export HOSTPORT=0
export GREETING="Docker check"

cleanup() {
    code=$?
    trap - EXIT INT TERM
    if [ "$code" -ne 0 ]; then
        printf 'Ошибка: %s (код %s)\n' "$stage" "$code" >&2
    fi
    for name in "$project-runner" "$project-archive"; do
        if docker container inspect "$name" >/dev/null 2>&1; then
            docker rm -f "$name" >/dev/null || code=1
        fi
    done
    docker compose --env-file .env.example -p "$project" -f compose.yaml down -v --rmi local --timeout 10 || code=1
    if docker image inspect "$image" >/dev/null 2>&1; then
        docker image rm "$image" >/dev/null || code=1
    fi
    exit "$code"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

mkdir -p backups
stage="сборка контейнера для Python"
docker build -t "$image" -f scripts/Dockerfile scripts
stage="автоматические проверки"
docker run --rm --name "$project-runner" \
    --mount type=bind,source=/var/run/docker.sock,target=/var/run/docker.sock \
    --mount "type=bind,source=$root,target=/work,readonly" \
    --mount "type=bind,source=$root/backups,target=/backups" \
    "$image" "$project"
