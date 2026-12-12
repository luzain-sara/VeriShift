# VeriShift COBOL sandbox: GnuCOBOL compiler + runtime only. No network, no secrets.
FROM debian:bookworm-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends gnucobol \
 && rm -rf /var/lib/apt/lists/*
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin runner
USER runner
WORKDIR /work
