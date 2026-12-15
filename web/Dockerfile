FROM node:26-alpine@sha256:86e5f875d14818ce8131f24a3e8936c20694140045b8f03b645e60534852424e AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginx:1.27-alpine@sha256:65645c7bb6a0661892a8b03b89d0743208a18dd2f3f17a54ef4b76fb8e2f2a10
# Pull in the base image's security fixes that were released after it was built (the CI scan fails on fixable criticals).
RUN apk upgrade --no-cache
# nginx fills in ${API_UPSTREAM}, ${NGINX_LOCAL_RESOLVERS}, ${POSTHOG_ORIGINS} and ${TRUSTED_PROXY} (the proxy in front
# of nginx whose X-Forwarded-* headers are believed; 127.0.0.1 means none) when the container starts.
ENV API_UPSTREAM=http://api:8000 NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1 POSTHOG_ORIGINS="" TRUSTED_PROXY=127.0.0.1
COPY nginx.conf /etc/nginx/templates/default.conf.template
COPY --from=build /web/dist /usr/share/nginx/html
