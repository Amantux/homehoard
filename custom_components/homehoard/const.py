DOMAIN = "homehoard"

CONF_HOST = "host"
CONF_PORT = "port"
CONF_TOKEN = "token"
# Supervisor slug of the add-on that announced itself; pinned at setup so a
# later discovery from a different add-on cannot take over the entry.
CONF_ADDON_SLUG = "addon_slug"
CONF_UPDATE_INTERVAL = "update_interval"

DEFAULT_HOST = "http://127.0.0.1"
DEFAULT_PORT = 7745
DEFAULT_STATUS_PATH = "/api/v1/status"
DEFAULT_SUMMARY_PATH = "/api/v1/ha/summary"
DEFAULT_CALENDAR_PATH = "/api/v1/ha/calendar"
DEFAULT_SEARCH_PATH = "/api/v1/search"
DEFAULT_UPDATE_INTERVAL = 300

INTENT_LOCATE = "HomeHoardLocate"
INTENT_CHECKOUT = "HomeHoardCheckOut"
INTENT_CHECKIN = "HomeHoardCheckIn"
INTENT_CONTENTS = "HomeHoardContents"
SERVICE_LOCATE = "locate"
SERVICE_CHECKOUT = "check_out"
SERVICE_CHECKIN = "check_in"
SERVICE_CONTENTS = "contents"
