#!/usr/bin/env bash
# Rewrites the author/committer of every commit to YOUR GitHub identity while
# keeping the original commit dates, so the history shows on your profile.
#
#   ./scripts/set-git-author.sh "Your Name" "you@example.com"
#
# Use the email registered on GitHub (or your <id>+<user>@users.noreply.github.com).
set -euo pipefail
NAME="${1:?usage: $0 \"Your Name\" you@example.com}"
EMAIL="${2:?usage: $0 \"Your Name\" you@example.com}"
export FILTER_BRANCH_SQUELCH_WARNING=1
git filter-branch -f --env-filter "
export GIT_AUTHOR_NAME='$NAME'
export GIT_AUTHOR_EMAIL='$EMAIL'
export GIT_COMMITTER_NAME='$NAME'
export GIT_COMMITTER_EMAIL='$EMAIL'
" -- --all
rm -rf .git/refs/original
echo "Done. Verify with: git log --format='%h %an <%ae> %ad %s' | head"
