# The Next.js app as a container. Context is the repo root; scripts/deploy-api-aws.sh builds it:
#   docker build -f infra/aws/server/web.Dockerfile .
# Nothing per environment is baked in: the public URLs (SITE_URL, PUBLIC_API_URL) and everything else are read at run
# time from the container's environment (web.env, written by deploy.sh), so one image serves every environment.
# No secret is in the image.
FROM oven/bun:1.3.10 AS bun

FROM node:22-slim AS build
COPY --from=bun /usr/local/bin/bun /usr/local/bin/bun
WORKDIR /repo
# Every workspace's package.json must be here, or `bun install --frozen-lockfile` refuses the lockfile.
COPY package.json bun.lock ./
COPY apps/web/package.json apps/web/
COPY e2e/package.json e2e/
COPY packages/sdk/package.json packages/sdk/
COPY packages/react/package.json packages/react/
COPY packages/cli/package.json packages/cli/
COPY packages/mcp/package.json packages/mcp/
RUN bun install --frozen-lockfile --ignore-scripts
COPY apps/web apps/web
COPY packages packages
ENV NEXT_TELEMETRY_DISABLED=1
RUN cd apps/web && bun run build

FROM node:22-slim
ENV NODE_ENV=production HOSTNAME=0.0.0.0 PORT=3000 NEXT_TELEMETRY_DISABLED=1
WORKDIR /app
COPY --from=build /repo/apps/web/.next/standalone ./
COPY --from=build /repo/apps/web/.next/static apps/web/.next/static
COPY --from=build /repo/apps/web/public apps/web/public
# The build this image belongs to (docs/releasing.md), read per request by GET /api/version. Runtime stage only, so the
# Next.js build above stays cacheable across builds. scripts/build-images.sh passes both.
ARG BUILD_NUMBER=""
ARG BUILD_COMMIT=""
ENV BUILD_NUMBER=$BUILD_NUMBER BUILD_COMMIT=$BUILD_COMMIT
USER node
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["node", "-e", "fetch('http://127.0.0.1:3000/login').then(r=>process.exit(r.ok?0:1),()=>process.exit(1))"]
CMD ["node", "apps/web/server.js"]
