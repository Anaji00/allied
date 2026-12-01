#!/usr/bin/env bash
# Runs the full test suite on a SNAPSHOT copy of the code (app, tests, migrations, scripts), twice, so the working tree can be edited while it runs.
# The snapshot has its own empty data/ and output/ folders: the real data folders are never copied or opened. Usage: scripts/snapshot_test.sh <label>
set -u
label="${1:-snap}"
src="$(cd "$(dirname "$0")/.." && pwd)"
dst="${TEMP:-/tmp}/allied_snapshot_$label"
rm -rf "$dst"
mkdir -p "$dst/data" "$dst/output"
for d in app tests migrations scripts docker; do [ -d "$src/$d" ] && cp -r "$src/$d" "$dst/$d"; done
for f in alembic.ini pytest.ini pyproject.toml requirements.txt setup.cfg conftest.py README.md Dockerfile demo_reset.py docker-compose.yml docker-compose.override.yml .env.example .gitignore Caddyfile; do [ -f "$src/$f" ] && cp "$src/$f" "$dst/$f"; done
: > "$dst/data/allied_enterprise.db"          # an EMPTY stand-in so the tests of the real-file guard have a file of that name to point at; the real database is never copied
cd "$dst" || exit 1
out="${TEMP:-/tmp}/snap_${label}"
for n in ${RUNS:-a b}; do
  python -m pytest tests -q -p no:cacheprovider --tb=short -rx > "${out}_$n.txt" 2>&1
  echo "RUN $n:"
  grep -E "passed|failed" "${out}_$n.txt" | tail -1
  grep -E "^(FAILED|ERROR) tests|^_{3,} test" "${out}_$n.txt" | cut -c1-170 | head -12
done
