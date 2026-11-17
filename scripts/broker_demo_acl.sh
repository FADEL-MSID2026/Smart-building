#!/usr/bin/env bash
# Broker Mosquitto de demonstration avec les comptes de la conception (sensor-101-t, hvac-101,
# act-101-chauffage), l'ACL de design/mqtt/acl et la configuration de design/mqtt/mosquitto.conf.
# Les mots de passe sont lus dans MQTT_SENSOR_PASSWORD, MQTT_HVAC_PASSWORD, MQTT_ACTUATOR_PASSWORD.
# Usage : scripts/broker_demo_acl.sh [port]   -> affiche le PID ; arret : kill <PID>
set -euo pipefail
PORT="${1:-1883}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
: "${MQTT_SENSOR_PASSWORD:?definir MQTT_SENSOR_PASSWORD}"
: "${MQTT_HVAC_PASSWORD:?definir MQTT_HVAC_PASSWORD}"
: "${MQTT_ACTUATOR_PASSWORD:?definir MQTT_ACTUATOR_PASSWORD}"
if ss -ltn 2>/dev/null | grep -q ":$PORT "; then
  echo "Le port $PORT est deja pris par un autre broker. Arretez-le (pkill mosquitto ou sudo systemctl stop mosquitto)." >&2
  exit 1
fi
D="$(mktemp -d)"; chmod 755 "$D"
touch "$D/passwd"; chmod 600 "$D/passwd"
mosquitto_passwd -b "$D/passwd" sensor-101-t      "$MQTT_SENSOR_PASSWORD"
mosquitto_passwd -b "$D/passwd" hvac-101          "$MQTT_HVAC_PASSWORD"
mosquitto_passwd -b "$D/passwd" act-101-chauffage "$MQTT_ACTUATOR_PASSWORD"
cp "$ROOT/design/mqtt/acl" "$D/acl"; chmod 600 "$D/acl"
if id mosquitto >/dev/null 2>&1; then chown mosquitto "$D/passwd" "$D/acl" 2>/dev/null || true; fi
sed -e "s#listener 1883 127.0.0.1#listener $PORT 127.0.0.1#" -e "s#/mosquitto/config/#$D/#g" \
    "$ROOT/design/mqtt/mosquitto.conf" > "$D/mosquitto.conf"
mosquitto -c "$D/mosquitto.conf" -d
sleep 0.5; pgrep -n mosquitto
