#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROJECT_NAME="httpclient-dev-tools"
BASE_IMAGE="python:3.9-bookworm"
IMAGE="${PROJECT_NAME}-agent:py39"

ensure_image() {
  if ! docker image inspect "${IMAGE}" >/dev/null 2>&1; then
    docker build --quiet --tag "${IMAGE}" - >&2 <<EOF
FROM ${BASE_IMAGE}
LABEL agent.project="${PROJECT_NAME}" agent.ephemeral="true"
RUN pip install --no-cache-dir uv
EOF
  fi
}

cleanup() {
  local containers images container_count image_count id

  containers="$(docker ps -aq \
    --filter "label=agent.project=${PROJECT_NAME}" \
    --filter "label=agent.ephemeral=true")"
  container_count=0
  if [[ -n "${containers}" ]]; then
    for id in ${containers}; do
      docker rm -f "${id}" >/dev/null
      container_count=$((container_count + 1))
    done
  fi

  images="$(docker images -q \
    --filter "label=agent.project=${PROJECT_NAME}" \
    --filter "label=agent.ephemeral=true" | sort -u)"
  image_count=0
  if [[ -n "${images}" ]]; then
    for id in ${images}; do
      docker rmi -f "${id}" >/dev/null
      image_count=$((image_count + 1))
    done
  fi

  rm -rf \
    "${PROJECT_ROOT}/.venv" \
    "${PROJECT_ROOT}/.venv-lowest" \
    "${PROJECT_ROOT}/.pytest_cache" \
    "${PROJECT_ROOT}/.ruff_cache" \
    "${PROJECT_ROOT}/.mypy_cache" \
    "${PROJECT_ROOT}/dist" \
    "${PROJECT_ROOT}/build" \
    "${PROJECT_ROOT}"/src/*.egg-info

  echo "removed ${container_count} container(s)"
  echo "removed ${image_count} image(s)"
}

if [[ $# -eq 0 ]]; then
  echo "Usage: bash .agent/run.sh <command> [args...] | cleanup" >&2
  exit 2
fi

if [[ "$1" == "cleanup" ]]; then
  cleanup
  exit 0
fi

ensure_image

docker run --rm -i --init \
  --label "agent.project=${PROJECT_NAME}" \
  --label "agent.ephemeral=true" \
  -e PATH="/workspace/.venv/bin:/usr/local/bin:/usr/bin:/bin" \
  -e UV_CACHE_DIR="/tmp/uv-cache" \
  -e UV_LINK_MODE="copy" \
  -v "${PROJECT_ROOT}:/workspace" \
  -w /workspace \
  "${IMAGE}" \
  "$@"
