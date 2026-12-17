#!/bin/bash
set -e

cd "$(dirname "$(readlink -f "$0")")"

uv run ruff check
uv run ruff format --check
uv run mypy src tests
