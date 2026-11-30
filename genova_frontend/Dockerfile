FROM node:22-bookworm-slim AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --legacy-peer-deps --ignore-scripts
COPY . .
ENV VITE_APP_BASE_PATH=/genova/
RUN npm run build && npm run build:monitor

FROM nginx:1.28-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html/genova
COPY --from=build /app/dist-monitor /opt/genova-monitor-web
EXPOSE 80
