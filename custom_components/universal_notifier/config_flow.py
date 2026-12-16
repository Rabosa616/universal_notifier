"""Config flow for Universal Notifier."""
from __future__ import annotations

import json
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.util import dt as dt_util
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
)

from .const import (
    CHANNEL_TYPE_AUTO,
    CHANNEL_TYPES,
    CONF_CHANNEL_TYPE,
    CONF_MUTE_ENTITY,
    CONF_PERSON_ENTITIES,
    DOMAIN,
)

# ---------------------------------------------------------------------------
# Slot keys (ordine fisso)
# ---------------------------------------------------------------------------
SLOT_KEYS = ["morning", "afternoon", "evening", "night"]

# ---------------------------------------------------------------------------
# Default values (qui e non in const.py, perché usati solo nel config flow)
# ---------------------------------------------------------------------------
DEFAULT_ASSISTANT_NAME  = ""
DEFAULT_DATE_FORMAT     = "%H:%M:%S"
DEFAULT_INCLUDE_TIME    = True
DEFAULT_BOLD_PREFIX     = True
DEFAULT_IGNORE_TITLE_VOICE = True
DEFAULT_PRIORITY_VOLUME = 0.9
DEFAULT_DND             = {
    "weekday": {"start": "23:00", "end": "06:00"},
    "weekend": {"start": "00:00", "end": "08:00"},
}
DEFAULT_WEEKEND_DAYS       = ["5", "6"]  # 0=Mon ... 6=Sun
DEFAULT_TIME_SLOTS_WEEKDAY = {
    "morning":   {"start": "07:00", "volume": 0.35},
    "afternoon": {"start": "12:00", "volume": 0.40},
    "evening":   {"start": "19:00", "volume": 0.30},
    "night":     {"start": "21:30", "volume": 0.10},
}
DEFAULT_TIME_SLOTS_WEEKEND = {
    "morning":   {"start": "08:00", "volume": 0.30},
    "afternoon": {"start": "14:00", "volume": 0.40},
    "evening":   {"start": "19:00", "volume": 0.30},
    "night":     {"start": "22:30", "volume": 0.10},
}

# New nested default time_slots for config flow
DEFAULT_TIME_SLOTS = {
    "weekday": DEFAULT_TIME_SLOTS_WEEKDAY,
    "weekend": DEFAULT_TIME_SLOTS_WEEKEND,
}
DEFAULT_GREETINGS = {
    "morning":   ["Buongiorno", "Ben alzato", "Salve", "Buondì"],
    "afternoon": ["Buon pomeriggio", "Ciao", "Ben ritrovato"],
    "evening":   ["Buonasera", "Buona serata", "Ben tornato a casa"],
    "night":     ["Buonanotte", "Sogni d'oro", "È tardi"],
}

# ---------------------------------------------------------------------------
# Selector helpers
# ---------------------------------------------------------------------------
_SLIDER_0_1    = NumberSelector(
    NumberSelectorConfig(min=0.0, max=1.0, step=0.05, mode=NumberSelectorMode.SLIDER)
)
_TEXT          = TextSelector()
_BOOL          = BooleanSelector()
_MULTILINE     = TextSelector(TextSelectorConfig(multiline=True))
_PERSON_MULTI  = EntitySelector(EntitySelectorConfig(domain="person", multiple=True))
_MEDIA_PLAYER  = EntitySelector(EntitySelectorConfig(domain="media_player", multiple=True))
_MUTE_ENTITY   = EntitySelector(
    EntitySelectorConfig(domain=["switch", "input_boolean", "binary_sensor"])
)
_CHANNEL_TYPE_LABELS = {
    "auto": "Auto (deduce from the service domain)",
    "tts": "TTS (tts.speak → entity_id + media player)",
    "notify": "Notify (notify.* → target)",
    "announce": "Announce (assist_satellite.announce → entity_id)",
    "telegram": "Telegram (one call per chat_id)",
    "generic": "Generic (target)",
}
_CHANNEL_TYPE = SelectSelector(
    SelectSelectorConfig(
        options=[{"value": t, "label": _CHANNEL_TYPE_LABELS[t]} for t in CHANNEL_TYPES],
        mode=SelectSelectorMode.DROPDOWN,
    )
)
_WEEKDAY_MULTI = SelectSelector(
    SelectSelectorConfig(
        options=[
            {"value": "0", "label": "Monday"},
            {"value": "1", "label": "Tuesday"},
            {"value": "2", "label": "Wednesday"},
            {"value": "3", "label": "Thursday"},
            {"value": "4", "label": "Friday"},
            {"value": "5", "label": "Saturday"},
            {"value": "6", "label": "Sunday"},
        ],
        multiple=True,
        mode=SelectSelectorMode.DROPDOWN,
    )
)


def _is_valid_time(value: str) -> bool:
    """Return True if value is a valid HH:MM time string."""
    return bool(value and dt_util.parse_time(value) is not None)


def _mute_entity_from_input(user_input: dict) -> str:
    """Return the selected mute entity (empty string when cleared)."""
    value = user_input.get(CONF_MUTE_ENTITY) or ""
    if isinstance(value, list):
        value = value[0] if value else ""
    return str(value).strip()


def _channel_type_from_input(user_input: dict) -> str:
    """Return the selected channel type ('auto' when missing or unknown)."""
    value = user_input.get(CONF_CHANNEL_TYPE) or CHANNEL_TYPE_AUTO
    return value if value in CHANNEL_TYPES else CHANNEL_TYPE_AUTO


def _greetings_to_text(greetings: dict) -> dict[str, str]:
    """Convert {slot: [str, ...]} → {slot_greetings: "str\nstr"} for form pre-fill."""
    return {
        f"{slot}_greetings": "\n".join(greetings.get(slot, []))
        for slot in SLOT_KEYS
    }


def _text_to_greetings(user_input: dict) -> dict[str, list[str]]:
    """Convert form fields back to {slot: [str, ...]}."""
    return {
        slot: [
            line.strip()
            for line in user_input.get(f"{slot}_greetings", "").split("\n")
            if line.strip()
        ]
        for slot in SLOT_KEYS
    }


def _slots_to_fields(ts: dict, group: str = "weekday") -> dict:
    """Convert one group of time_slots to flat form fields with prefix."""
    # Handle old flat format (no weekday/weekend nesting)
    if isinstance(ts, dict) and "weekday" not in ts and "weekend" not in ts:
        group_data = ts
    else:
        group_data = ts.get(group, DEFAULT_TIME_SLOTS[group]) if isinstance(ts, dict) else ts
    if not isinstance(group_data, dict):
        group_data = DEFAULT_TIME_SLOTS[group]
    fields = {}
    for slot in SLOT_KEYS:
        slot_data = group_data.get(slot, DEFAULT_TIME_SLOTS[group][slot])
        fields[f"{group}_{slot}_start"]  = slot_data["start"]
        fields[f"{group}_{slot}_volume"] = slot_data["volume"]
    return fields


def _fields_to_slots(user_input: dict) -> dict:
    """Convert dual-group flat form fields back to nested time_slots dict."""
    result = {}
    for group in ("weekday", "weekend"):
        result[group] = {}
        for slot in SLOT_KEYS:
            result[group][slot] = {
                "start":  user_input[f"{group}_{slot}_start"],
                "volume": float(user_input[f"{group}_{slot}_volume"]),
            }
    return result


def _dual_time_slots_schema(defaults: dict, group: str) -> dict:
    """Return a partial schema dict for one group (weekday/weekend)."""
    d = _slots_to_fields(defaults, group)
    result = {}
    for slot in SLOT_KEYS:
        result[vol.Optional(
            f"{group}_{slot}_start", default=d[f"{group}_{slot}_start"]
        )] = _TEXT
        result[vol.Optional(
            f"{group}_{slot}_volume", default=d[f"{group}_{slot}_volume"]
        )] = _SLIDER_0_1
    return result


def _time_slots_schema(defaults: dict) -> vol.Schema:
    """Build the dual-group time_slots schema."""
    schema_dict = {}
    schema_dict.update(_dual_time_slots_schema(defaults, "weekday"))
    schema_dict.update(_dual_time_slots_schema(defaults, "weekend"))
    return vol.Schema(schema_dict)


def _greetings_schema(defaults: dict) -> vol.Schema:
    d = _greetings_to_text(defaults)
    return vol.Schema({
        vol.Optional("morning_greetings",   default=d["morning_greetings"]):   _MULTILINE,
        vol.Optional("afternoon_greetings", default=d["afternoon_greetings"]): _MULTILINE,
        vol.Optional("evening_greetings",   default=d["evening_greetings"]):   _MULTILINE,
        vol.Optional("night_greetings",     default=d["night_greetings"]):     _MULTILINE,
    })


# ===========================================================================
# CONFIG FLOW (setup iniziale, guidato, step-by-step)
# ===========================================================================

class UniversalNotifierConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle initial setup via UI."""

    VERSION = 1

    def __init__(self):
        self._data: dict = {}

    # ── Step 1: Global settings + DND ──────────────────────────────────────

    async def async_step_user(self, user_input=None):
        errors = {}

        if user_input is not None:
            wd_dnd_start  = user_input.get("weekday_dnd_start", "")
            wd_dnd_end    = user_input.get("weekday_dnd_end", "")
            we_dnd_start  = user_input.get("weekend_dnd_start", "")
            we_dnd_end    = user_input.get("weekend_dnd_end", "")
            if not _is_valid_time(wd_dnd_start):
                errors["weekday_dnd_start"] = "invalid_time"
            elif not _is_valid_time(wd_dnd_end):
                errors["weekday_dnd_end"] = "invalid_time"
            elif not _is_valid_time(we_dnd_start):
                errors["weekend_dnd_start"] = "invalid_time"
            elif not _is_valid_time(we_dnd_end):
                errors["weekend_dnd_end"] = "invalid_time"
            else:
                self._data.update({
                    "assistant_name":       user_input["assistant_name"],
                    "date_format":          user_input["date_format"],
                    "include_time":         user_input["include_time"],
                    "bold_prefix":          user_input["bold_prefix"],
                    "ignore_title_voice":   user_input["ignore_title_voice"],
                    "priority_volume":      float(user_input["priority_volume"]),
                    "person_entities":      user_input.get("person_entities", []),
                    "weekend_days":         [int(d) if isinstance(d, str) else d for d in user_input.get("weekend_days", ["5", "6"])],
                    "dnd": {
                        "weekday": {"start": wd_dnd_start, "end": wd_dnd_end},
                        "weekend": {"start": we_dnd_start, "end": we_dnd_end},
                    },
                })
                return await self.async_step_time_slots()

        schema = vol.Schema({
            vol.Optional("assistant_name",    default=DEFAULT_ASSISTANT_NAME):      _TEXT,
            vol.Optional("date_format",       default=DEFAULT_DATE_FORMAT):         _TEXT,
            vol.Optional("include_time",      default=DEFAULT_INCLUDE_TIME):        _BOOL,
            vol.Optional("bold_prefix",       default=DEFAULT_BOLD_PREFIX):         _BOOL,
            vol.Optional("ignore_title_voice",default=DEFAULT_IGNORE_TITLE_VOICE):  _BOOL,
            vol.Optional("priority_volume",   default=DEFAULT_PRIORITY_VOLUME):     _SLIDER_0_1,
            vol.Optional("person_entities",   default=[]):                          _PERSON_MULTI,
            vol.Optional("weekend_days",      default=DEFAULT_WEEKEND_DAYS):        _WEEKDAY_MULTI,
            vol.Optional("weekday_dnd_start", default=DEFAULT_DND["weekday"]["start"]): _TEXT,
            vol.Optional("weekday_dnd_end",   default=DEFAULT_DND["weekday"]["end"]):   _TEXT,
            vol.Optional("weekend_dnd_start", default=DEFAULT_DND["weekend"]["start"]): _TEXT,
            vol.Optional("weekend_dnd_end",   default=DEFAULT_DND["weekend"]["end"]):   _TEXT,
        })
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    # ── Step 2: Time slots ─────────────────────────────────────────────────

    async def async_step_time_slots(self, user_input=None):
        errors = {}

        if user_input is not None:
            valid = True
            for group in ("weekday", "weekend"):
                for slot in SLOT_KEYS:
                    t = user_input.get(f"{group}_{slot}_start", "")
                    if not _is_valid_time(t):
                        errors[f"{group}_{slot}_start"] = "invalid_time"
                        valid = False
            if valid:
                self._data["time_slots"] = _fields_to_slots(user_input)
                return await self.async_step_greetings()

        return self.async_show_form(
            step_id="time_slots",
            data_schema=_time_slots_schema(DEFAULT_TIME_SLOTS),
            errors=errors,
        )

    # ── Step 3: Greetings ─────────────────────────────────────────────────

    async def async_step_greetings(self, user_input=None):
        if user_input is not None:
            self._data["greetings"] = _text_to_greetings(user_input)
            return await self.async_step_add_first_channel()

        return self.async_show_form(
            step_id="greetings",
            data_schema=_greetings_schema(DEFAULT_GREETINGS),
        )

    # ── Step 4: First channel (required) → create entry ───────────────────

    async def async_step_add_first_channel(self, user_input=None):
        errors = {}

        if user_input is not None:
            alias   = (user_input.get("alias") or "").strip()
            service = (user_input.get("service") or "").strip()

            if not alias:
                errors["alias"] = "required"
            elif not service or "." not in service:
                errors["service"] = "invalid_service"
            else:
                alt_raw = (user_input.get("alt_services") or "{}").strip()
                try:
                    alt_services = json.loads(alt_raw) if alt_raw else {}
                    if not isinstance(alt_services, dict):
                        raise ValueError
                except (json.JSONDecodeError, ValueError):
                    errors["alt_services"] = "invalid_json"
                    alt_services = None

                if alt_services is not None:
                    self._data["channels"] = {
                        alias: {
                            "service":      service,
                            CONF_CHANNEL_TYPE: _channel_type_from_input(user_input),
                            "target":       (user_input.get("target") or "").strip(),
                            "is_voice":     user_input.get("is_voice", False),
                            "alt_services": alt_services,
                            "default_media_player": user_input.get("default_media_player", [""])[0] if user_input.get("default_media_player") else "",
                            "mute_entity":  _mute_entity_from_input(user_input),
                        }
                    }
                    await self.async_set_unique_id(DOMAIN)
                    self._abort_if_unique_id_configured()
                    return self.async_create_entry(title="Universal Notifier", data=self._data)

        schema = vol.Schema({
            vol.Required("alias"):                       _TEXT,
            vol.Required("service"):                     _TEXT,
            vol.Optional(CONF_CHANNEL_TYPE, default=CHANNEL_TYPE_AUTO): _CHANNEL_TYPE,
            vol.Optional("target",       default=""):    _TEXT,
            vol.Optional("is_voice",     default=False): _BOOL,
            vol.Optional("alt_services", default="{}"):  _MULTILINE,
            vol.Optional("default_media_player", default=[]):  _MEDIA_PLAYER,
            vol.Optional(CONF_MUTE_ENTITY):              _MUTE_ENTITY,
        })
        return self.async_show_form(step_id="add_first_channel", data_schema=schema, errors=errors)

    # ── Attach OptionsFlow ─────────────────────────────────────────────────

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return UniversalNotifierOptionsFlow(config_entry)


# ===========================================================================
# OPTIONS FLOW (menu-driven per editing post-setup)
# ===========================================================================

class UniversalNotifierOptionsFlow(config_entries.OptionsFlow):
    """Handle reconfiguration via UI (Settings → Integrations → Configure)."""

    def __init__(self, config_entry):
        self._entry = config_entry
        # Accumula tutte le options correnti (non perdiamo sezioni non modificate)
        self._current_options: dict = dict(config_entry.options)
        # Valori effettivi = data + options (options sovrascrivono)
        self._effective: dict = {**config_entry.data, **self._current_options}
        # Alias del canale in fase di modifica (per edit_channel)
        self._editing_alias: str | None = None

    def _save(self):
        """Return async_create_entry with the full current options dict."""
        return self.async_create_entry(data=self._current_options)

    # ── Menu principale ────────────────────────────────────────────────────

    async def async_step_init(self, user_input=None):
        return self.async_show_menu(
            step_id="init",
            menu_options=["global_settings", "dnd", "time_slots", "greetings", "channels_menu"],
        )

    # ── Global settings ────────────────────────────────────────────────────

    async def async_step_global_settings(self, user_input=None):
        if user_input is not None:
            self._current_options.update({
                "assistant_name":       user_input["assistant_name"],
                "date_format":          user_input["date_format"],
                "include_time":         user_input["include_time"],
                "bold_prefix":          user_input["bold_prefix"],
                "ignore_title_voice":   user_input["ignore_title_voice"],
                "priority_volume":      float(user_input["priority_volume"]),
                "person_entities":      user_input.get("person_entities", []),
                "weekend_days":         [int(d) if isinstance(d, str) else d for d in user_input.get("weekend_days", ["5", "6"])],
            })
            return self._save()

        eff = self._effective
        schema = vol.Schema({
            vol.Optional("assistant_name",     default=eff.get("assistant_name",     DEFAULT_ASSISTANT_NAME)):      _TEXT,
            vol.Optional("date_format",        default=eff.get("date_format",        DEFAULT_DATE_FORMAT)):         _TEXT,
            vol.Optional("include_time",       default=eff.get("include_time",       DEFAULT_INCLUDE_TIME)):        _BOOL,
            vol.Optional("bold_prefix",        default=eff.get("bold_prefix",        DEFAULT_BOLD_PREFIX)):         _BOOL,
            vol.Optional("ignore_title_voice", default=eff.get("ignore_title_voice", DEFAULT_IGNORE_TITLE_VOICE)):  _BOOL,
            vol.Optional("priority_volume",    default=eff.get("priority_volume",    DEFAULT_PRIORITY_VOLUME)):     _SLIDER_0_1,
            vol.Optional("person_entities",    default=eff.get("person_entities",    [])):                          _PERSON_MULTI,
            vol.Optional("weekend_days",       default=eff.get("weekend_days",       DEFAULT_WEEKEND_DAYS)):        _WEEKDAY_MULTI,
        })
        return self.async_show_form(step_id="global_settings", data_schema=schema)

    # ── DND ────────────────────────────────────────────────────────────────

    async def async_step_dnd(self, user_input=None):
        errors = {}

        if user_input is not None:
            wd_dnd_start  = user_input.get("weekday_dnd_start", "")
            wd_dnd_end    = user_input.get("weekday_dnd_end", "")
            we_dnd_start  = user_input.get("weekend_dnd_start", "")
            we_dnd_end    = user_input.get("weekend_dnd_end", "")
            if not _is_valid_time(wd_dnd_start):
                errors["weekday_dnd_start"] = "invalid_time"
            elif not _is_valid_time(wd_dnd_end):
                errors["weekday_dnd_end"] = "invalid_time"
            elif not _is_valid_time(we_dnd_start):
                errors["weekend_dnd_start"] = "invalid_time"
            elif not _is_valid_time(we_dnd_end):
                errors["weekend_dnd_end"] = "invalid_time"
            else:
                self._current_options["dnd"] = {
                    "weekday": {"start": wd_dnd_start, "end": wd_dnd_end},
                    "weekend": {"start": we_dnd_start, "end": we_dnd_end},
                }
                return self._save()

        dnd = self._effective.get("dnd", DEFAULT_DND)
        # Retrocompat: flat format → nested
        if "weekday" not in dnd and "start" in dnd:
            dnd = {"weekday": dnd, "weekend": dnd}
        wd = dnd.get("weekday", DEFAULT_DND["weekday"])
        we = dnd.get("weekend", DEFAULT_DND["weekend"])
        schema = vol.Schema({
            vol.Optional("weekday_dnd_start", default=wd.get("start", DEFAULT_DND["weekday"]["start"])): _TEXT,
            vol.Optional("weekday_dnd_end",   default=wd.get("end",   DEFAULT_DND["weekday"]["end"])):   _TEXT,
            vol.Optional("weekend_dnd_start", default=we.get("start", DEFAULT_DND["weekend"]["start"])): _TEXT,
            vol.Optional("weekend_dnd_end",   default=we.get("end",   DEFAULT_DND["weekend"]["end"])):   _TEXT,
        })
        return self.async_show_form(step_id="dnd", data_schema=schema, errors=errors)

    # ── Time slots ─────────────────────────────────────────────────────────

    async def async_step_time_slots(self, user_input=None):
        errors = {}

        if user_input is not None:
            valid = True
            for group in ("weekday", "weekend"):
                for slot in SLOT_KEYS:
                    t = user_input.get(f"{group}_{slot}_start", "")
                    if not _is_valid_time(t):
                        errors[f"{group}_{slot}_start"] = "invalid_time"
                        valid = False
            if valid:
                self._current_options["time_slots"] = _fields_to_slots(user_input)
                return self._save()

        return self.async_show_form(
            step_id="time_slots",
            data_schema=_time_slots_schema(self._effective.get("time_slots", DEFAULT_TIME_SLOTS)),
            errors=errors,
        )

    # ── Greetings ──────────────────────────────────────────────────────────

    async def async_step_greetings(self, user_input=None):
        if user_input is not None:
            self._current_options["greetings"] = _text_to_greetings(user_input)
            return self._save()

        return self.async_show_form(
            step_id="greetings",
            data_schema=_greetings_schema(self._effective.get("greetings", DEFAULT_GREETINGS)),
        )

    # ── Channels menu ──────────────────────────────────────────────────────

    async def async_step_channels_menu(self, user_input=None):
        return self.async_show_menu(
            step_id="channels_menu",
            menu_options=["add_channel", "edit_channel", "remove_channel"],
        )

    # ── Add channel ────────────────────────────────────────────────────────

    async def async_step_add_channel(self, user_input=None):
        errors = {}

        if user_input is not None:
            alias   = (user_input.get("alias") or "").strip()
            service = (user_input.get("service") or "").strip()

            if not alias:
                errors["alias"] = "required"
            elif not service:
                errors["service"] = "required"
            elif "." not in service:
                errors["service"] = "invalid_service"
            else:
                alt_raw = (user_input.get("alt_services") or "{}").strip()
                try:
                    alt_services = json.loads(alt_raw) if alt_raw else {}
                    if not isinstance(alt_services, dict):
                        raise ValueError
                except (json.JSONDecodeError, ValueError):
                    errors["alt_services"] = "invalid_json"
                    alt_services = None

                if alt_services is not None:
                    channels = dict(self._current_options.get(
                        "channels",
                        self._effective.get("channels", {}),
                    ))
                    channels[alias] = {
                        "service":      service,
                        CONF_CHANNEL_TYPE: _channel_type_from_input(user_input),
                        "target":       (user_input.get("target") or "").strip(),
                        "is_voice":     user_input.get("is_voice", False),
                        "alt_services": alt_services,
                        "default_media_player": user_input.get("default_media_player", [""])[0] if user_input.get("default_media_player") else "",
                        "mute_entity":  _mute_entity_from_input(user_input),
                    }
                    self._current_options["channels"] = channels
                    return self._save()

        schema = vol.Schema({
            vol.Required("alias"):                       _TEXT,
            vol.Required("service"):                     _TEXT,
            vol.Optional(CONF_CHANNEL_TYPE, default=CHANNEL_TYPE_AUTO): _CHANNEL_TYPE,
            vol.Optional("target",       default=""):    _TEXT,
            vol.Optional("is_voice",     default=False): _BOOL,
            vol.Optional("alt_services", default="{}"):  _MULTILINE,
            vol.Optional("default_media_player", default=[]):  _MEDIA_PLAYER,
            vol.Optional(CONF_MUTE_ENTITY):              _MUTE_ENTITY,
        })
        return self.async_show_form(step_id="add_channel", data_schema=schema, errors=errors)

    # ── Edit channel (step 1: select) ─────────────────────────────────────

    async def async_step_edit_channel(self, user_input=None):
        channels = self._effective.get("channels", {})

        if not channels:
            return await self.async_step_channels_menu()

        if user_input is not None:
            self._editing_alias = user_input["alias"]
            return await self.async_step_edit_channel_form()

        schema = vol.Schema({
            vol.Required("alias"): SelectSelector(
                SelectSelectorConfig(
                    options=list(channels.keys()),
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
        })
        return self.async_show_form(step_id="edit_channel", data_schema=schema)

    # ── Edit channel (step 2: form) ─────────────────────────────────────

    async def async_step_edit_channel_form(self, user_input=None):
        errors = {}
        channels = dict(self._current_options.get(
            "channels", self._effective.get("channels", {}),
        ))
        old_alias = self._editing_alias
        ch = channels.get(old_alias, {})

        if user_input is not None:
            alias   = (user_input.get("alias") or "").strip()
            service = (user_input.get("service") or "").strip()

            if not alias:
                errors["alias"] = "required"
            elif not service:
                errors["service"] = "required"
            elif "." not in service:
                errors["service"] = "invalid_service"
            else:
                alt_raw = (user_input.get("alt_services") or "{}").strip()
                try:
                    alt_services = json.loads(alt_raw) if alt_raw else {}
                    if not isinstance(alt_services, dict):
                        raise ValueError
                except (json.JSONDecodeError, ValueError):
                    errors["alt_services"] = "invalid_json"
                    alt_services = None

                if alt_services is not None:
                    # Se l'alias è cambiato (rename), rimuovi la vecchia chiave
                    if alias != old_alias:
                        channels.pop(old_alias, None)
                    channels[alias] = {
                        "service":      service,
                        CONF_CHANNEL_TYPE: _channel_type_from_input(user_input),
                        "target":       (user_input.get("target") or "").strip(),
                        "is_voice":     user_input.get("is_voice", False),
                        "alt_services": alt_services,
                        "default_media_player": user_input.get("default_media_player", [""])[0] if user_input.get("default_media_player") else "",
                        "mute_entity":  _mute_entity_from_input(user_input),
                    }
                    self._current_options["channels"] = channels
                    self._editing_alias = None
                    return self._save()

        # Pre-fill defaults dai valori correnti del canale
        default_mp = ch.get("default_media_player", "")
        default_mp_list = [default_mp] if default_mp else []

        schema = vol.Schema({
            vol.Optional("alias",        default=old_alias):                                        _TEXT,
            vol.Optional("service",      default=ch.get("service", "")):                            _TEXT,
            vol.Optional(CONF_CHANNEL_TYPE, default=ch.get(CONF_CHANNEL_TYPE, CHANNEL_TYPE_AUTO)): _CHANNEL_TYPE,
            vol.Optional("target",       default=ch.get("target", "")):                             _TEXT,
            vol.Optional("is_voice",     default=ch.get("is_voice", False)):                        _BOOL,
            vol.Optional("alt_services", default=json.dumps(ch.get("alt_services", {}), indent=2)): _MULTILINE,
            vol.Optional("default_media_player", default=default_mp_list):                          _MEDIA_PLAYER,
            vol.Optional(
                CONF_MUTE_ENTITY,
                description={"suggested_value": ch.get(CONF_MUTE_ENTITY) or None},
            ):                                                                                      _MUTE_ENTITY,
        })
        return self.async_show_form(step_id="edit_channel_form", data_schema=schema, errors=errors)

    # ── Remove channel ─────────────────────────────────────────────────────

    async def async_step_remove_channel(self, user_input=None):
        channels = self._effective.get("channels", {})

        if not channels:
            # Nessun canale da rimuovere — torna al menu
            return await self.async_step_channels_menu()

        if user_input is not None:
            alias_to_remove = user_input.get("alias")
            channels = dict(self._current_options.get("channels", dict(channels)))
            channels.pop(alias_to_remove, None)
            self._current_options["channels"] = channels
            return self._save()

        schema = vol.Schema({
            vol.Required("alias"): SelectSelector(
                SelectSelectorConfig(
                    options=list(channels.keys()),
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
        })
        return self.async_show_form(step_id="remove_channel", data_schema=schema)
