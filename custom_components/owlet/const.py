"""Constants for the Owlet Smart Sock integration."""

DOMAIN = "owlet"

CONF_OWLET_EXPIRY = "expiry"
CONF_OWLET_REFRESH = "refresh"
CONF_CRY_ENTITY = "cry_entity"
CONF_CRY_WINDOW = "cry_window"

SUPPORTED_VERSIONS = [2, 3]
POLLING_INTERVAL = 5
FAST_POLLING_INTERVAL = 2
CRY_WINDOW_SECONDS = 300
MAX_CRY_WINDOW_SECONDS = 1800
MANUFACTURER = "Owlet Baby Care"
SLEEP_STATES = {0: "unknown", 1: "awake", 8: "light_sleep", 15: "deep_sleep"}
