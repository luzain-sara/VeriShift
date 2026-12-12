#!/usr/bin/env sh
# Build both sandbox images. Run from repo root: sh sandbox/build.sh
set -e
docker build -t verishift-cobol:latest sandbox/cobol
docker build -t verishift-python:latest sandbox/python
