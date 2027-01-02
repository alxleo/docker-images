# Local Deep Research with accounts from the reverse proxy's sign-in. See README.md.
FROM docker.io/localdeepresearch/local-deep-research:2.2.0@sha256:e8da7250794ff8b7a7fb15ebf2da669bd083abccc550a50d89e23256d7e6b638
LABEL org.opencontainers.image.source=https://github.com/alxleo/docker-images

COPY sign_in.py /opt/sign-in/sign_in.py
COPY research_tools.py research_usage.py requirements.txt /opt/research-tools/
RUN --mount=type=bind,from=ghcr.io/astral-sh/uv:0.14.0,source=/uv,target=/usr/local/bin/uv \
    uv pip install --python /install/.venv/bin/python --no-cache --no-deps -r /opt/research-tools/requirements.txt \
    && python -c "import mcp.server.fastmcp, mcp.client.streamable_http"
RUN install -d -o 1000 -g 1000 /data
# Upstream allows five sign-ins in 15 minutes to slow password guessing. No password can be sent here.
ENV HOME=/home/ldruser \
    LDR_SECURITY_RATE_LIMIT_LOGIN="60 per minute"
# user-has-group:exempt=1000 -- upstream ships ldruser at uid 1000, and its entrypoint drops to it.
USER 1000:1000
ENTRYPOINT ["python", "/opt/sign-in/sign_in.py"]
CMD []
