# VeriShift Python sandbox for UNTRUSTED generated code. Standard library only.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin runner
USER runner
WORKDIR /work
