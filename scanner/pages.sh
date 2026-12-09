#!/bin/sh
# Helper for the workflow. "restore" brings back the data of the previous run from the gh-pages
# branch; "publish" saves watchlist changes to main and replaces gh-pages with the fresh site.
set -e

case "$1" in
  restore)
    if git fetch --depth=1 origin gh-pages 2>/dev/null; then
      for f in data.json state.json analysis.json; do
        if git cat-file -e "FETCH_HEAD:$f" 2>/dev/null; then
          git show "FETCH_HEAD:$f" > "docs/$f"
        fi
      done
      echo "restored previous data"
    else
      echo "no gh-pages branch yet: first run"
    fi
    ;;
  publish)
    git config user.name "stock-watch-bot"
    git config user.email "actions@users.noreply.github.com"
    if ! git diff --quiet -- watchlist.json; then
      git add watchlist.json
      git commit -q -m "watchlist updated from Telegram"
      git push -q "${PUSH_URL:-origin}" HEAD:main || echo "[warn] could not save the watchlist to main"
    fi
    site=$(mktemp -d)
    cp -r docs/. "$site"
    touch "$site/.nojekyll"
    cd "$site"
    git init -q -b gh-pages
    git config user.name "stock-watch-bot"
    git config user.email "actions@users.noreply.github.com"
    git add -A
    git commit -q -m "site $(date -u +%Y-%m-%dT%H:%MZ)"
    git push -q -f "${PUSH_URL:?PUSH_URL is not set}" gh-pages
    echo "published"
    ;;
  *)
    echo "usage: pages.sh restore|publish" >&2
    exit 2
    ;;
esac
