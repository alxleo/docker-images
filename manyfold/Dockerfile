FROM ghcr.io/manyfold3d/manyfold-solo:0.155.0@sha256:5632a72ba7a65f9fb4ea33f040a32fbaaccf8ccf5e294d9088f084afc8a84139
LABEL org.opencontainers.image.source=https://github.com/alxleo/docker-images

USER 0:0
COPY apply_fixes.rb /tmp/apply_fixes.rb
RUN ruby /tmp/apply_fixes.rb && rm /tmp/apply_fixes.rb \
    && chown 1000:1000 /usr/src/app/tmp /usr/src/app/log
# user-has-group:exempt=1000 -- manyfold-solo ships its app user at uid 1000
# (the chown targets above are its runtime dirs); the root USER exists only to
# apply the fixups in apply_fixes.rb.
USER 1000:1000
HEALTHCHECK --interval=30s --timeout=10s --start-period=120s CMD ["ruby", "-rnet/http", "-e", "exit(Net::HTTP.get_response(URI(\"http://127.0.0.1:#{ENV.fetch(\"PORT\", \"3214\")}/health\")).code == \"200\" ? 0 : 1)"]
