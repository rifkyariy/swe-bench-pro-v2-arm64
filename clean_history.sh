#!/bin/bash
# Remove every commit that is not an ancestor of HEAD, so an agent cannot find the real fix.
# Tracked files go back to HEAD: some V1 images hold leftovers of their build (go.work.sum, yarn.lock), and V2's fixes
# are made against the clean commit. HEAD and untracked files stay as they are. Only for benchmark images: this cannot be undone.
# Usage: clean_history.sh [repo_dir]
set -euo pipefail
if [ $# -gt 0 ]; then cd "$1"; else cd /app 2>/dev/null || cd /testbed; fi
export GIT_CONFIG_COUNT=3 GIT_CONFIG_KEY_2=pack.threads GIT_CONFIG_VALUE_2=2 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0='*' \
       GIT_CONFIG_KEY_1=core.hooksPath GIT_CONFIG_VALUE_1=/dev/null GIT_NO_LAZY_FETCH=1
[ -d .git ] || { echo "no .git folder here"; exit 1; }
head=$(git rev-parse HEAD)
git checkout -q --force HEAD -- .
before=$(git status --porcelain | sort)

git checkout -q --detach
for r in $(git remote); do git remote remove "$r"; done
git for-each-ref --format='%(refname)' --no-merged "$head" | while read -r ref; do git update-ref -d "$ref"; done
rm -f ./.git/FETCH_HEAD ./.git/ORIG_HEAD ./.git/MERGE_HEAD ./.git/CHERRY_PICK_HEAD
find ./.git/hooks ./.git/objects/pack -maxdepth 1 -type f \( -path './.git/hooks/*' -o -name '*.keep' \) -delete
git reflog expire --expire=now --expire-unreachable=now --all
git gc --prune=now --quiet

[ "$(git rev-parse HEAD)" = "$head" ] || { echo "HEAD changed"; exit 1; }
[ "$(git status --porcelain | sort)" = "$before" ] || { echo "working tree changed"; exit 1; }
