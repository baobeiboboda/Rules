FROM node:22-alpine

RUN apk add --no-cache python3 git tzdata ca-certificates \
    && npm install -g wrangler \
    && npm cache clean --force

ENV TZ=Asia/Shanghai \
    DATA_DIR=/data \
    REPO_URL="https://github.com/baobeiboboda/Rules.git" \
    REPO_BRANCH="main" \
    SYNC_CRON="20 8 * * *" \
    GIT_POLL_CRON="*/5 * * * *" \
    RUN_ON_START=true

WORKDIR /app

COPY sync.py /app/sync.py
COPY entrypoint.sh /app/entrypoint.sh

RUN chmod +x /app/sync.py /app/entrypoint.sh

ENTRYPOINT ["/app/entrypoint.sh"]
