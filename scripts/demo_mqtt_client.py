
import paho.mqtt.client as mqtt


class MQTTClient:

    def __init__(self, client_id, username, password,
                 host="localhost", port=1883):

        self.client = mqtt.Client(
            callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
            client_id=client_id,
            protocol=mqtt.MQTTv311
        )

        self.client.username_pw_set(username, password)

        self.host = host
        self.port = port

        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message

    def on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            print(f"{client._client_id.decode()} : Connexion réussie")
        else:
            print(f"Échec de connexion : {reason_code}")

    def on_message(self, client, userdata, msg):
        print(
            f"Message reçu sur {msg.topic} : "
            f"{msg.payload.decode()}"
        )

    def connect(self):
        self.client.connect(self.host, self.port, 60)
        self.client.loop_start()

    def publish(self, topic, message):
        return self.client.publish(topic, message)

    def subscribe(self, topic):
        return self.client.subscribe(topic)

    def disconnect(self):
        self.client.loop_stop()
        self.client.disconnect()

