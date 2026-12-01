#!/bin/sh
# Mounted volumes are usually root-owned; fix that, then drop privileges.
set -e
mkdir -p /data/uploads
chown -R app:app /data
exec gosu app "$@"
