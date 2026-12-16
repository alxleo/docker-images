FROM ghcr.io/alxleo/base-images/node:26-alpine@sha256:86e5f875d14818ce8131f24a3e8936c20694140045b8f03b645e60534852424e AS base

FROM base AS build
WORKDIR /app
# joshstrange/bookorbit-mcp v0.6.2
ADD https://github.com/joshstrange/bookorbit-mcp.git#bee93ecda5d25a8c6d5f0fb9a1891b67cfafcd50 ./
RUN npm ci --ignore-scripts \
    && npm run build \
    && npm prune --omit=dev --ignore-scripts

FROM base
LABEL org.opencontainers.image.source=https://github.com/alxleo/docker-images
WORKDIR /app
ENV NODE_ENV=production MCP_HTTP_HOST=0.0.0.0 MCP_HTTP_PORT=8000 CACHE_DIR=/cache BOOKORBIT_READ_ONLY=true
COPY --from=build /app/package.json /app/LICENSE ./
COPY --from=build /app/dist ./dist
COPY --from=build /app/node_modules ./node_modules
RUN mkdir /cache && chown node:node /cache
# user-has-group:exempt=1000 -- the Node base provides node at uid and gid 1000
USER 1000:1000
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD ["sh", "-c", "exec wget -qO- http://127.0.0.1:${MCP_HTTP_PORT}/health"]
CMD ["node", "dist/http.js"]
