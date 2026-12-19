FROM node:24-alpine@sha256:deb5d6677935319519001805859a80efb24b45a7e9e291f574809f3b938eba6f AS build
WORKDIR /app

ARG CONTACT_EMAIL=contact@safecite.example
ENV CONTACT_EMAIL=${CONTACT_EMAIL}
COPY frontend/package.json frontend/package-lock.json ./

RUN npm ci
COPY frontend/ ./
RUN npm run build


FROM nginxinc/nginx-unprivileged:1.29-alpine@sha256:0c79d56aee561a1d81c63f00eee5fb5fe29279560cdc55e91425133104c7fbe6 AS runtime
USER root
RUN apk update \
    && apk upgrade --no-cache \
    && apk add --no-cache --upgrade \
       --repository=https://dl-cdn.alpinelinux.org/alpine/edge/main \
       busybox busybox-binsh ssl_client musl musl-utils
USER nginx
ENV SERVER_NAME=_
COPY frontend/nginx.conf.template /etc/nginx/templates/default.conf.template
COPY frontend/safecite-security-headers.conf /etc/nginx/snippets/safecite-security-headers.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080
