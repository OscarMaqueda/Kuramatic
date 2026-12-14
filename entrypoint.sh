#!/bin/sh
# Kuramatic starts as root only to choose its user, then drops to it for good (su-exec).
#   PUID/PGID set     -> that user
#   otherwise         -> whoever owns the data folder on the host (mkdir data && docker compose up just works)
#   folder is root's  -> 1000:1000 (Docker created ./data itself)
# Files in the data folder that belong to someone else are handed to that user. Started with
# compose `user:` (not root), nothing is changed and the app checks the folder itself.
set -eu
DATA="${KURAMATIC_DATA_DIR:-/data}"
if [ "$(id -u)" != "0" ]; then
  exec "$@"
fi
mkdir -p "$DATA"
owner_uid=$(stat -c %u "$DATA")
owner_gid=$(stat -c %g "$DATA")
if [ "$owner_uid" = "0" ]; then owner_uid=1000; owner_gid=1000; fi
uid="${PUID:-$owner_uid}"
gid="${PGID:-$owner_gid}"
case "$uid$gid" in *[!0-9]*|'') echo "Kuramatic: PUID and PGID must be numbers." >&2; exit 1;; esac
if [ "$uid" = "0" ]; then
  echo "Kuramatic does not run as root: set PUID/PGID to a normal user (or leave them empty)." >&2
  exit 1
fi
if [ -n "$(find "$DATA" \( ! -user "$uid" -o ! -group "$gid" \) -print -quit)" ]; then
  echo "Kuramatic: giving $DATA to $uid:$gid"
  find "$DATA" \( ! -user "$uid" -o ! -group "$gid" \) -exec chown -h "$uid:$gid" {} +
fi
exec su-exec "$uid:$gid" "$@"
