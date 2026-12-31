# OpenTofu with its providers inside, so that a run needs no internet. Only this build does.
ARG BASE_IMAGE=python:3.12-slim
ARG TOFU_IMAGE=ghcr.io/opentofu/opentofu:1.13.14-minimal
FROM ${TOFU_IMAGE} AS tofu

# After a change to versions.tf, write a new lock file with this stage:
#   docker build --target tools -t tofu-tools infra
#   docker run --rm -v "$PWD/infra/gitlab:/infra" tofu-tools \
#     providers lock -platform=linux_amd64 -platform=linux_arm64
FROM ${BASE_IMAGE} AS tools
COPY --from=tofu /usr/local/bin/tofu /usr/local/bin/tofu
WORKDIR /infra
ENTRYPOINT ["tofu"]

FROM tools
COPY gitlab ./
RUN tofu init -input=false -lockfile=readonly && chmod -R a+rX /infra
USER 10001:10001
