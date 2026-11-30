# Production landing: static build served by nginx. One image serves every tenant:
# the company is resolved from the subdomain (bella.ayudio.cl) unless VITE_COMPANY_SLUG is set.
FROM node:20-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
ARG VITE_CORE_API_URL=https://api.ayudio.cl
ARG VITE_COMPANY_SLUG=
ENV VITE_CORE_API_URL=$VITE_CORE_API_URL VITE_COMPANY_SLUG=$VITE_COMPANY_SLUG
RUN npm run build

FROM nginx:1.27-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
