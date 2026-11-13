#!/bin/sh
# Generate /mosquitto/data/passwd for every agent of the building (run inside the container).
set -e
PW="$1"
F=/mosquitto/data/passwd
: > "$F"; chmod 600 "$F"
for u in hvac-a101 hvac-a102 hvac-a103 hvac-a104 hvac-b201 hvac-b202 hvac-b203 hvac-b204 \
         light-a101 light-a102 light-a103 light-a104 light-b201 light-b202 light-b203 light-b204 \
         ev-1 energy-agent simulator kb-service coordinator; do
  mosquitto_passwd -b "$F" "$u" "$PW"
done
chown mosquitto:mosquitto "$F" 2>/dev/null || true
echo "passwd written for $(wc -l < "$F") users"
