"""Demo manuelle : un capteur publie une temperature, l'agent hvac-101 la recoit (comptes et ACL reels).

Usage : MQTT_SENSOR_PASSWORD=... MQTT_HVAC_PASSWORD=... python scripts/demo_connexion_acl.py
Ce n'est pas un test pytest : la verification automatique equivalente est le test T3 de
la validation de conception (test T3 du dossier de conception, remis séparément).
"""
import time

from demo_acl_config import TOPICS, get_credentials
from demo_mqtt_client import MQTTClient

TOPIC = TOPICS["temperature"]

sensor_cred = get_credentials("sensor")
hvac_cred = get_credentials("hvac")
sensor = MQTTClient("demo-sensor", sensor_cred["username"], sensor_cred["password"])
hvac = MQTTClient("demo-hvac", hvac_cred["username"], hvac_cred["password"])

try:
    sensor.connect()
    hvac.connect()
    time.sleep(1)
    hvac.subscribe(TOPIC)
    time.sleep(1)
    sensor.publish(TOPIC, "22.5").wait_for_publish()
    print("Publication terminee")
    time.sleep(1)
finally:
    sensor.disconnect()
    hvac.disconnect()
print("DEMO TERMINEE")
