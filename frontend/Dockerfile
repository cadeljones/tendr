FROM public.ecr.aws/docker/library/node:26.14.0-bookworm-slim@sha256:c54438ba7af5c051f986abcbd084d07111a0c442343f3c27941806a4dddcb57c
WORKDIR /app
COPY package.json package-lock.json ./
COPY provider/package.json provider/package.json
COPY triage/package.json triage/package.json
COPY shared/package.json shared/package.json
RUN npm ci
COPY . .
EXPOSE 5173 5174
