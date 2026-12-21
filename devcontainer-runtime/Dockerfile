# syntax=docker/dockerfile:1
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
ARG SOURCE_REVISION
ARG BASE_IMAGE
LABEL org.opencontainers.image.source="https://github.com/SemperSupra/cedar" \
      org.opencontainers.image.revision="${SOURCE_REVISION}" \
      org.opencontainers.image.base.name="${BASE_IMAGE}" \
      org.opencontainers.image.description="Generic prebuilt Python development environment"
USER vscode
WORKDIR /workspaces
