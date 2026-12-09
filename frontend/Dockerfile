FROM public.ecr.aws/docker/library/node:26.14.0-bookworm-slim@sha256:c54438ba7af5c051f986abcbd084d07111a0c442343f3c27941806a4dddcb57c AS web
WORKDIR /app
COPY package.json package-lock.json ./
COPY provider/package.json provider/package.json
COPY triage/package.json triage/package.json
COPY shared/package.json shared/package.json
RUN npm ci
COPY . .
EXPOSE 5173 5174

FROM web AS compiled
RUN npm run build

FROM public.ecr.aws/docker/library/caddy:2-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0 AS staging
COPY --from=compiled /app/provider/dist /srv/provider
COPY --from=compiled /app/triage/dist /srv/triage

FROM web AS development
