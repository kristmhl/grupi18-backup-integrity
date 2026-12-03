# MinIO nuk publikon me imazhe Docker dhe dl.min.io i ka hequr arkivat (410).
# E ndertojme nga kodi burimor te pinuar me tag.
FROM golang:1.24-bookworm AS build
ARG MINIO_RELEASE=RELEASE.2025-10-15T17-29-55Z
ARG MC_RELEASE=RELEASE.2025-08-13T08-35-41Z
ENV GOTOOLCHAIN=auto CGO_ENABLED=0
RUN go install -trimpath github.com/minio/minio@${MINIO_RELEASE}
RUN go install -trimpath github.com/minio/mc@${MC_RELEASE}

FROM debian:bookworm-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl ca-certificates \
 && rm -rf /var/lib/apt/lists/*
COPY --from=build /go/bin/minio /usr/local/bin/minio
COPY --from=build /go/bin/mc /usr/local/bin/mc
EXPOSE 9000 9001
ENTRYPOINT ["/usr/local/bin/minio"]
