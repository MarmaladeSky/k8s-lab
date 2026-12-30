FROM docker.io/library/nginx:1.29-alpine
ARG REVISION
LABEL org.opencontainers.image.source="https://git.lab.test/lab-admin/nginx-example" \
      org.opencontainers.image.revision="${REVISION}"
COPY index.html /usr/share/nginx/html/index.html
