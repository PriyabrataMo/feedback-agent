# Caddy with the rate-limit module: the one proxy in front of every environment. Stock Caddy cannot limit requests
# per client address. deploy.sh builds this once per version of this file (the image tag is the file's hash).
#
# Everything is pinned, because this proxy terminates TLS for every host and what is compiled into it must not drift:
# the Caddy version (the same for the builder and the runtime image) and the module. Go checks each module against
# its checksum database. To update, change a version here and nothing else.
ARG CADDY_VERSION=2.11.9

FROM caddy:${CADDY_VERSION}-builder AS builder
ARG CADDY_VERSION
# The machine that builds this has 1 GB: one compile job, one thread, and a soft memory ceiling for the Go toolchain.
ENV GOFLAGS=-p=1 GOMAXPROCS=1 GOMEMLIMIT=450MiB GOGC=50
RUN xcaddy build "v${CADDY_VERSION}" --with github.com/mholt/caddy-ratelimit@v0.1.0 --output /usr/bin/caddy

FROM caddy:${CADDY_VERSION}-alpine
COPY --from=builder /usr/bin/caddy /usr/bin/caddy
