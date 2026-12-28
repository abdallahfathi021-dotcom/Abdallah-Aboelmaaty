# The built web app, served by nginx, which also forwards /api to the backend.
FROM node:22-alpine AS build
WORKDIR /src
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
# Vite writes the port's time zone into the build, so changing it needs a rebuild.
ARG VITE_PORT_TIMEZONE=Africa/Cairo
ENV VITE_PORT_TIMEZONE=$VITE_PORT_TIMEZONE
RUN npm run build

FROM nginx:1.30-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /src/dist /usr/share/nginx/html
