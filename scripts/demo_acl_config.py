
import os

# Configuration du broker MQTT
MQTT_BROKER = "127.0.0.1"
MQTT_PORT = 1883
MQTT_KEEPALIVE = 60

# Comptes MQTT
USERS = {
    "sensor": {
        "username": "sensor-101-t",
        "password": os.getenv("MQTT_SENSOR_PASSWORD", "")
    },
    "hvac": {
        "username": "hvac-101",
        "password": os.getenv("MQTT_HVAC_PASSWORD", "")
    },
    "actuator": {
        "username": "act-101-chauffage",
        "password": os.getenv("MQTT_ACTUATOR_PASSWORD", "")
    }
}

# Topics MQTT
TOPICS = {
    "temperature": "campus/blocA/salle101/capteur/temperature",

    "heating_command":
        "campus/blocA/salle101/actionneur/chauffage/cmd",

    "heating_state":
        "campus/blocA/salle101/actionneur/chauffage/etat"
}

# Vérification des identifiants
def get_credentials(agent):
    credentials = USERS[agent]

    if not credentials["password"]:
        raise ValueError(
            f"Mot de passe MQTT manquant pour {agent}"
        )

    return credentials
