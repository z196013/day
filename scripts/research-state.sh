#!/usr/bin/env bash
set -euo pipefail

action=$1
state_dir=$2
ref=refs/heads/research-state
mkdir -p "$state_dir"

case "$action" in
  fetch)
    if ! remote=$(git ls-remote --heads origin "$ref"); then
      echo 'Unable to read the research checkpoint branch' >&2
      exit 1
    fi
    if [[ -n "$remote" ]]; then
      git fetch --no-tags --depth=1 origin "$ref"
      git rev-parse FETCH_HEAD > "$state_dir/parent"
      git show FETCH_HEAD:state.enc > "$state_dir/state.enc"
    else
      : > "$state_dir/parent"
    fi
    ;;
  publish)
    blob=$(git hash-object -w "$state_dir/state.enc")
    tree=$(printf '100644 blob %s\tstate.enc\n' "$blob" | git mktree)
    parent=$(cat "$state_dir/parent")
    parents=()
    if [[ -n "$parent" ]]; then parents=(-p "$parent"); fi
    commit=$(git -c user.name='github-actions[bot]' \
      -c user.email='41898282+github-actions[bot]@users.noreply.github.com' \
      commit-tree "$tree" "${parents[@]}" -m 'Save encrypted research checkpoint')
    git push origin "$commit:$ref"
    printf '%s\n' "$commit" > "$state_dir/parent"
    ;;
  *) echo 'Unknown research checkpoint action' >&2; exit 2 ;;
esac
