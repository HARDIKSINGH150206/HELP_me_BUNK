# Nginx + the built web app (P8-01; ARCHITECTURE §14; A-80). Build from the repo root:
#   docker build -f infra/nginx/Dockerfile -t helpmebunk-nginx .
# SEC-06: the unprivileged official Nginx image (runs as the nginx user, listens on
# 8080/8443); the web build uses the lockfile only. VITE_SENTRY_DSN is public (a DSN
# only allows sending events) and is the only build argument.

FROM node:22-alpine AS web
ENV COREPACK_ENABLE_DOWNLOAD_PROMPT=0
WORKDIR /web
RUN corepack enable
COPY apps/web/package.json apps/web/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY apps/web/ ./
ARG VITE_SENTRY_DSN=""
ENV VITE_SENTRY_DSN=${VITE_SENTRY_DSN}
RUN pnpm build

FROM nginxinc/nginx-unprivileged:stable-alpine AS runtime
# Empty unless the web Sentry ingest host is set (a CSP connect-src entry).
ENV SENTRY_CONNECT_SRC=""
COPY infra/nginx/nginx.conf /etc/nginx/nginx.conf
COPY infra/nginx/templates/ /etc/nginx/templates/
COPY --from=web /web/dist /usr/share/nginx/html
EXPOSE 8080 8443
