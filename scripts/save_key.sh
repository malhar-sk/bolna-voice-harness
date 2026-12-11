#!/usr/bin/env bash
# Save the Bolna API key to a private file outside the repo, without echoing it.
# Run in Git Bash:  bash scripts/save_key.sh
set -euo pipefail
umask 077
dir="${BOLNA_KEY_DIR:-$HOME/.config/bolna-harness}"
mkdir -p "$dir"
printf 'Paste your Bolna API key (typing is hidden), then press Enter: '
IFS= read -rs key
echo
key="${key//[$'\r\n ']/}"
if [ -z "$key" ]; then echo "Nothing was pasted. Nothing saved."; exit 1; fi
printf '%s' "$key" > "$dir/api_key"
echo "Saved ${#key} characters to $dir/api_key (only your user can read it)."
