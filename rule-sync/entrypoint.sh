#!/bin/sh
set -eu

# Persist container env vars so Alpine crond jobs can read them
env | grep -E '^(CF_|CLOUDFLARE_|CONFIG_SECRET_PATH|DATA_DIR|REPO_URL|REPO_BRANCH|REQUEST_|FAIL_ON_MISSING|CLASH_PROVIDER_URL|SURGE_POLICY_PATH|SURGE_HOMEPROXY|HTTP_PROXY|HTTPS_PROXY|NO_PROXY|http_proxy|https_proxy|no_proxy|TZ)=' > /tmp/sync.env || true

# Install /usr/local/bin/sync-now (pull latest repo -> build configs -> sync rules -> deploy CF Pages)
cat <<'EOF' > /usr/local/bin/sync-now
#!/bin/sh
set -eu
set -a
[ -f /tmp/sync.env ] && . /tmp/sync.env
set +a

REPO_DIR="${DATA_DIR:-/data}/repo"
REPO_URL="${REPO_URL:-https://github.com/baobeiboboda/Rules.git}"
REPO_BRANCH="${REPO_BRANCH:-main}"

exec 9>/tmp/rule-sync.lock
if ! flock -n 9; then
    echo "[sync-now] Another sync is already running, skipping."
    exit 0
fi

if [ ! -d "$REPO_DIR/.git" ]; then
    echo "[sync-now] Cloning $REPO_URL ($REPO_BRANCH) into $REPO_DIR..."
    rm -rf "$REPO_DIR"
    git clone --depth 1 --branch "$REPO_BRANCH" "$REPO_URL" "$REPO_DIR"
else
    echo "[sync-now] Updating $REPO_DIR from $REPO_BRANCH..."
    git -C "$REPO_DIR" fetch --depth 1 origin "$REPO_BRANCH"
    git -C "$REPO_DIR" reset --hard "origin/$REPO_BRANCH"
fi

echo "[sync-now] Building Clash & Surge configs..."
python3 "$REPO_DIR/build.py"

SYNC_SCRIPT="/app/sync.py"
if [ -f "$REPO_DIR/rule-sync/sync.py" ]; then
    SYNC_SCRIPT="$REPO_DIR/rule-sync/sync.py"
fi

python3 "$SYNC_SCRIPT" --repo-root "$REPO_DIR" --data-dir "${DATA_DIR:-/data}" "$@"
EOF
chmod +x /usr/local/bin/sync-now

# Install /usr/local/bin/check-git (lightweight remote commit watcher)
cat <<'EOF' > /usr/local/bin/check-git
#!/bin/sh
set -eu
set -a
[ -f /tmp/sync.env ] && . /tmp/sync.env
set +a

REPO_DIR="${DATA_DIR:-/data}/repo"
REPO_URL="${REPO_URL:-https://github.com/baobeiboboda/Rules.git}"
REPO_BRANCH="${REPO_BRANCH:-main}"

if [ ! -d "$REPO_DIR/.git" ]; then
    exec /usr/local/bin/sync-now
fi

LOCAL_SHA="$(git -C "$REPO_DIR" rev-parse HEAD 2>/dev/null || true)"
REMOTE_SHA="$(git ls-remote "$REPO_URL" "refs/heads/$REPO_BRANCH" 2>/dev/null | awk '{print $1}')"

if [ -z "$REMOTE_SHA" ]; then
    echo "[check-git] Failed to query remote SHA, skipping this check."
    exit 0
fi

if [ "$LOCAL_SHA" != "$REMOTE_SHA" ]; then
    echo "[check-git] New commit detected ($LOCAL_SHA -> $REMOTE_SHA), triggering sync..."
    exec /usr/local/bin/sync-now
fi
EOF
chmod +x /usr/local/bin/check-git

echo "[entrypoint] Timezone: ${TZ:-Asia/Shanghai}"
echo "[entrypoint] Daily full sync cron: ${SYNC_CRON:-20 8 * * *}"
echo "[entrypoint] Git change poll cron: ${GIT_POLL_CRON:-*/5 * * * *}"

if [ "${RUN_ON_START:-true}" = "true" ]; then
    echo "[entrypoint] RUN_ON_START=true, running initial sync..."
    /usr/local/bin/sync-now || echo "[entrypoint] Initial sync failed, will retry on next schedule."
fi

cat <<EOF > /etc/crontabs/root
${SYNC_CRON:-20 8 * * *} /usr/local/bin/sync-now >> /proc/1/fd/1 2>&1
${GIT_POLL_CRON:-*/5 * * * *} /usr/local/bin/check-git >> /proc/1/fd/1 2>&1
EOF

echo "[entrypoint] Starting crond..."
exec crond -f -l 2
