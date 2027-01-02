#!/bin/sh
# Helper for the workflow.
#   restore: brings back the previous scan's data (from the "data" branch; older runs kept it on gh-pages)
#   publish: saves watchlist changes to main, replaces the "data" branch with the fresh data, and rebuilds
#            the site on gh-pages only when the page itself changed or once an hour. GitHub Pages allows
#            about 10 builds an hour, while the data changes every 5 minutes; the page reads the data
#            straight from the "data" branch, so it stays fresh without a Pages build.
set -e
DATA_FILES="data.json state.json analysis.json"
# Evidence for learning: years of bars, the full event archive, study results. Large and slow to change, so
# it lives on its own "research" branch and is pushed only when it changed, at most every 10 minutes.
RESEARCH_FILES="bars.json archive.json study.json model.json hours.json session.json"
SITE_FILES="index.html manifest.json icon-192.png icon-512.png sw.js"
STAMP=${PAGES_STAMP:-/tmp/stock-watch-pages}

push_dir() {   # push_dir <dir> <branch> <message>
  (cd "$1" && git init -q -b "$2" && git config user.name "stock-watch-bot" \
    && git config user.email "actions@users.noreply.github.com" && git add -A \
    && git commit -q -m "$3" && git push -q -f "${PUSH_URL:?PUSH_URL is not set}" "$2")
}

case "$1" in
  restore)
    src=""
    if git fetch -q --depth=1 origin data 2>/dev/null; then src=FETCH_HEAD
    elif git fetch -q --depth=1 origin gh-pages 2>/dev/null; then src=FETCH_HEAD; fi
    if [ -n "$src" ]; then
      for f in $DATA_FILES; do
        if git cat-file -e "$src:$f" 2>/dev/null; then git show "$src:$f" > "docs/$f"; fi
      done
      echo "restored previous data"
      if git fetch -q --depth=1 origin research 2>/dev/null; then
        for f in $RESEARCH_FILES; do
          if git cat-file -e "FETCH_HEAD:$f" 2>/dev/null; then git show "FETCH_HEAD:$f" > "docs/$f"; fi
        done
        echo "restored research files"
      fi
    else
      echo "no data yet: first run"
    fi
    # what the live site was built from, so an unchanged page is not rebuilt
    if git fetch -q --depth=1 origin gh-pages 2>/dev/null && git cat-file -e "FETCH_HEAD:.site-hash" 2>/dev/null; then
      git show "FETCH_HEAD:.site-hash" > "$STAMP.hash"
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
    d=$(mktemp -d)
    for f in $DATA_FILES; do [ -f "docs/$f" ] && cp "docs/$f" "$d/"; done
    push_dir "$d" data "data $(date -u +%Y-%m-%dT%H:%MZ)"
    rm -rf "$d"
    echo "data published"

    rhash=$(cd docs && cat $RESEARCH_FILES 2>/dev/null | sha1sum | cut -c1-40)
    rlast=$(cat "$STAMP.rtime" 2>/dev/null || echo 0)
    if [ "$rhash" != "$(cat "$STAMP.rhash" 2>/dev/null)" ] && [ $(( $(date +%s) - rlast )) -ge 600 ]; then
      r=$(mktemp -d)
      for f in $RESEARCH_FILES; do [ -f "docs/$f" ] && cp "docs/$f" "$r/"; done
      if [ -n "$(ls "$r")" ] && push_dir "$r" research "research $(date -u +%Y-%m-%dT%H:%MZ)"; then
        echo "$rhash" > "$STAMP.rhash"
        date +%s > "$STAMP.rtime"
        echo "research published"
      fi
      rm -rf "$r"
    fi

    hash=$(cd docs && cat $SITE_FILES | sha1sum | cut -c1-40)
    now=$(date +%s)
    last=$(cat "$STAMP.time" 2>/dev/null || echo 0)
    if [ "$hash" != "$(cat "$STAMP.hash" 2>/dev/null)" ] || [ $((now - last)) -ge 3600 ]; then
      site=$(mktemp -d)
      cp -r docs/. "$site"
      rm -f "$site/state.json"
      for f in $RESEARCH_FILES; do rm -f "$site/$f"; done
      echo "$hash" > "$site/.site-hash"
      touch "$site/.nojekyll"
      push_dir "$site" gh-pages "site $(date -u +%Y-%m-%dT%H:%MZ)"
      rm -rf "$site"
      echo "$hash" > "$STAMP.hash"
      echo "$now" > "$STAMP.time"
      echo "site published"
    fi
    ;;
  *)
    echo "usage: pages.sh restore|publish" >&2
    exit 2
    ;;
esac
