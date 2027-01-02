FROM ghcr.io/manyfold3d/manyfold-solo:0.157.0@sha256:a0782369e0d1d406d0be1709cff82e2df7e21ea1c6a02b84c4dd33a39b501440 AS upstream
COPY apply_fixes.rb /tmp/apply_fixes.rb
# glib: CVE-2026-58016. Drop it once the upstream image ships 2.88.4-r1 or later;
# this line keeps succeeding after that, so check on each base image update.
RUN apk add --no-cache 'glib>=2.88.4-r1' \
    && ruby /tmp/apply_fixes.rb && rm /tmp/apply_fixes.rb
WORKDIR /usr/src/app/vendor/bundle/ruby/3.4.0
# COPY merges directories, so the old gems must go or scanners still find them.
RUN rm -r cache/websocket-* gems/websocket-* specifications/websocket-* extensions/*/3.4.0/websocket-*
WORKDIR /usr/src/app

# The compiler stays out of the shipped image: upstream copied libraries into
# /usr/lib that apk does not own, so installing and removing it there could
# delete them. Bundler verifies the gems against the lockfile's checksums.
FROM upstream AS gems
RUN apk add --no-cache build-base && bundle install && mkdir /out
WORKDIR /usr/src/app/vendor/bundle/ruby/3.4.0
RUN cp -a --parents gems/websocket-* specifications/websocket-* extensions/*/3.4.0/websocket-* /out

FROM upstream
LABEL org.opencontainers.image.source=https://github.com/alxleo/docker-images

COPY --from=gems /out/ /usr/src/app/vendor/bundle/ruby/3.4.0/
RUN bundle check && chown 1000:1000 /usr/src/app/tmp /usr/src/app/log
# user-has-group:exempt=1000 -- manyfold-solo ships its app user at uid 1000
# (the chown targets above are its runtime dirs); upstream's root default stays
# only for the build steps above.
USER 1000:1000
HEALTHCHECK --interval=30s --timeout=10s --start-period=120s CMD ["ruby", "-rnet/http", "-e", "exit(Net::HTTP.get_response(URI(\"http://127.0.0.1:#{ENV.fetch(\"PORT\", \"3214\")}/health\")).code == \"200\" ? 0 : 1)"]
