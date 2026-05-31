FROM node:20-bookworm-slim AS build
WORKDIR /app/ui
COPY ui/package.json ui/package-lock.json* ./
RUN npm install
COPY ui ./
RUN npm run build

FROM nginx:1.27-alpine
COPY --from=build /app/ui/dist /usr/share/nginx/html/bms-stats-toolkit
EXPOSE 18180
CMD ["nginx", "-g", "daemon off;"]
