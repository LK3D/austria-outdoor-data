#!/usr/bin/env bash
# Ordner der Stundenbilder in den Branch „stunden“ legen. Der Branch hat immer nur einen Commit, der alte wird ersetzt (siehe workflow.yml).
# Aufruf in der Action: bash ablegen.sh <Ordner>     braucht GH_TOKEN und GITHUB_REPOSITORY
set -euo pipefail
cd "$1"
[ -d .git ] || { echo "$1 ist kein eigener Klon"; exit 1; }   # sonst landete alles im Repo darüber
git add -A
git diff --cached --quiet && { echo "nichts Neues"; exit 0; }
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
amend=(); git rev-parse --quiet --verify HEAD >/dev/null && amend=(--amend)
git commit --quiet "${amend[@]}" -m "Stundenbilder $(date -u +%Y-%m-%dT%H:%MZ)"
git push --quiet --force "https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}" HEAD:refs/heads/stunden
