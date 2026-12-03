#!/usr/bin/env bash
set -euo pipefail

action=$1
state_dir=$2
ref=refs/heads/research-state
mkdir -p "$state_dir"

allowed_path() {
  [[ $1 == state.enc || $1 == state.manifest || $1 =~ ^blocks/[a-f0-9]{64}$ ]]
}

case "$action" in
  fetch)
    if [[ -n "$(ls -A "$state_dir")" ]]; then
      echo 'Fetch requires a new or empty checkpoint directory' >&2
      exit 1
    fi
    if ! remote=$(git ls-remote --heads origin "$ref"); then
      echo 'Unable to read the research checkpoint branch' >&2
      exit 1
    fi
    if [[ -n "$remote" ]]; then
      git fetch --no-tags --depth=1 origin "$ref"
      git rev-parse FETCH_HEAD > "$state_dir/parent"
      paths=$(git ls-tree -r --name-only FETCH_HEAD)
      while IFS= read -r path; do
        allowed_path "$path" || { echo 'Invalid research checkpoint tree' >&2; exit 1; }
        mkdir -p "$state_dir/$(dirname "$path")"
        git show "FETCH_HEAD:$path" > "$state_dir/$path"
      done <<< "$paths"
      [[ -f "$state_dir/state.manifest" || -f "$state_dir/state.enc" ]] || {
        echo 'Existing remote checkpoint has no restorable manifest' >&2
        exit 1
      }
    else
      : > "$state_dir/parent"
    fi
    ;;
  publish)
    files=(state.enc)
    if [[ -f "$state_dir/publish.list" ]]; then
      mapfile -t files < "$state_dir/publish.list"
    fi
    inputs=()
    for path in "${files[@]}"; do
      allowed_path "$path" || { echo 'Invalid research checkpoint path' >&2; exit 1; }
      inputs+=("$state_dir/$path")
    done
    ids=$(printf '%s\n' "${inputs[@]}" | git hash-object -w --stdin-paths)
    mapfile -t blobs <<< "$ids"
    [[ ${#files[@]} -gt 0 && ${#files[@]} -eq ${#blobs[@]} ]]
    index="$state_dir/publish.index"
    GIT_INDEX_FILE="$index" git read-tree --empty
    for ((i=0; i<${#files[@]}; i++)); do
      printf '100644 %s\t%s\n' "${blobs[i]}" "${files[i]}"
    done | GIT_INDEX_FILE="$index" git update-index --index-info
    tree=$(GIT_INDEX_FILE="$index" git write-tree)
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
