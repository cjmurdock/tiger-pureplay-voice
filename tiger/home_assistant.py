"""Optional: control the sim room lights and the LED strip through the Home Assistant REST API."""
import json
import logging
import urllib.request

log = logging.getLogger("tiger.ha")

# Colours Tiger knows for the LED strip, as RGB. The strip is RGB only (no white channel),
# so "white" and "warm white" are mixed from red, green and blue.
COLOURS = {
    "red": (255, 0, 0),
    "green": (0, 255, 0),
    "blue": (0, 0, 255),
    "white": (255, 255, 255),
    "warm white": (255, 160, 60),
    "yellow": (255, 200, 0),
    "orange": (255, 90, 0),
    "purple": (140, 0, 255),
    "pink": (255, 40, 140),
    "magenta": (255, 0, 255),
    "teal": (0, 200, 160),
    "cyan": (0, 255, 255),
}


def call_service(cfg, domain, service, data):
    """POST to /api/services/<domain>/<service>. Blocking; call from a worker thread."""
    url = cfg["url"].rstrip("/") + f"/api/services/{domain}/{service}"
    body = json.dumps(data).encode()
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Authorization": f"Bearer {cfg['token']}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as r:
        return 200 <= r.status < 300


def set_light(cfg, level):
    """Room lights. level: "dim" or "bright"."""
    pct = cfg["dim_brightness_pct"] if level == "dim" else cfg["bright_brightness_pct"]
    return call_service(cfg, "light", "turn_on",
                        {"entity_id": cfg["light_entity"], "brightness_pct": pct})


def led(cfg, action, value=None):
    """LED strip (home_assistant.led_entity).

    action: "on", "off", "colour" (value = a COLOURS name), "brightness" (value = 1..100)
    or "step" (value = percent change, + or -).
    """
    entity = cfg["led_entity"]
    if action == "off":
        return call_service(cfg, "light", "turn_off", {"entity_id": entity})
    data = {"entity_id": entity}
    if action == "colour":
        data["rgb_color"] = list(COLOURS[value])
    elif action == "brightness":
        data["brightness_pct"] = max(1, min(100, int(value)))
    elif action == "step":
        data["brightness_step_pct"] = int(value)
    return call_service(cfg, "light", "turn_on", data)
