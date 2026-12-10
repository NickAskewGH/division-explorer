set positional-arguments

[private]
default:
    @just --list

check: lint format-check typecheck test

setup:
    uv sync --locked

lint:
    uv run --locked ruff check .

format:
    uv run --locked ruff format .

format-check:
    uv run --locked ruff format --check .

typecheck:
    uv run --locked pyright

test *args:
    uv run --locked python -m pytest "$@"

# Build or reopen the local Commons division 1874 example.
pilot:
    uv run --locked python examples/commons_pilot.py

# Import the full historical corpus; completed source files can be replayed offline.
backfill *args:
    OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false uv run --locked python -m division_ledger.sync "$@"

daily *args:
    OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false uv run --locked python -m division_ledger.sync --daily "$@"

# Start the local backend.
run *args:
    #!/bin/sh
    set -eu
    unit=division-ledger-web.service
    if [ "$#" -eq 0 ] && [ "$PWD" -ef "$(systemctl --user show "$unit" --property=WorkingDirectory --value 2>/dev/null)" ]; then
        systemctl --user start "$unit"
        echo "Division Explorer is running at http://127.0.0.1:8765/"
    else
        exec just serve "$@"
    fi

serve *args:
    uv run --locked python -m division_ledger.server "$@"

services:
    uv run --locked python services/install.py

# Open the local SQL shell, or run the quoted query supplied as an argument.
sql *args:
    uv run --locked python -m sqlite3 "${DIVISION_LEDGER_DATA:-data}/ledger.sqlite3" "$@"

coverage:
    just sql 'SELECT series,records,earliest,latest FROM archive_coverage'

sic *args:
    uv run --locked python -m division_ledger.curate "$@"
