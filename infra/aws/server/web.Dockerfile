# The Next.js app as a container. Context is the repo root; scripts/deploy-api-aws.sh builds it:
#   docker build -f infra/aws/server/web.Dockerfile --build-arg NEXT_PUBLIC_API_URL=... --build-arg NEXT_PUBLIC_SITE_URL=... .
# NEXT_PUBLIC_API_URL and NEXT_PUBLIC_SITE_URL are baked into the browser bundle, so there is one image per environment.
# Everything else is read at run time from the container's environment. No secret is in the image.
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
ARG NEXT_PUBLIC_API_URL
ARG NEXT_PUBLIC_SITE_URL
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL NEXT_PUBLIC_SITE_URL=$NEXT_PUBLIC_SITE_URL NEXT_TELEMETRY_DISABLED=1
RUN cd apps/web && bun run build

FROM node:22-slim
ENV NODE_ENV=production HOSTNAME=0.0.0.0 PORT=3000 NEXT_TELEMETRY_DISABLED=1
WORKDIR /app
COPY --from=build /repo/apps/web/.next/standalone ./
COPY --from=build /repo/apps/web/.next/static apps/web/.next/static
COPY --from=build /repo/apps/web/public apps/web/public
USER node
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["node", "-e", "fetch('http://127.0.0.1:3000/login').then(r=>process.exit(r.ok?0:1),()=>process.exit(1))"]
CMD ["node", "apps/web/server.js"]
