#!/usr/bin/env bash
# Stop anything listening on the local FastAPI ports (Windows/Git Bash and Linux).
for port in 8000 8001; do
  if command -v taskkill >/dev/null 2>&1; then
    pid=$(netstat -ano | grep "127.0.0.1:${port} " | grep LISTENING | awk '{print $5}' | head -1)
    [ -n "$pid" ] && taskkill //F //PID "$pid" >/dev/null 2>&1
  else
    fuser -k "${port}/tcp" >/dev/null 2>&1
  fi
done
exit 0
