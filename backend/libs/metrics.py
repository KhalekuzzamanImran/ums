from prometheus_client import Counter, Histogram

HTTP_REQUESTS = Counter("debonair_http_requests_total", "HTTP requests", ["method", "status"])
COLLECTOR_RUNS = Counter("debonair_collector_runs_total", "Collector runs", ["protocol", "status"])
COLLECTOR_DURATION = Histogram(
    "debonair_collector_duration_seconds", "Collector duration", ["protocol"]
)
COLLECTOR_POINTS = Counter(
    "debonair_collector_points_total", "Collector telemetry points", ["protocol", "status"]
)
COLLECTOR_ERRORS = Counter(
    "debonair_collector_errors_total", "Collector errors", ["protocol", "error_code"]
)
TELEMETRY_POINTS = Counter(
    "debonair_telemetry_points_total", "Telemetry ingestion points", ["status"]
)
TELEMETRY_DURATION = Histogram(
    "debonair_telemetry_ingestion_duration_seconds", "Telemetry ingestion duration"
)
SCHEDULER_RUNS = Counter("debonair_poll_runs_created_total", "Poll runs created")
