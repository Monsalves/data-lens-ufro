# Imagen Nginx de Data Lens: sirve el frontend React compilado y reenvía /api/*
# al backend. Se construye desde la raíz del repositorio porque frontend-v4
# importa ../../backend/recommendations/artifacts/autonomous_defaults.json:
#   docker build -f deploy/frontend.Dockerfile --target web \
#     --build-arg VITE_DATA_LENS_COGNITO_DOMAIN=https://tenant.auth.region.amazoncognito.com \
#     --build-arg VITE_DATA_LENS_COGNITO_CLIENT_ID=... \
#     --build-arg VITE_DATA_LENS_COGNITO_USER_POOL_ID=... .
# Las variables VITE_* son públicas y quedan incrustadas en el JavaScript.
FROM node:22-slim AS build

WORKDIR /workspace
COPY frontend-v4/package.json frontend-v4/package-lock.json ./frontend-v4/
RUN npm ci --prefix frontend-v4

COPY frontend-v4/ ./frontend-v4/
COPY backend/recommendations/artifacts/ ./backend/recommendations/artifacts/

ARG VITE_DATA_LENS_MODE=production
ARG VITE_DATA_LENS_COGNITO_DOMAIN
ARG VITE_DATA_LENS_COGNITO_CLIENT_ID
ARG VITE_DATA_LENS_COGNITO_USER_POOL_ID
ARG VITE_DATA_LENS_COGNITO_REGION
ARG VITE_DATA_LENS_COGNITO_SCOPE="openid profile email"
ENV VITE_DATA_LENS_MODE=$VITE_DATA_LENS_MODE \
    VITE_DATA_LENS_COGNITO_DOMAIN=$VITE_DATA_LENS_COGNITO_DOMAIN \
    VITE_DATA_LENS_COGNITO_CLIENT_ID=$VITE_DATA_LENS_COGNITO_CLIENT_ID \
    VITE_DATA_LENS_COGNITO_USER_POOL_ID=$VITE_DATA_LENS_COGNITO_USER_POOL_ID \
    VITE_DATA_LENS_COGNITO_REGION=$VITE_DATA_LENS_COGNITO_REGION \
    VITE_DATA_LENS_COGNITO_SCOPE=$VITE_DATA_LENS_COGNITO_SCOPE

RUN npm run build --prefix frontend-v4

FROM nginx:1.30.9-alpine AS web

COPY --from=build /workspace/frontend-v4/dist/ /usr/share/nginx/html/
# La imagen oficial procesa /etc/nginx/templates/*.template con envsubst al
# arrancar y escribe el resultado en /etc/nginx/conf.d/ (ver NGINX_ENVSUBST_FILTER
# en docker-compose.yml). El script .envsh valida las variables antes del render.
COPY deploy/nginx/default.conf.template deploy/nginx/security-headers.inc.template /etc/nginx/templates/
COPY deploy/nginx/15-validate-config.envsh /docker-entrypoint.d/15-validate-config.envsh
