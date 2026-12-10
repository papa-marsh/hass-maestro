"""
Tests for push notification payload construction.
"""

from typing import Any, cast

from maestro.domains._person import Person
from maestro.integrations._home_assistant.domain import Domain
from maestro.testing._maestro_test import MaestroTest
from maestro.utils._push import Notif, clear_notification

ICON_KEYS = {"icon_url", "notification_icon", "notification_icon_color", "color"}


def _data(notif: Notif) -> dict[str, Any]:
    return cast(dict[str, Any], notif.payload["data"])


def test_mdi_image_sets_icon_with_default_colors(mt: MaestroTest) -> None:
    data = _data(Notif(message="Done", title="Laundry", image=Notif.Image("mdi:washing-machine")))

    assert data["notification_icon"] == "mdi:washing-machine"
    assert data["notification_icon_color"] == "#FFFFFF"
    assert data["color"] == "#03A9F4"
    assert "icon_url" not in data


def test_mdi_image_custom_colors(mt: MaestroTest) -> None:
    image = Notif.Image("mdi:door-open", icon_color="#000000", icon_background_color="#E53935")
    data = _data(Notif(message="Open", title="Door", image=image))

    assert data["notification_icon_color"] == "#000000"
    assert data["color"] == "#E53935"


def test_url_image_sets_icon_url_only(mt: MaestroTest) -> None:
    data = _data(Notif(message="Hi", title="Test", image=Notif.Image("/local/icons/foo.png")))

    assert data["icon_url"] == "/local/icons/foo.png"
    assert not (ICON_KEYS - {"icon_url"}) & data.keys()


def test_no_image_omits_icon_fields(mt: MaestroTest) -> None:
    data = _data(Notif(message="Hi"))

    assert not ICON_KEYS & data.keys()


def test_clear_notification_sends_clear_message_with_tag(mt: MaestroTest) -> None:
    clear_notification("front_door", Person("person.john"))

    mt.assert_action_called(
        Domain.NOTIFY,
        "test_mock_notify_john",
        message="clear_notification",
        data={"tag": "front_door"},
    )


def test_notif_clear_uses_generated_tag(mt: MaestroTest) -> None:
    person = Person("person.john")
    notif = Notif(message="Hi")
    notif.send(person)
    notif.clear(person)

    assert _data(notif)["tag"] == notif.tag
    mt.assert_action_called(
        Domain.NOTIFY,
        "test_mock_notify_john",
        message="clear_notification",
        data={"tag": notif.tag},
    )
