# Reconstructed from the project setup guides and thesis sections 5.2.6 / 5.2.11 /
# 5.3.2 for repository publication. Verify against the live
# /opt/tapo-bridge/bridge.py before relying on it. No secrets are embedded here;
# all credentials are supplied at runtime via the environment file (.env for
# plug-A, .env-serverb for plug-B).
"""Shared TP-Link Tapo P115 -> MQTT bridge for both physical hosts.

A single copy of this file runs as two systemd services on the monitoring
container mon01:

  * tapo-bridge.service          (plug-A, HOST_TAG=pve01)
  * tapo-bridge-serverb.service  (plug-B, HOST_TAG=serverb)

The two instances are differentiated only by their EnvironmentFile
(/opt/tapo-bridge/.env vs /opt/tapo-bridge/.env-serverb). The HOST_TAG variable
(default "pve01") selects the host label published on MQTT, so the same code
serves any number of hosts without modification. The loop re-acquires the plug
handle when the underlying library silently invalidates it, and divides nothing
on current_power (the Tapo library already returns watts).
"""
import asyncio, json, logging, os, signal, time
from dotenv import load_dotenv
from paho.mqtt import client as mqtt
from tapo import ApiClient

load_dotenv("/opt/tapo-bridge/.env")

TAPO_EMAIL    = os.environ["TAPO_EMAIL"]
TAPO_PASSWORD = os.environ["TAPO_PASSWORD"]
TAPO_HOST     = os.environ["TAPO_HOST"]
MQTT_HOST     = os.environ["MQTT_HOST"]
MQTT_PORT     = int(os.environ["MQTT_PORT"])
MQTT_USER     = os.environ["MQTT_USER"]
MQTT_PASS     = os.environ["MQTT_PASS"]
MQTT_TOPIC    = os.environ["MQTT_TOPIC"]
HOST_TAG      = os.environ.get("HOST_TAG", "pve01")
INTERVAL      = int(os.environ.get("INTERVAL", "10"))

logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s",
                    level=logging.INFO)
log = logging.getLogger("tapo-bridge")
stop = asyncio.Event()

def _handle_sigterm(*_):
    log.info("received SIGTERM, shutting down"); stop.set()
signal.signal(signal.SIGINT,  _handle_sigterm)
signal.signal(signal.SIGTERM, _handle_sigterm)

async def main():
    log.info("connecting to MQTT %s:%d as %s", MQTT_HOST, MQTT_PORT, MQTT_USER)
    mqttc = mqtt.Client(client_id=f"tapo-bridge-{HOST_TAG}", protocol=mqtt.MQTTv311)
    mqttc.username_pw_set(MQTT_USER, MQTT_PASS)
    mqttc.connect(MQTT_HOST, MQTT_PORT, keepalive=60)
    mqttc.loop_start()

    log.info("connecting to Tapo at %s (host_tag=%s)", TAPO_HOST, HOST_TAG)
    api = ApiClient(TAPO_EMAIL, TAPO_PASSWORD)
    plug = await api.p115(TAPO_HOST)

    log.info("polling every %d s, topic '%s'", INTERVAL, MQTT_TOPIC)
    while not stop.is_set():
        try:
            if plug is None:
                log.info("re-authenticating to Tapo at %s", TAPO_HOST)
                plug = await api.p115(TAPO_HOST)
            energy = await plug.get_energy_usage()
            cur    = await plug.get_current_power()
            payload = {
                "ts": int(time.time() * 1000),
                "host":   HOST_TAG,
                "device": "tapo_p115",
                "current_power_w":    cur.current_power,
                "today_energy_wh":    energy.today_energy,
                "month_energy_wh":    energy.month_energy,
                "today_runtime_min":  energy.today_runtime,
                "month_runtime_min":  energy.month_runtime,
            }
            mqttc.publish(MQTT_TOPIC, json.dumps(payload), qos=1, retain=False)
            log.info("published %.3f W", payload["current_power_w"])
        except Exception:
            log.exception("poll failed; will retry")
        try:
            await asyncio.wait_for(stop.wait(), timeout=INTERVAL)
        except asyncio.TimeoutError:
            pass

    mqttc.loop_stop(); mqttc.disconnect()

if __name__ == "__main__":
    asyncio.run(main())
