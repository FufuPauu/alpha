FROM python:3.10-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements-valuation.txt /app/
RUN pip install --no-cache-dir -r requirements-valuation.txt
COPY . /app
RUN useradd --create-home --uid 10001 alphas && mkdir -p /app/.cache && chown -R alphas:alphas /app
USER alphas
EXPOSE 8517
CMD ["python", "-m", "uvicorn", "api.app:app", "--host", "0.0.0.0", "--port", "8517"]
