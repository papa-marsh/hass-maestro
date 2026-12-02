from typing import Any

from maestro.domains._entity import Entity
from maestro.integrations._home_assistant.domain import Domain


class Light(Entity):
    domain = Domain.LIGHT
    allow_set_state = False

    def turn_on(
        self,
        rgb_color: tuple[int, int, int] | None = None,
        temperature: int | None = None,
        brightness_percent: int | None = None,
        transition_seconds: int | None = None,
    ) -> None:
        params: dict[str, Any] = {
            "rgb_color": rgb_color,
            "color_temp_kelvin": temperature,
            "brightness_pct": brightness_percent,
            "transition": transition_seconds,
        }
        self.perform_action("turn_on", **{k: v for k, v in params.items() if v is not None})

    def turn_off(self, transition_seconds: int = 0) -> None:
        self.perform_action("turn_off", transition=transition_seconds)

    def toggle(self) -> None:
        self.perform_action("toggle")
