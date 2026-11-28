# syntax=docker/dockerfile:1
# ClipForge AI web app (Next.js standalone server). Build context: the repository root.
#   docker build -f infra/docker/web.Dockerfile --build-arg S3_PUBLIC_ORIGIN=https://storage.example.com -t clipforge-web:<ver> .
# S3_PUBLIC_ORIGIN goes into the Content-Security-Policy at build time (the browser uploads to / plays from it).

FROM node:22-slim AS build
WORKDIR /web
ENV NEXT_TELEMETRY_DISABLED=1
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
ARG API_URL=http://api:8000
ARG S3_PUBLIC_ORIGIN=http://127.0.0.1:58333
ENV API_URL=${API_URL} S3_PUBLIC_ORIGIN=${S3_PUBLIC_ORIGIN} NEXT_OUTPUT=standalone
RUN npm run build

FROM node:22-slim
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000 HOSTNAME=0.0.0.0
COPY --from=build --chown=node:node /web/.next/standalone ./
COPY --from=build --chown=node:node /web/.next/static ./.next/static
COPY --from=build --chown=node:node /web/public ./public
USER node
EXPOSE 3000
CMD ["node", "server.js"]
