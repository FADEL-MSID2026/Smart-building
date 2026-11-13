#!/usr/bin/env bash
# Start a local Mosquitto with the PRODUCTION configuration (auth + ACL) for the demo.
# Usage: scripts/broker_dev.sh <password> [port]   -> prints the PID; stop with: kill <PID>
set -euo pipefail
PW="${1:?password}"; PORT="${2:-1883}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
D="$(mktemp -d)"; chmod 755 "$D"
touch "$D/passwd"; chmod 600 "$D/passwd"
USERS=$(python3 -c "
import sys; sys.path.insert(0, '$ROOT')
from kb.knowledge_base import KnowledgeBase
from smas.agents import build_agents
c, e = build_agents(KnowledgeBase(), 0.25)
print(' '.join([a.agent_id for a in c] + [e.agent_id, 'simulator', 'kb-service', 'coordinator']))")
for u in $USERS; do mosquitto_passwd -b "$D/passwd" "$u" "$PW" >/dev/null 2>&1; done
cp "$ROOT/design/mqtt/acl" "$D/acl"; chmod 600 "$D/acl"
if id mosquitto >/dev/null 2>&1; then chown mosquitto "$D/passwd" "$D/acl" 2>/dev/null || true; fi
sed -e "s#listener 1883 127.0.0.1#listener $PORT 127.0.0.1#" -e "s#/mosquitto/config/#$D/#g" \
    "$ROOT/design/mqtt/mosquitto.conf" > "$D/mosquitto.conf"
mosquitto -c "$D/mosquitto.conf" -d
sleep 0.5; pgrep -n mosquitto
