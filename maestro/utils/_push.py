from dataclasses import dataclass
from enum import StrEnum, auto
from typing import TYPE_CHECKING, NotRequired, TypedDict
from uuid import uuid4

from maestro._config import get_config
from maestro.exceptions import NotifActionMappingError
from maestro.integrations._home_assistant.domain import Domain
from maestro.utils._logging import log

if TYPE_CHECKING:
    from maestro.domains._person import Person
    from maestro.integrations._home_assistant.types import NotifActionDataT


HOME_ASSISTANT_BLUE = "#03A9F4"
WHITE = "#FFFFFF"


class _UnsetType:
    """Sentinel for parameters whose defaults come from config at call time"""


_UNSET = _UnsetType()


class Notif:
    """
    Comprehensive push notification class.
    Setting sound="passive" will send silently without waking screen.
    `url` must be a full web URL (https://example.com) or a lovelace view.
    `action_data` is included in the event payload when HASS
    receives an actionable notification's response.
    """

    class Priority(StrEnum):
        PASSIVE = auto()
        ACTIVE = auto()
        TIME_SENSITIVE = "time-sensitive"
        CRITICAL = auto()

    @dataclass(frozen=True)
    class Image:
        """
        Use for custom notification images. Supports MDI icon paths by default.
        The source must be an MDI icon ID, a relative path, or a publicly accessible URL.
        Valid URL examples:
            - `mdi:washing-machine`
            - `/local/icons/foo.png`
            - `https://github.com/home-assistant/brands/blob/master/core_integrations/_homeassistant/icon.png?raw=true`
        Colors are hex strings and only apply to MDI icons.
        ref: https://companion.home-assistant.io/docs/notifications/notifications-basic/#notification-icon
        """

        source: str
        icon_color: str = WHITE
        icon_background_color: str = HOME_ASSISTANT_BLUE

        def payload_data(self) -> dict[str, str]:
            if not self.source.startswith("mdi:"):
                return {"icon_url": self.source}
            return {
                "notification_icon": self.source,
                "notification_icon_color": self.icon_color,
                "color": self.icon_background_color,
            }

    class Action(TypedDict):
        """
        Represents a single Action of an actionable notifiction.
        `action` is the action's unique identifier. `title` is what's shown on the button itself.
        Set behavior="textInput" to allow a text input response after pressing the button.
        `uri` can be used to bring user to a specific url or HA tab.
        """

        action: str
        title: str
        authenticationRequired: bool
        destructive: bool
        uri: NotRequired[str]
        behavior: NotRequired[str]

    def __init__(
        self,
        message: str,
        title: str = "",
        priority: Priority = Priority.ACTIVE,
        group: str | None = None,
        tag: str | None = None,
        sound: str | None | _UnsetType = _UNSET,
        url: str | _UnsetType = _UNSET,
        actions: list[Action] = [],
        action_data: NotifActionDataT = None,
        image: Image | None = None,
    ) -> None:
        if isinstance(sound, _UnsetType):
            sound = get_config().default_notif_sound
        if isinstance(url, _UnsetType):
            url = get_config().default_notif_url
        if tag and not group:
            group = tag
        self.payload = {
            "message": message,
            "title": title,
            "data": {
                "actions": actions or None,
                "action_data": action_data,
                "group": group or str(uuid4()),
                "tag": tag or str(uuid4()),
                "url": url,
                "push": {
                    "sound": "none" if sound is None else sound,
                    "interruption-level": priority,
                },
                **(image.payload_data() if image else {}),
            },
        }

    def send(self, *targets: Person) -> None:
        for target in targets:
            log.info(
                "Sending notification",
                title=self.payload["title"],
                message=self.payload["message"],
                target=target.id,
            )
            if not target.notify_action_name:
                raise NotifActionMappingError(f"Couldn't map {target.id} to an action. Check .env")

            target.state_manager.hass_client.perform_action(
                domain=Domain.NOTIFY,
                action=target.notify_action_name,
                entity_id=None,
                response_expected=False,
                **self.payload,
            )

    @classmethod
    def build_action(
        cls,
        name: str,
        title: str,
        destructive: bool = False,
        uri: str | None = None,
        input: bool = False,
        require_auth: bool = False,
    ) -> Action:
        """Helper function to create a NotifAction with clean defaults"""
        action = cls.Action(
            action=name,
            title=title,
            authenticationRequired=require_auth,
            destructive=destructive,
        )
        if uri:
            action["uri"] = uri
        if input:
            action["behavior"] = "textInput"

        return action
