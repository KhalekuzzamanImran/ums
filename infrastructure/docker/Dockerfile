FROM python:3.13-slim AS builder
WORKDIR /build
COPY pyproject.toml ./
COPY backend ./backend
RUN pip install --no-cache-dir --prefix=/install .

FROM python:3.13-slim AS runtime
RUN useradd --create-home --uid 10001 debonair
WORKDIR /app
COPY --from=builder /install /usr/local
COPY . /app
RUN chown -R debonair:debonair /app
USER debonair
WORKDIR /app/backend
CMD ["gunicorn", "config.wsgi:application", "--config", "config/gunicorn.py"]
