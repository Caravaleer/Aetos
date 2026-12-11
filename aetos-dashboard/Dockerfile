# Stage 1: build the static bundle
FROM node:20-alpine AS build

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY public ./public
COPY src ./src

# CRA inlines REACT_APP_* at build time. Only pass a read-only demo token here.
ARG REACT_APP_API_BASE_URL=http://localhost:5000
ARG REACT_APP_DEMO_TOKEN=
ENV REACT_APP_API_BASE_URL=${REACT_APP_API_BASE_URL} \
    REACT_APP_DEMO_TOKEN=${REACT_APP_DEMO_TOKEN}

RUN npm run build

# Stage 2: serve with nginx
FROM nginx:1.27-alpine

COPY --from=build /app/build /usr/share/nginx/html
EXPOSE 80

CMD ["nginx", "-g", "daemon off;"]
