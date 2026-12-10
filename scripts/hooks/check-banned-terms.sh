#!/usr/bin/env bash
# Pre-commit hook: block commits containing banned terms.
#
# Usage: check-banned-terms.sh [--config PATH] [--var NAME] FILE...
#
# Reads the variable named by --var (default: BANNED_TERMS; comma-separated,
# case-insensitive terms) from the config file named by --config (default:
# ~/.banned-terms). The config is a sourced env
# file, so an optional `export ` prefix is tolerated. Keeping the term list in
# a machine-local file (never in the repo) is what lets this generic hook ship
# in a public boilerplate without leaking the terms it enforces.
#
#   - config file missing        -> FAIL LOUD (exit 2): a leak gate that
#                                   silently passes is worse than no gate,
#                                   because the repo believes it is protected.
#   - config present, key unset  -> pass (exit 0): nothing configured to block.
#   - banned term found in files -> FAIL (exit 1).
set -euo pipefail

CONFIG="${HOME}/.banned-terms"
VAR="BANNED_TERMS"

# Parse flags; every remaining positional arg is a file to scan. Consuming the
# flags here is what stops `--config`/its value from leaking into the file loop.
files=()
while [ "$#" -gt 0 ]; do
  case "$1" in
    --config)
      [ "$#" -ge 2 ] || { echo "check-banned-terms: --config needs a path" >&2; exit 2; }
      CONFIG="$2"
      shift 2
      ;;
    --config=*)
      CONFIG="${1#--config=}"
      shift
      ;;
    --var)
      [ "$#" -ge 2 ] || { echo "check-banned-terms: --var needs a name" >&2; exit 2; }
      VAR="$2"
      shift 2
      ;;
    --var=*)
      VAR="${1#--var=}"
      shift
      ;;
    *)
      files+=("$1")
      shift
      ;;
  esac
done

# pre-commit passes the entry verbatim, so a leading ~ arrives unexpanded.
case "$CONFIG" in
  "~") CONFIG="$HOME" ;;
  "~/"*) CONFIG="$HOME/${CONFIG#\~/}" ;;
esac

case "$VAR" in
  ""|[0-9]*|*[!A-Za-z0-9_]*) echo "check-banned-terms: --var must be a shell variable name, got: $VAR" >&2; exit 2 ;;
esac

# Fail loud on a misconfigured gate rather than silently skipping the check.
if [ ! -f "$CONFIG" ]; then
  echo "check-banned-terms: config file not found: $CONFIG" >&2
  echo "Create it (with an optional $VAR=... line) or fix the" >&2
  echo "--config path in .pre-commit-config.yaml. Refusing to pass silently." >&2
  exit 2
fi

# Extract the $VAR value (comma-separated).
# `|| true` so a no-match grep does not abort under `set -o pipefail`/`set -e`
# when the config exists but defines no banned terms.
TERMS=$(grep -E "^(export[[:space:]]+)?${VAR}=" "$CONFIG" 2>/dev/null | head -1 | cut -d'=' -f2- | tr -d '"' | tr -d "'" || true)
[ -n "$TERMS" ] || exit 0

# Build grep pattern: word-boundary match for each term.
PATTERN=""
IFS=',' read -ra TERM_ARRAY <<< "$TERMS"
for term in "${TERM_ARRAY[@]}"; do
  term=$(echo "$term" | xargs)  # trim whitespace
  [ -n "$term" ] || continue
  [ -n "$PATTERN" ] && PATTERN="$PATTERN|"
  PATTERN="$PATTERN\\b${term}\\b"
done
[ -n "$PATTERN" ] || exit 0

# Nothing staged to scan (bash 3.2 treats an empty array as unset under `set -u`).
[ "${#files[@]}" -gt 0 ] || exit 0

# Check staged files.
FOUND=0
for file in "${files[@]}"; do
  [ -f "$file" ] || continue
  if grep -iEn "$PATTERN" "$file" 2>/dev/null; then
    echo "^^^ Banned term found in: $file"
    echo "These terms must not appear in this repo."
    echo "Configured in: $CONFIG ($VAR)"
    echo ""
    FOUND=1
  fi
done

exit "$FOUND"
