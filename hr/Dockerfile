# HR frontend — production image.
#
#   docker build -f hr/Dockerfile -t uniops-hr-web:<tag> .   (context = repo root)

# ── Build stage ───────────────────────────────────────────────────────────────
FROM node:20-alpine AS build
WORKDIR /repo

# Every VITE_* must be declared as BOTH ARG and ENV — ARG alone is not visible
# to the `vite build` process below, and a missing pair silently falls back to
# the localhost default baked into src/lib/*.ts (pending requests forever in
# prod). This has bitten the project three times already — see other module
# Dockerfiles for the same pattern.
# VITE_API_URL is hr-api.
ARG VITE_API_URL
ARG VITE_PORTAL_URL
ARG VITE_EPMS_API_URL
ENV VITE_API_URL=$VITE_API_URL \
    VITE_PORTAL_URL=$VITE_PORTAL_URL \
    VITE_EPMS_API_URL=$VITE_EPMS_API_URL

COPY hr/package.json hr/package-lock.json ./hr/
COPY packages/shell ./packages/shell
RUN cd hr && npm install --install-links --no-audit --no-fund

COPY hr ./hr
RUN cd hr && npx vite build

# ── Serve stage ───────────────────────────────────────────────────────────────
FROM nginx:alpine AS serve
COPY hr/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /repo/hr/dist /usr/share/nginx/html
EXPOSE 80
