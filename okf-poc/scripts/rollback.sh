#!/usr/bin/env bash
# Roll back a merged knowledge-base pull request: revert its commit on a new branch and
# regenerate the voice agent's copy of the knowledge. See okf-poc/docs/MAINTAINER.md.
#
# Usage: okf-poc/scripts/rollback.sh <pr-number> [--execute] [--commit <sha>]
#
#   (default)        dry run: show the commit and files that would be reverted; change nothing
#   --execute        create branch rollback/pr-<n>, revert the commit there, re-run the sync
#   --commit <sha>   the commit the pull request landed as; without it the script asks
#                    GitHub (`gh pr view`), which needs the gh CLI signed in
#
# It never pushes and never touches main. You push the branch and open a pull request, so
# the rollback is reviewed and CI-checked like any other change; merging it starts the
# reindex-and-deploy workflow, which rebuilds the search index.
set -euo pipefail

PR="" EXECUTE=0 COMMIT=""
while [ $# -gt 0 ]; do
  case "$1" in
    --execute) EXECUTE=1 ;;
    --commit) COMMIT="${2:?--commit needs a sha}"; shift ;;
    -h|--help) sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) if [ -z "$PR" ] && [[ "$1" =~ ^[0-9]+$ ]]; then PR="$1"; else echo "Unexpected argument: $1" >&2; exit 2; fi ;;
  esac
  shift
done
[ -n "$PR" ] || { echo "Usage: $0 <pr-number> [--execute] [--commit <sha>]" >&2; exit 2; }

ROOT="$(git rev-parse --show-toplevel)"
cd "$ROOT"

if [ -z "$COMMIT" ]; then
  command -v gh >/dev/null || { echo "gh is not installed; pass --commit <sha> instead" >&2; exit 1; }
  STATE="$(gh pr view "$PR" --json state -q .state)"
  [ "$STATE" = "MERGED" ] || { echo "Pull request #$PR is $STATE, not merged: nothing to roll back" >&2; exit 1; }
  COMMIT="$(gh pr view "$PR" --json mergeCommit -q .mergeCommit.oid)"
fi
COMMIT="$(git rev-parse --verify --quiet "${COMMIT}^{commit}")" \
  || { echo "Commit not found locally. Run: git pull" >&2; exit 1; }
git merge-base --is-ancestor "$COMMIT" HEAD \
  || { echo "Commit $COMMIT is not in the current branch. Check out an up-to-date main first." >&2; exit 1; }

# A merge commit has two parents; reverting it means going back to the first (main's side).
PARENTS="$(git rev-list --parents -n 1 "$COMMIT" | wc -w)"
REVERT=(git revert --no-edit)
[ "$PARENTS" -gt 2 ] && REVERT+=(-m 1)

BRANCH="rollback/pr-$PR"
echo "Pull request #$PR landed as: $(git log -1 --format='%h %s' "$COMMIT")"
echo "Files it changed:"
git diff --stat "${COMMIT}^" "$COMMIT" | sed 's/^/  /'

if [ "$EXECUTE" -ne 1 ]; then
  echo
  echo "Dry run. With --execute this would:"
  echo "  1. create branch $BRANCH from $(git rev-parse --short HEAD)"
  echo "  2. run: ${REVERT[*]} $(git rev-parse --short "$COMMIT")"
  echo "  3. re-run scripts/sync_okf.py and scripts/build_vocabulary.py if present, and commit what they change"
  echo "Nothing was changed."
  exit 0
fi

[ -z "$(git status --porcelain)" ] || { echo "The working tree has uncommitted changes; commit or discard them first." >&2; exit 1; }
git switch -c "$BRANCH"
"${REVERT[@]}" "$COMMIT"

# The voice agent reads generated copies of the entries; bring them back in step.
if [ -f scripts/sync_okf.py ] && command -v uv >/dev/null; then
  uv run python scripts/sync_okf.py
  [ -f scripts/build_vocabulary.py ] && uv run python scripts/build_vocabulary.py
  if [ -n "$(git status --porcelain knowledge)" ]; then
    git add knowledge
    git commit -m "Regenerate the agent's knowledge after rolling back #$PR"
  fi
fi

echo
echo "Rolled back #$PR on branch $BRANCH. Next:"
echo "  git push -u origin $BRANCH"
echo "  open a pull request; when it is merged the search index is rebuilt and deployed"
