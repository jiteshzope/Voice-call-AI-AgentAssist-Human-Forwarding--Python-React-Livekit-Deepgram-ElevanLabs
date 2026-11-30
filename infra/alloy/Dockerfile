# Grafana Alloy as the private OpenTelemetry collector on Railway (service name `alloy`, volume at /var/lib/alloy).
# Railway: Root Directory /infra/alloy; no public domain; the other services reach it at
# http://alloy.railway.internal:4318 (OTLP/HTTP) or :4317 (gRPC). See docs/deployment.md §1.5.
FROM grafana/alloy:v1.22.0

COPY config.alloy /etc/alloy/config.alloy

# The volume is mounted at /var/lib/alloy; the queue lives below it. Alloy's own state goes to the same volume.
# --stability.level=public-preview enables otelcol.storage.file (the persistent sending queue).
# The HTTP UI/health listens on all interfaces so Railway's private network can reach /-/ready if wanted.
ENTRYPOINT ["/bin/alloy", "run", \
    "--server.http.listen-addr=[::]:12345", \
    "--storage.path=/var/lib/alloy/data", \
    "--stability.level=public-preview", \
    "/etc/alloy/config.alloy"]
