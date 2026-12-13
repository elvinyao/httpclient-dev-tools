#!/usr/bin/env bash
# Install the built wheel into a clean Python 3.9 environment and import every
# backend, so a packaging mistake (missing module, missing py.typed, wrong
# extras) fails before the package reaches PyPI.
set -euo pipefail

cd "$(dirname "$0")/.."
version="$(grep -m1 '^version = ' pyproject.toml | cut -d'"' -f2)"
wheel="dist/resilient_http_client-${version}-py3-none-any.whl"
sdist="dist/resilient_http_client-${version}.tar.gz"
test -f "$wheel" || { echo "missing $wheel" >&2; exit 1; }
test -f "$sdist" || { echo "missing $sdist" >&2; exit 1; }

venv="$(mktemp -d)/venv"
uv venv --quiet --python 3.9 "$venv"
uv pip install --quiet --python "$venv" "resilient-http-client[all] @ file://${PWD}/${wheel}"

"$venv/bin/python" - "$version" <<'PY'
import importlib.metadata
import importlib.resources
import sys

import resilient_http_client
import resilient_http_client.aiohttp
import resilient_http_client.httpx

expected = sys.argv[1]
installed = importlib.metadata.version("resilient-http-client")
assert installed == expected, (installed, expected)
assert importlib.resources.files("resilient_http_client").joinpath("py.typed").is_file()
assert importlib.metadata.metadata("resilient-http-client")["License-Expression"] == "MIT"
resilient_http_client.create_session(resilient_http_client.create_retry(), timeout=(3, 20)).close()
print(f"resilient-http-client {installed} imports cleanly")
PY
