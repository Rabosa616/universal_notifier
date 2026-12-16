"""Tests for __init__.py — service handler, DND, routing, voice queue."""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from freezegun import freeze_time

from custom_components.universal_notifier.const import (
    CONF_BOLD_PREFIX, CONF_CHANNEL_TYPE, CONF_CHANNELS, CONF_CHAT_ID,
    CONF_DATA,
    CONF_DEFAULT_MEDIA_PLAYER, CONF_DND, CONF_GREETINGS,
    CONF_IGNORE_TITLE_VOICE, CONF_INCLUDE_TIME, CONF_IS_VOICE, CONF_MESSAGE,
    CONF_MUTE_ENTITY,
    CONF_OVERRIDE_GREETINGS, CONF_PERSON_ENTITIES, CONF_PRIORITY,
    CONF_PRIORITY_VOLUME, CONF_SERVICE, CONF_SKIP_GREETING, CONF_TARGET,
    CONF_TARGET_DATA, CONF_TARGETS, CONF_TIME_SLOTS, CONF_TITLE, CONF_TYPE,
    DOMAIN, ENTITY_DND_OVERRIDE, ENTITY_LAST_MESSAGE)
from tests.conftest import DEFAULT_DATA

# ============================================================================
# Service registration
# ============================================================================

class TestServiceRegistration:
    async def test_send_service_registered(self, hass, setup_integration):
        """The 'send' service should be registered after setup."""
        assert hass.services.has_service(DOMAIN, "send")


# ============================================================================
# Channel routing
# ============================================================================

class TestChannelRouting:
    async def test_text_channel_calls_notify(
        self, hass, _call_send, service_calls
    ):
        """Text channel should call the configured notify service."""
        await _call_send(
            message="Test message",
            targets=["test_text"],
        )
        notify_calls = [c for c in service_calls if c["domain"] == "notify"]
        assert len(notify_calls) >= 1
        assert notify_calls[0]["service"] == "mobile_app"
        assert "Test message" in notify_calls[0]["data"].get("message", "")

    async def test_unknown_target_is_skipped(
        self, hass, _call_send, service_calls
    ):
        """Unknown target alias should be silently skipped."""
        await _call_send(
            message="Test",
            targets=["nonexistent"],
        )
        assert len(service_calls) == 0

    async def test_multiple_targets(
        self, hass, _call_send, service_calls
    ):
        """Multiple targets should produce multiple service calls."""
        await _call_send(
            message="Broadcast",
            targets=["test_text", "test_telegram"],
        )
        domains = [c["domain"] for c in service_calls]
        assert "notify" in domains


# ============================================================================
# Empty target / notify.send_message
# ============================================================================

class TestEmptyTarget:
    @freeze_time("2026-06-17 10:00:00")
    async def test_empty_target_not_forwarded(
        self, hass, _call_send, service_calls, setup_integration
    ):
        """An empty target must not be forwarded as ['']."""
        entry = setup_integration
        conf = hass.data[DOMAIN][entry.entry_id]["conf"]
        original = conf[CONF_CHANNELS]["test_text"][CONF_TARGET]
        conf[CONF_CHANNELS]["test_text"][CONF_TARGET] = ""
        try:
            await _call_send(message="Test", targets=["test_text"])
            notify_calls = [c for c in service_calls if c["domain"] == "notify"]
            assert len(notify_calls) >= 1
            assert "target" not in notify_calls[0]["data"]
        finally:
            conf[CONF_CHANNELS]["test_text"][CONF_TARGET] = original


class TestNotifySendMessage:
    @freeze_time("2026-06-17 10:00:00")
    async def test_notify_send_message_target_kwarg(
        self, hass, _call_send, service_calls, setup_integration
    ):
        """notify.send_message must get target as kwarg, not inside data."""
        entry = setup_integration
        conf = hass.data[DOMAIN][entry.entry_id]["conf"]
        conf[CONF_CHANNELS]["mail_gianpi"] = {
            CONF_SERVICE: "notify.send_message",
            CONF_TARGET: "notify.gianpi_homeassistant",
            CONF_IS_VOICE: False,
            CONF_DEFAULT_MEDIA_PLAYER: "",
        }
        try:
            await _call_send(
                message="Prova", title="Casa Smart", targets=["mail_gianpi"]
            )
            calls = [
                c for c in service_calls
                if c["domain"] == "notify" and c["service"] == "send_message"
            ]
            assert len(calls) == 1
            assert "target" not in calls[0]["data"]
            assert "data" not in calls[0]["data"]
            assert calls[0]["data"].get("message")
            assert calls[0]["target"] == {"entity_id": ["notify.gianpi_homeassistant"]}
        finally:
            conf[CONF_CHANNELS].pop("mail_gianpi", None)


# ============================================================================
# DND logic
# ============================================================================

class TestDNDLogic:
    @freeze_time("2026-06-17 02:00:00")  # Wednesday, inside DND
    async def test_voice_skipped_during_dnd(
        self, hass, _call_send, service_calls
    ):
        """Voice channels should be skipped during DND hours."""
        await _call_send(
            message="Night alert",
            targets=["test_voice"],
        )
        tts_calls = [c for c in service_calls if c["domain"] == "tts"]
        assert len(tts_calls) == 0

    @freeze_time("2026-06-17 02:00:00")  # Wednesday, inside DND
    async def test_text_not_skipped_during_dnd(
        self, hass, _call_send, service_calls
    ):
        """Text channels should NOT be skipped during DND hours."""
        await _call_send(
            message="Text alert",
            targets=["test_text"],
        )
        notify_calls = [c for c in service_calls if c["domain"] == "notify"]
        assert len(notify_calls) >= 1

    @freeze_time("2026-06-17 02:00:00")
    async def test_priority_bypasses_dnd(
        self, hass, _call_send, service_calls
    ):
        """Priority messages should bypass DND on voice channels."""
        await _call_send(
            message="Emergency!",
            targets=["test_voice"],
            priority=True,
        )
        tts_calls = [c for c in service_calls if c["domain"] == "tts"]
        assert len(tts_calls) >= 1

    @freeze_time("2026-06-17 10:00:00")  # Wednesday, outside DND
    async def test_voice_works_outside_dnd(
        self, hass, _call_send, service_calls
    ):
        """Voice channels should work outside DND hours."""
        await _call_send(
            message="Daytime alert",
            targets=["test_voice"],
        )
        tts_calls = [c for c in service_calls if c["domain"] == "tts"]
        assert len(tts_calls) >= 1

    @freeze_time("2026-06-20 02:00:00")  # Saturday, inside weekend DND (00:00-08:00)
    async def test_weekend_dnd_uses_weekend_schedule(
        self, hass, _call_send, service_calls
    ):
        """Weekend DND should use the weekend schedule."""
        await _call_send(
            message="Weekend night",
            targets=["test_voice"],
        )
        tts_calls = [c for c in service_calls if c["domain"] == "tts"]
        assert len(tts_calls) == 0

    @freeze_time("2026-06-17 01:00:00")  # Wednesday 01:00 — inside weekday DND (23:00-06:00)
    async def test_weekday_dnd_uses_weekday_schedule(
        self, hass, _call_send, service_calls
    ):
        """Weekday DND at 01:00 should be active (23:00-06:00 range)."""
        await _call_send(
            message="Weekday night",
            targets=["test_voice"],
        )
        tts_calls = [c for c in service_calls if c["domain"] == "tts"]
        assert len(tts_calls) == 0


# ============================================================================
# DND Override switch
# ============================================================================

class TestDNDOverride:
    @freeze_time("2026-06-17 12:00:00")  # Outside normal DND
    async def test_dnd_override_forces_dnd(
        self, hass, _call_send, service_calls, setup_integration
    ):
        """DND override switch should force DND even outside normal hours."""
        # Configure entity registry to return an entity_id for the DND override switch
        dnd_entity_id = "switch.universal_notifier_dnd_override"
        hass._mock_ent_reg.async_get_entity_id = MagicMock(
            side_effect=lambda domain, platform, uid: (
                dnd_entity_id if uid == f"{DOMAIN}_test_entry_id_{ENTITY_DND_OVERRIDE}"
                else None
            )
        )

        # Set DND override switch to "on"
        hass.states.async_set(dnd_entity_id, "on")

        await _call_send(
            message="Should be blocked",
            targets=["test_voice"],
        )
        tts_calls = [c for c in service_calls if c["domain"] == "tts"]
        assert len(tts_calls) == 0


# ============================================================================
# Greetings
# ============================================================================

class TestGreetings:
    @freeze_time("2026-06-17 09:00:00")  # Morning
    async def test_greeting_included_in_message(
        self, hass, _call_send, service_calls
    ):
        """Morning greeting should be included in the message."""
        await _call_send(
            message="Test",
            targets=["test_text"],
        )
        assert len(service_calls) >= 1
        msg = service_calls[0]["data"].get("message", "")
        assert "Buongiorno" in msg

    @freeze_time("2026-06-17 09:00:00")
    async def test_skip_greeting(
        self, hass, _call_send, service_calls
    ):
        """skip_greeting=True should omit the greeting."""
        await _call_send(
            message="Test",
            targets=["test_text"],
            skip_greeting=True,
        )
        msg = service_calls[0]["data"].get("message", "")
        assert "Buongiorno" not in msg

    @freeze_time("2026-06-17 09:00:00")
    async def test_override_greetings(
        self, hass, _call_send, service_calls
    ):
        """override_greetings should replace default greetings."""
        await _call_send(
            message="Test",
            targets=["test_text"],
            override_greetings={"morning": ["Ciao custom"]},
        )
        msg = service_calls[0]["data"].get("message", "")
        assert "Ciao custom" in msg


# ============================================================================
# Title and bold prefix
# ============================================================================

class TestTitleAndPrefix:
    @freeze_time("2026-06-17 10:00:00")
    async def test_title_included(
        self, hass, _call_send, service_calls
    ):
        """Title should be included in the payload."""
        await _call_send(
            message="Body text",
            title="My Title",
            targets=["test_text"],
        )
        assert len(service_calls) >= 1
        data = service_calls[0]["data"]
        title = data.get("title", "")
        assert "My Title" in title

    @freeze_time("2026-06-17 10:00:00")
    async def test_bold_prefix_in_message(
        self, hass, _call_send, service_calls
    ):
        """Bold prefix [Name - Time] should be in the message."""
        await _call_send(
            message="Body",
            targets=["test_text"],
        )
        msg = service_calls[0]["data"].get("message", "")
        assert "Assistant" in msg  # configured name

    @freeze_time("2026-06-17 10:00:00")
    async def test_include_time_false(
        self, hass, _call_send, service_calls
    ):
        """include_time=False should omit time from prefix."""
        await _call_send(
            message="Body",
            targets=["test_text"],
            include_time=False,
        )
        msg = service_calls[0]["data"].get("message", "")
        # Time format is %H:%M:%S — if no time, prefix bracket should not have colon
        if "]" in msg:
            prefix_part = msg.split("]")[0]
            assert ":" not in prefix_part

    @freeze_time("2026-06-17 10:00:00")
    async def test_skip_assistant_name(
        self, hass, _call_send, service_calls
    ):
        """skip_assistant_name=True should omit the name but keep the time prefix."""
        await _call_send(
            message="Body",
            targets=["test_text"],
            skip_assistant_name=True,
        )
        msg = service_calls[0]["data"].get("message", "")
        assert "Assistant" not in msg  # configured name
        assert msg.startswith("[")  # time-only prefix remains
        assert ":" in msg.split("]")[0]

    @freeze_time("2026-06-17 10:00:00")
    async def test_skip_assistant_name_no_time_no_greeting(
        self, hass, _call_send, service_calls
    ):
        """With name, time and greeting all skipped, message is just the raw body."""
        await _call_send(
            message="Body",
            targets=["test_text"],
            skip_assistant_name=True,
            include_time=False,
            skip_greeting=True,
        )
        msg = service_calls[0]["data"].get("message", "")
        assert msg == "Body"

    @freeze_time("2026-06-17 10:00:00")
    async def test_skip_assistant_name_with_title(
        self, hass, _call_send, service_calls
    ):
        """skip_assistant_name=True should omit the name from the title prefix too."""
        await _call_send(
            message="Body",
            title="My Title",
            targets=["test_text"],
            skip_assistant_name=True,
        )
        data = service_calls[0]["data"]
        title = data.get("title", "")
        assert "Assistant" not in title
        assert "My Title" in title


# ============================================================================
# Telegram routing
# ============================================================================

class TestTelegramRouting:
    @freeze_time("2026-06-17 10:00:00")
    async def test_telegram_chat_id_as_int(
        self, hass, _call_send, service_calls
    ):
        """Telegram chat_id should be sent as int in the payload."""
        await _call_send(
            message="Telegram test",
            targets=["test_telegram"],
        )
        telegram_calls = [c for c in service_calls if c["domain"] == "telegram_bot"]
        assert len(telegram_calls) >= 1
        assert telegram_calls[0]["data"][CONF_CHAT_ID] == 123456789

    @freeze_time("2026-06-17 10:00:00")
    async def test_comma_separated_targets(
        self, hass, _call_send, service_calls, setup_integration
    ):
        """Comma-separated target in config should produce multiple calls."""
        entry = setup_integration
        conf = hass.data[DOMAIN][entry.entry_id]["conf"]
        original_target = conf[CONF_CHANNELS]["test_telegram"][CONF_TARGET]
        conf[CONF_CHANNELS]["test_telegram"][CONF_TARGET] = "111,222"
        try:
            await _call_send(
                message="Multi telegram",
                targets=["test_telegram"],
            )
            telegram_calls = [c for c in service_calls if c["domain"] == "telegram_bot"]
            assert len(telegram_calls) == 2
            chat_ids = {c["data"][CONF_CHAT_ID] for c in telegram_calls}
            assert chat_ids == {111, 222}
        finally:
            conf[CONF_CHANNELS]["test_telegram"][CONF_TARGET] = original_target


# ============================================================================
# Last message entity
# ============================================================================

class TestLastMessage:
    @freeze_time("2026-06-17 10:00:00")
    async def test_last_message_entity_updated(
        self, hass, _call_send, service_calls, setup_integration
    ):
        """Last message text entity should be updated after send."""
        # Configure entity registry to return entity_id for last message
        last_msg_entity_id = "text.universal_notifier_last_message_sent"
        hass._mock_ent_reg.async_get_entity_id = MagicMock(
            side_effect=lambda domain, platform, uid: (
                last_msg_entity_id
                if uid == f"{DOMAIN}_test_entry_id_{ENTITY_LAST_MESSAGE}"
                else None
            )
        )

        hass.states.async_set(last_msg_entity_id, "")

        await _call_send(
            message="Hello world",
            targets=["test_text"],
        )
        # The handler calls text.set_value — check it was called
        text_calls = [c for c in service_calls if c["domain"] == "text"]
        assert len(text_calls) >= 1
        assert text_calls[0]["data"]["value"] == "Hello world"


# ============================================================================
# Time slots / volume
# ============================================================================

class TestTimeSlots:
    @freeze_time("2026-06-17 09:00:00")  # Morning, weekday
    async def test_morning_slot_volume(
        self, hass, _call_send, service_calls
    ):
        """Morning slot should use morning volume (0.35)."""
        await _call_send(
            message="Volume test",
            targets=["test_voice"],
        )
        volume_calls = [
            c for c in service_calls
            if c["domain"] == "media_player" and c["service"] == "volume_set"
        ]
        assert len(volume_calls) >= 1
        assert volume_calls[0]["data"]["volume_level"] == 0.35


# ============================================================================
# notification_mode
# ============================================================================

class TestNotificationMode:
    @freeze_time("2026-06-17 10:00:00")
    async def test_text_home_mode_skips_voice(self, hass, service_calls, mock_config_entry):
        """Text home mode should skip voice channels when person_entities configured."""
        from custom_components.universal_notifier import async_setup_entry

        # Set person_entities BEFORE setup (captured by closure)
        entry_data = DEFAULT_DATA.copy()
        entry_data[CONF_PERSON_ENTITIES] = ["person.test"]
        mock_config_entry.data = entry_data

        mock_ent_reg = MagicMock()
        mock_ent_reg.async_get_entity_id = MagicMock(return_value=None)
        hass._mock_ent_reg = mock_ent_reg

        with (
            patch("custom_components.universal_notifier.er.async_get", return_value=mock_ent_reg),
            patch("asyncio.sleep", new_callable=AsyncMock),
        ):
            await async_setup_entry(hass, mock_config_entry)

        hass.data[DOMAIN][mock_config_entry.entry_id]["notification_mode"] = "Text home"

        hass.services.clear_calls()
        with patch("custom_components.universal_notifier.er.async_get", return_value=mock_ent_reg):
            await hass.services.async_call(DOMAIN, "send", {
                "message": "Test",
                "targets": ["test_voice", "test_text"],
            }, blocking=True)

        tts_calls = [c for c in service_calls if c["domain"] == "tts"]
        notify_calls = [c for c in service_calls if c["domain"] == "notify"]
        assert len(tts_calls) == 0
        assert len(notify_calls) >= 1


# ============================================================================
# Mute entity (per-channel absolute block)
# ============================================================================

MUTE_ENTITY = "switch.voice_mute"


@pytest.fixture
def mute_channels(hass, setup_integration):
    """Attach the mute entity to the voice channel and to a speaker channel."""
    conf = hass.data[DOMAIN][setup_integration.entry_id]["conf"]
    channels = conf[CONF_CHANNELS]
    channels["test_voice"][CONF_MUTE_ENTITY] = MUTE_ENTITY
    channels["test_speaker"] = {
        CONF_SERVICE: "notify.send_message",
        CONF_TARGET: "notify.echo_speak",
        CONF_IS_VOICE: False,
        CONF_DEFAULT_MEDIA_PLAYER: "",
        CONF_MUTE_ENTITY: MUTE_ENTITY,
    }
    yield channels
    channels["test_voice"].pop(CONF_MUTE_ENTITY, None)
    channels.pop("test_speaker", None)


def _voice_service_calls(service_calls):
    return [c for c in service_calls if c["domain"] == "tts"]


def _speaker_calls(service_calls):
    return [
        c for c in service_calls
        if c["domain"] == "notify" and c["service"] == "send_message"
    ]


class TestMuteEntity:
    @freeze_time("2026-06-17 10:00:00")
    async def test_voice_sent_when_mute_off(
        self, hass, _call_send, service_calls, mute_channels
    ):
        hass.states.async_set(MUTE_ENTITY, "off")
        await _call_send(message="Hola", targets=["test_voice", "test_speaker"])
        assert len(_voice_service_calls(service_calls)) == 1
        assert len(_speaker_calls(service_calls)) == 1

    @pytest.mark.parametrize("state", ["on", "unknown", "unavailable", None])
    @freeze_time("2026-06-17 10:00:00")
    async def test_voice_blocked_unless_mute_off(
        self, hass, _call_send, service_calls, mute_channels, state
    ):
        if state is not None:
            hass.states.async_set(MUTE_ENTITY, state)
        await _call_send(message="Hola", targets=["test_voice", "test_speaker"])
        assert _voice_service_calls(service_calls) == []
        assert _speaker_calls(service_calls) == []
        assert [c for c in service_calls if c["domain"] == "media_player"] == []

    @freeze_time("2026-06-17 02:00:00")  # inside DND
    async def test_priority_and_volume_do_not_override_mute(
        self, hass, _call_send, service_calls, mute_channels
    ):
        hass.states.async_set(MUTE_ENTITY, "on")
        await _call_send(
            message="Urgent",
            targets=["test_voice", "test_speaker"],
            priority=True,
            data={"volume": 0.8},
        )
        assert _voice_service_calls(service_calls) == []
        assert _speaker_calls(service_calls) == []

    @freeze_time("2026-06-17 10:00:00")
    async def test_mixed_call_sends_text_and_updates_last_message(
        self, hass, _call_send, service_calls, mute_channels
    ):
        last_msg_entity_id = "text.universal_notifier_last_message_sent"
        hass._mock_ent_reg.async_get_entity_id = MagicMock(
            side_effect=lambda domain, platform, uid: (
                last_msg_entity_id
                if uid == f"{DOMAIN}_test_entry_id_{ENTITY_LAST_MESSAGE}"
                else None
            )
        )
        hass.states.async_set(MUTE_ENTITY, "on")
        await _call_send(message="Mixt", targets=["test_voice", "test_text"])
        assert _voice_service_calls(service_calls) == []
        notify_calls = [c for c in service_calls if c["domain"] == "notify"]
        assert len(notify_calls) == 1
        assert "Mixt" in notify_calls[0]["data"]["message"]
        text_calls = [c for c in service_calls if c["domain"] == "text"]
        assert len(text_calls) == 1

    @freeze_time("2026-06-17 10:00:00")
    async def test_voice_only_blocked_does_not_update_last_message(
        self, hass, _call_send, service_calls, mute_channels
    ):
        last_msg_entity_id = "text.universal_notifier_last_message_sent"
        hass._mock_ent_reg.async_get_entity_id = MagicMock(
            side_effect=lambda domain, platform, uid: (
                last_msg_entity_id
                if uid == f"{DOMAIN}_test_entry_id_{ENTITY_LAST_MESSAGE}"
                else None
            )
        )
        hass.states.async_set(MUTE_ENTITY, "on")
        await _call_send(message="Només veu", targets=["test_voice", "test_speaker"])
        assert [c for c in service_calls if c["domain"] == "text"] == []

    @freeze_time("2026-06-17 10:00:00")
    async def test_mute_does_not_log_message_text(
        self, hass, _call_send, mute_channels, caplog
    ):
        hass.states.async_set(MUTE_ENTITY, "on")
        with caplog.at_level("DEBUG", logger="custom_components.universal_notifier"):
            await _call_send(message="secret-text-xyz", targets=["test_voice"])
        assert "test_voice" in caplog.text
        assert "secret-text-xyz" not in caplog.text

    async def test_queued_message_discarded_if_mute_toggled(
        self, hass, service_calls, mute_channels, setup_integration
    ):
        """A mute on→off cycle while queued must invalidate the message."""
        from datetime import datetime, timedelta, timezone

        queued_at = datetime(2026, 6, 17, 10, 0, tzinfo=timezone.utc)
        hass.states.async_set(MUTE_ENTITY, "off")
        hass.states.get(MUTE_ENTITY).last_changed = queued_at + timedelta(seconds=1)
        voice_queue = hass.data[DOMAIN][setup_integration.entry_id]["voice_queue"]
        with patch("asyncio.sleep", new_callable=AsyncMock):
            voice_queue.put_nowait({
                "domain": "tts",
                "service": "google_say",
                "payload": {"message": "x"},
                "text_content": "x",
                "physical_players": ["media_player.living_room"],
                "target_volume": 0.5,
                "alias": "test_voice",
                "mute_entity": MUTE_ENTITY,
                "queued_at": queued_at,
            })
            await voice_queue.join()
        assert service_calls == []

    async def test_queued_message_discarded_if_mute_on_at_dequeue(
        self, hass, service_calls, mute_channels, setup_integration
    ):
        from datetime import datetime, timezone

        hass.states.async_set(MUTE_ENTITY, "on")
        voice_queue = hass.data[DOMAIN][setup_integration.entry_id]["voice_queue"]
        with patch("asyncio.sleep", new_callable=AsyncMock):
            voice_queue.put_nowait({
                "domain": "tts",
                "service": "google_say",
                "payload": {"message": "x"},
                "text_content": "x",
                "physical_players": ["media_player.living_room"],
                "target_volume": 0.5,
                "alias": "test_voice",
                "mute_entity": MUTE_ENTITY,
                "queued_at": datetime(2026, 6, 17, 10, 0, tzinfo=timezone.utc),
            })
            await voice_queue.join()
        assert service_calls == []

    async def test_queued_message_played_if_mute_unchanged(
        self, hass, service_calls, mute_channels, setup_integration
    ):
        from datetime import datetime, timedelta, timezone

        queued_at = datetime(2026, 6, 17, 10, 0, tzinfo=timezone.utc)
        hass.states.async_set(MUTE_ENTITY, "off")
        hass.states.get(MUTE_ENTITY).last_changed = queued_at - timedelta(hours=1)
        voice_queue = hass.data[DOMAIN][setup_integration.entry_id]["voice_queue"]
        with patch("asyncio.sleep", new_callable=AsyncMock):
            voice_queue.put_nowait({
                "domain": "tts",
                "service": "google_say",
                "payload": {"message": "x"},
                "text_content": "x",
                "physical_players": [],
                "target_volume": 0.5,
                "alias": "test_voice",
                "mute_entity": MUTE_ENTITY,
                "queued_at": queued_at,
            })
            await voice_queue.join()
        assert len(_voice_service_calls(service_calls)) == 1


# ============================================================================
# Mute re-check at the delivery point (review #101)
# ============================================================================

LAST_MSG_ENTITY = "text.universal_notifier_last_message_sent"


def _enable_last_message(hass):
    hass._mock_ent_reg.async_get_entity_id = MagicMock(
        side_effect=lambda domain, platform, uid: (
            LAST_MSG_ENTITY
            if uid == f"{DOMAIN}_test_entry_id_{ENTITY_LAST_MESSAGE}"
            else None
        )
    )


def _mute_on_when_called(hass, domain, service):
    """Register a handler that turns the mute on when (domain, service) runs."""
    async def _handler(call):
        hass.states.async_set(MUTE_ENTITY, "on")

    hass.services.async_register(domain, service, _handler)


def _text_calls(service_calls):
    return [c for c in service_calls if c["domain"] == "text"]


class TestMuteAtDeliveryPoint:
    @freeze_time("2026-06-17 10:00:00")
    async def test_worker_rechecks_mute_after_volume_set(
        self, hass, _call_send, service_calls, mute_channels
    ):
        """Mute turned on while the worker sets the volume: no voice."""
        hass.states.async_set(MUTE_ENTITY, "off")
        _mute_on_when_called(hass, "media_player", "volume_set")
        await _call_send(message="Hola", targets=["test_voice"])
        assert _voice_service_calls(service_calls) == []

    @freeze_time("2026-06-17 10:00:00")
    async def test_mute_on_during_preparation_blocks_direct_delivery(
        self, hass, _call_send, service_calls, mute_channels
    ):
        """Mute turned on after the initial filter (during preparation)."""
        hass.states.async_set(MUTE_ENTITY, "off")

        def _flip(*args, **kwargs):
            hass.states.async_set(MUTE_ENTITY, "on")
            return False

        with patch(
            "custom_components.universal_notifier.is_mobile_app_target",
            side_effect=_flip,
        ):
            await _call_send(message="Hola", targets=["test_speaker"])
        assert _speaker_calls(service_calls) == []

    @freeze_time("2026-06-17 10:00:00")
    async def test_mute_cycle_during_preparation_blocks_direct_delivery(
        self, hass, _call_send, service_calls, mute_channels
    ):
        """on→off cycle after the initial filter still invalidates the message."""
        from datetime import datetime, timezone

        hass.states.async_set(MUTE_ENTITY, "off")

        def _cycle(*args, **kwargs):
            hass.states.async_set(MUTE_ENTITY, "off")
            hass.states.get(MUTE_ENTITY).last_changed = datetime(
                2999, 1, 1, tzinfo=timezone.utc
            )
            return False

        with patch(
            "custom_components.universal_notifier.is_mobile_app_target",
            side_effect=_cycle,
        ):
            await _call_send(message="Hola", targets=["test_speaker"])
        assert _speaker_calls(service_calls) == []

    @freeze_time("2026-06-17 10:00:00")
    async def test_mute_on_before_direct_execution_blocks_speaker(
        self, hass, _call_send, service_calls, mute_channels
    ):
        """An earlier direct call turns the mute on before the speaker runs."""
        hass.states.async_set(MUTE_ENTITY, "off")
        _mute_on_when_called(hass, "notify", "mobile_app")
        await _call_send(message="Hola", targets=["test_text", "test_speaker"])
        assert _speaker_calls(service_calls) == []

    @freeze_time("2026-06-17 10:00:00")
    async def test_unprotected_channels_unaffected_by_late_mute(
        self, hass, _call_send, service_calls, mute_channels
    ):
        hass.states.async_set(MUTE_ENTITY, "off")
        _mute_on_when_called(hass, "media_player", "volume_set")
        await _call_send(message="Hola", targets=["test_voice", "test_telegram"])
        assert _voice_service_calls(service_calls) == []
        tg = [c for c in service_calls if c["domain"] == "telegram_bot"]
        assert len(tg) == 1


class TestMuteLastMessage:
    @freeze_time("2026-06-17 10:00:00")
    async def test_late_discard_voice_only_does_not_update_last_message(
        self, hass, _call_send, service_calls, mute_channels
    ):
        _enable_last_message(hass)
        hass.states.async_set(MUTE_ENTITY, "off")
        _mute_on_when_called(hass, "media_player", "volume_set")
        await _call_send(message="Només veu", targets=["test_voice"])
        assert _voice_service_calls(service_calls) == []
        assert _text_calls(service_calls) == []

    @freeze_time("2026-06-17 10:00:00")
    async def test_late_discard_mixed_updates_last_message_once(
        self, hass, _call_send, service_calls, mute_channels
    ):
        _enable_last_message(hass)
        hass.states.async_set(MUTE_ENTITY, "off")
        _mute_on_when_called(hass, "media_player", "volume_set")
        await _call_send(message="Mixt", targets=["test_voice", "test_text"])
        assert _voice_service_calls(service_calls) == []
        notify_calls = [c for c in service_calls if c["domain"] == "notify"]
        assert len(notify_calls) == 1
        text_calls = _text_calls(service_calls)
        assert len(text_calls) == 1
        assert text_calls[0]["data"]["value"] == "Mixt"

    @freeze_time("2026-06-17 10:00:00")
    async def test_voice_only_delivered_updates_last_message(
        self, hass, _call_send, service_calls, mute_channels
    ):
        _enable_last_message(hass)
        hass.states.async_set(MUTE_ENTITY, "off")
        await _call_send(message="Veu", targets=["test_voice"])
        assert len(_voice_service_calls(service_calls)) == 1
        text_calls = _text_calls(service_calls)
        assert len(text_calls) == 1
        assert text_calls[0]["data"]["value"] == "Veu"

    @freeze_time("2026-06-17 10:00:00")
    async def test_voice_and_text_delivered_updates_last_message_once(
        self, hass, _call_send, service_calls, mute_channels
    ):
        _enable_last_message(hass)
        hass.states.async_set(MUTE_ENTITY, "off")
        await _call_send(message="Tot", targets=["test_voice", "test_text"])
        assert len(_voice_service_calls(service_calls)) == 1
        assert len(_text_calls(service_calls)) == 1

    @freeze_time("2026-06-17 10:00:00")
    async def test_late_direct_discard_only_does_not_update_last_message(
        self, hass, _call_send, service_calls, mute_channels
    ):
        _enable_last_message(hass)
        hass.states.async_set(MUTE_ENTITY, "off")

        def _flip(*args, **kwargs):
            hass.states.async_set(MUTE_ENTITY, "on")
            return False

        with patch(
            "custom_components.universal_notifier.is_mobile_app_target",
            side_effect=_flip,
        ):
            await _call_send(message="Hola", targets=["test_speaker"])
        assert _speaker_calls(service_calls) == []
        assert _text_calls(service_calls) == []

    @freeze_time("2026-06-17 10:00:00")
    async def test_unprotected_call_keeps_last_message_behaviour(
        self, hass, _call_send, service_calls
    ):
        """No mute entity configured: Last Message is written as before."""
        _enable_last_message(hass)
        await _call_send(message="Normal", targets=["test_text"])
        assert len(_text_calls(service_calls)) == 1


class TestMuteLogPrivacy:
    @freeze_time("2026-06-17 10:00:00")
    async def test_late_worker_discard_never_logs_text(
        self, hass, _call_send, service_calls, mute_channels, caplog
    ):
        hass.states.async_set(MUTE_ENTITY, "off")
        _mute_on_when_called(hass, "media_player", "volume_set")
        with caplog.at_level("DEBUG", logger="custom_components.universal_notifier"):
            await _call_send(
                message="secret-text-xyz",
                targets=["test_voice"],
                target_data={"test_voice": {"message": "secret-override-abc"}},
            )
        assert _voice_service_calls(service_calls) == []
        assert "test_voice" in caplog.text
        assert "secret-text-xyz" not in caplog.text
        assert "secret-override-abc" not in caplog.text

    @freeze_time("2026-06-17 10:00:00")
    async def test_late_direct_discard_never_logs_text(
        self, hass, _call_send, service_calls, mute_channels, caplog
    ):
        hass.states.async_set(MUTE_ENTITY, "off")

        def _flip(*args, **kwargs):
            hass.states.async_set(MUTE_ENTITY, "on")
            return False

        with (
            caplog.at_level("DEBUG", logger="custom_components.universal_notifier"),
            patch(
                "custom_components.universal_notifier.is_mobile_app_target",
                side_effect=_flip,
            ),
        ):
            await _call_send(message="secret-text-xyz", targets=["test_speaker"])
        assert _speaker_calls(service_calls) == []
        assert "test_speaker" in caplog.text
        assert "secret-text-xyz" not in caplog.text

    @freeze_time("2026-06-17 10:00:00")
    async def test_unprotected_channel_still_logs_debug_payload(
        self, hass, _call_send, mute_channels, caplog
    ):
        hass.states.async_set(MUTE_ENTITY, "off")
        with caplog.at_level("DEBUG", logger="custom_components.universal_notifier"):
            await _call_send(message="visible-text", targets=["test_text"])
        assert "visible-text" in caplog.text


# ============================================================================
# Channel type (routing of the target by channel_type)
# ============================================================================

SATELLITE = "assist_satellite.clock_assist_satellite"


@pytest.fixture
def typed_channels(hass, setup_integration):
    """Channels exercising auto-detected and explicit channel types."""
    conf = hass.data[DOMAIN][setup_integration.entry_id]["conf"]
    channels = conf[CONF_CHANNELS]
    channels["clock"] = {
        CONF_SERVICE: "assist_satellite.announce",
        CONF_TARGET: SATELLITE,
        CONF_IS_VOICE: True,
        CONF_DEFAULT_MEDIA_PLAYER: "",
    }
    channels["clock_explicit"] = {
        CONF_SERVICE: "script.clock_announce",
        CONF_CHANNEL_TYPE: "announce",
        CONF_TARGET: SATELLITE,
        CONF_IS_VOICE: True,
        CONF_DEFAULT_MEDIA_PLAYER: "",
    }
    channels["tts_as_generic"] = {
        CONF_SERVICE: "tts.google_say",
        CONF_CHANNEL_TYPE: "generic",
        CONF_TARGET: "media_player.living_room",
        CONF_IS_VOICE: True,
        CONF_DEFAULT_MEDIA_PLAYER: "",
    }
    yield channels
    for alias in ("clock", "clock_explicit", "tts_as_generic"):
        channels.pop(alias, None)


def _calls_for(service_calls, domain):
    return [c for c in service_calls if c["domain"] == domain]


class TestChannelType:
    @freeze_time("2026-06-17 10:00:00")
    async def test_announce_auto_uses_entity_id(
        self, hass, _call_send, service_calls, typed_channels
    ):
        """assist_satellite.announce is deduced as 'announce': entity_id, not target."""
        await _call_send(message="Hola", targets=["clock"])
        calls = _calls_for(service_calls, "assist_satellite")
        assert len(calls) == 1
        assert calls[0]["service"] == "announce"
        assert calls[0]["data"]["entity_id"] == [SATELLITE]
        assert "target" not in calls[0]["data"]
        assert "Hola" in calls[0]["data"]["message"]

    @freeze_time("2026-06-17 10:00:00")
    async def test_announce_does_not_touch_media_player_volume(
        self, hass, _call_send, service_calls, typed_channels
    ):
        """Phase 1: announce is queued as voice but has no physical players."""
        await _call_send(message="Hola", targets=["clock"])
        assert _calls_for(service_calls, "media_player") == []

    @freeze_time("2026-06-17 10:00:00")
    async def test_explicit_announce_on_custom_service(
        self, hass, _call_send, service_calls, typed_channels
    ):
        """An explicit channel_type overrides the domain-based deduction."""
        await _call_send(message="Hola", targets=["clock_explicit"])
        calls = _calls_for(service_calls, "script")
        assert len(calls) == 1
        assert calls[0]["data"]["entity_id"] == [SATELLITE]
        assert "target" not in calls[0]["data"]

    @freeze_time("2026-06-17 10:00:00")
    async def test_explicit_generic_overrides_tts_domain(
        self, hass, _call_send, service_calls, typed_channels
    ):
        """Explicit 'generic' on a tts service routes the target as 'target'."""
        await _call_send(message="Hola", targets=["tts_as_generic"])
        calls = _calls_for(service_calls, "tts")
        assert len(calls) == 1
        assert calls[0]["data"]["target"] == ["media_player.living_room"]
        assert "entity_id" not in calls[0]["data"]

    @freeze_time("2026-06-17 10:00:00")
    async def test_legacy_channels_unchanged(
        self, hass, _call_send, service_calls, typed_channels
    ):
        """Channels without channel_type keep their previous payload shape."""
        await _call_send(
            message="Hola", targets=["test_voice", "test_text", "test_telegram"]
        )
        tts = _calls_for(service_calls, "tts")
        assert len(tts) == 1
        assert tts[0]["data"]["entity_id"] == ["media_player.living_room"]
        assert "target" not in tts[0]["data"]
        notify = _calls_for(service_calls, "notify")
        assert len(notify) == 1
        telegram = _calls_for(service_calls, "telegram_bot")
        assert len(telegram) == 1
        assert telegram[0]["data"][CONF_CHAT_ID] == 123456789
