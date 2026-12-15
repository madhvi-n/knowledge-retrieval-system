FROM node:22-alpine@sha256:2dcba0c1231f6aeb65339ab6c76a46f4c1e5f697de5a48243abdcbf50edbc498 AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginx:1.29-alpine@sha256:5616878291a2eed594aee8db4dade5878cf7edcb475e59193904b198d9b830de
# Pull in the base image's security fixes that were released after it was built (the CI scan fails on fixable criticals).
RUN apk upgrade --no-cache
# nginx fills in ${API_UPSTREAM}, ${NGINX_LOCAL_RESOLVERS}, ${POSTHOG_ORIGINS} and ${TRUSTED_PROXY} (the proxy in front
# of nginx whose X-Forwarded-* headers are believed; 127.0.0.1 means none) when the container starts.
ENV API_UPSTREAM=http://api:8000 NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1 POSTHOG_ORIGINS="" TRUSTED_PROXY=127.0.0.1
COPY nginx.conf /etc/nginx/templates/default.conf.template
COPY --from=build /web/dist /usr/share/nginx/html
