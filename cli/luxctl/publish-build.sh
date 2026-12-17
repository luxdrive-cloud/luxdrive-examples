#!/usr/bin/env sh
# Publishes a build output to a LUXDrive folder from CI, then downloads it again to prove it arrived intact.
#   LUXCTL_ENDPOINT   the origin of your LUXDrive server, e.g. https://app.luxdrive.cloud
#   LUXCTL_TOKEN      a personal access token (lxd_pat_...) with files.read, files.write and versions.write,
#                     kept in your CI's secret store
#   PROJECT_ID, FOLDER_NODE_ID   where the file goes (`luxctl content ls` and `luxctl content ls <nodeId>` show them)
# Usage: ./publish-build.sh <file>
set -eu

file="${1:?usage: publish-build.sh <file>}"
: "${LUXCTL_ENDPOINT:?set LUXCTL_ENDPOINT}" "${LUXCTL_TOKEN:?set LUXCTL_TOKEN}"
: "${PROJECT_ID:?set PROJECT_ID}" "${FOLDER_NODE_ID:?set FOLDER_NODE_ID}"

# With LUXCTL_TOKEN set, luxctl needs no stored login: nothing is written to the build machine.
output=$(luxctl content upload "$file" --project "$PROJECT_ID" --parent "$FOLDER_NODE_ID")
echo "$output"
document_id=$(printf '%s\n' "$output" | awk '/^  document:/ { print $2 }')

# The download is checksum-verified by luxctl; a mismatch fails the job.
luxctl content download "$document_id" -o "check-$(basename "$file")"
echo "published $file as document $document_id"
