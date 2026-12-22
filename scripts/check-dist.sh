#!/usr/bin/env bash
# Install the built wheel into a clean Python 3.9 environment and verify its
# metadata, typing marker, public entry points, and minimal dependencies
# before the package reaches PyPI.
set -euo pipefail

cd "$(dirname "$0")/.."
version="$(grep -m1 '^version = ' pyproject.toml | cut -d'"' -f2)"
wheel="dist/resilient_http_client-${version}-py3-none-any.whl"
sdist="dist/resilient_http_client-${version}.tar.gz"
test -f "$wheel" || { echo "missing $wheel" >&2; exit 1; }
test -f "$sdist" || { echo "missing $sdist" >&2; exit 1; }

tmp_dir="$(mktemp -d)"
trap 'rm -rf "$tmp_dir"' EXIT
venv="${tmp_dir}/venv"

uv venv --quiet --python 3.9 "$venv"
uv pip install --quiet --python "$venv" "${PWD}/${wheel}"

"$venv/bin/python" - "$version" <<'PY'
import importlib.metadata
import importlib.resources
import importlib.util
import sys

import resilient_http_client

expected = sys.argv[1]
installed = importlib.metadata.version("resilient-http-client")
assert installed == expected, (installed, expected)
assert importlib.resources.files("resilient_http_client").joinpath("py.typed").is_file()
assert importlib.metadata.metadata("resilient-http-client")["License-Expression"] == "MIT"

for unexpected in ("httpx", "aiohttp"):
    assert importlib.util.find_spec(unexpected) is None, f"unexpected package installed: {unexpected}"
    assert unexpected not in sys.modules, f"unexpected module imported: {unexpected}"
    assert importlib.util.find_spec(f"resilient_http_client.{unexpected}") is None, (
        f"unexpected submodule present: resilient_http_client.{unexpected}"
    )

resilient_http_client.create_session(resilient_http_client.create_retry(), timeout=(3, 20)).close()
resilient_http_client.BaseApiClient("https://example.com").close()
print(f"resilient-http-client {installed} verified cleanly")
PY
