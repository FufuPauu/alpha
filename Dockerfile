FROM node:22-bookworm-slim AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ .
RUN npm run build

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 ALPHAS_STORAGE=/var/lib/alphas
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends fonts-wqy-zenhei fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml ./
COPY src ./src
COPY migrations ./migrations
COPY integrations/mcmcneuro ./integrations/mcmcneuro
COPY integrations/financial_models ./integrations/financial_models
COPY --from=frontend /build/dist ./frontend/dist
ARG ALPHAS_WITH_NEURAL=0
RUN pip install --no-cache-dir -e . && useradd --uid 10001 --create-home alphas \
    && mkdir -p /var/lib/alphas && chown alphas:alphas /var/lib/alphas
RUN if [ "$ALPHAS_WITH_NEURAL" = "1" ]; then \
        pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu 'torch>=2.2,<3' \
        && pip install --no-cache-dir -e '.[quant-neural]'; \
    fi
USER alphas
EXPOSE 8517
CMD ["finding-alphas","serve","--host","0.0.0.0"]
