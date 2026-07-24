ARG SOURCE_DATE_EPOCH=0
FROM mirror.gcr.io/library/node:24-bookworm-slim@sha256:6f7b03f7c2c8e2e784dcf9295400527b9b1270fd37b7e9a7285cf83b6951452d AS build
ARG SOURCE_DATE_EPOCH
ENV SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH}
WORKDIR /app/ui
COPY ui/package.json ui/package-lock.json ./
RUN npm ci
COPY ui ./
RUN npm test
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.30.4-alpine3.24@sha256:dcea25a6593307a74b09e59a47f8695c4d56943750e45add532ae0bf8b24bfd6 AS prepared
ARG SOURCE_DATE_EPOCH
USER root
COPY --chown=101:101 --chmod=0444 docker/stats-toolkit-web.nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build --chown=101:101 /app/ui/dist /usr/share/nginx/html/stats
RUN mkdir -p /normalized/rootfs/etc/nginx /normalized/rootfs/usr/share/nginx \
    && cp -a /etc/nginx/conf.d /normalized/rootfs/etc/nginx/conf.d \
    && cp -a /usr/share/nginx/html /normalized/rootfs/usr/share/nginx/html \
    && find /normalized/rootfs -exec touch -h -d "@${SOURCE_DATE_EPOCH}" {} +

FROM nginxinc/nginx-unprivileged:1.30.4-alpine3.24@sha256:dcea25a6593307a74b09e59a47f8695c4d56943750e45add532ae0bf8b24bfd6
ARG SOURCE_DATE_EPOCH
COPY --from=prepared /normalized/rootfs/ /
USER 101:101
EXPOSE 18180
CMD ["nginx", "-g", "daemon off;"]
