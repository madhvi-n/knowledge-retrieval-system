FROM node:22-alpine AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginx:1.27-alpine
# Pull in the base image's security fixes that were released after it was built (the CI scan fails on fixable criticals).
RUN apk upgrade --no-cache
# nginx fills in ${API_UPSTREAM}, ${NGINX_LOCAL_RESOLVERS} and ${POSTHOG_ORIGINS} when the container starts.
ENV API_UPSTREAM=http://api:8000 NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1 POSTHOG_ORIGINS=""
COPY nginx.conf /etc/nginx/templates/default.conf.template
COPY --from=build /web/dist /usr/share/nginx/html
