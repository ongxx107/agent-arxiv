# syntax=docker/dockerfile:1.7

# ---- deps: dependencies only, so this layer survives source edits ----------
FROM node:24-slim AS deps
WORKDIR /app
RUN npm install -g pnpm@10.33.0
COPY package.json pnpm-lock.yaml ./
RUN --mount=type=cache,target=/root/.local/share/pnpm/store \
    pnpm install --frozen-lockfile

# ---- dev: Vite dev server, and where typecheck / lint / tests run ----------
FROM deps AS dev
COPY . .
EXPOSE 5173
CMD ["pnpm", "dev"]

# ---- build: type-check, then the production bundle -------------------------
FROM dev AS build
RUN pnpm build

# ---- runtime: static files behind nginx, which also proxies /api -----------
FROM nginx:1.30-alpine AS runtime
COPY nginx/security-headers.conf /etc/nginx/snippets/security-headers.conf
COPY nginx/default.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /app/dist /usr/share/nginx/html
# Where /api is proxied to. Substituted into the template when the container starts.
ENV API_UPSTREAM=api:8000
EXPOSE 80
