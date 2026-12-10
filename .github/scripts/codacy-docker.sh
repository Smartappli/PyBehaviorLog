#!/usr/bin/env bash
set -euo pipefail

# Codacy 7 passes local engine settings in options. Its Trivy engine reads
# tools[].patterns. Keep the file list that Codacy selected for this run.
request=
trivy=false
for arg in "$@"; do
  case "$arg" in
    *:/.codacyrc) request=${arg%:/.codacyrc} ;;
    codacy/codacy-trivy:*) trivy=true ;;
    *) continue ;;
  esac
done

if [[ ${1:-} == run && $trivy == true ]]; then
  configured=$(jq -ce '
    if (.options.patterns | type == "array" and length > 0) then
      (.tools[] | select(.name == "trivy") | .patterns) = .options.patterns
    else error("Missing engines.trivy.patterns in .codacy.yml") end
  ' "${request:?Missing Codacy request mount}")
  printf '%s\n' "$configured" > "$request"
fi

exec docker "$@"
