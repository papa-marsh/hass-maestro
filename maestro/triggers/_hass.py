from collections.abc import Callable
from enum import StrEnum, auto
from functools import wraps

from maestro.triggers._trigger_manager import TriggerManager
from maestro.triggers._types import (
    HassParams,
    TriggerDecorator,
    TriggerRegistryEntry,
    TriggerType,
)


class HassEvent(StrEnum):
    STARTUP = auto()


class HassTriggerManager(TriggerManager):
    trigger_type = TriggerType.HASS

    @classmethod
    def fire_triggers(cls, event: HassEvent) -> None:
        """Execute registered Home Assistant event (eg. startup) functions."""
        func_params = HassParams.FuncParams()
        registry = cls.get_registry(registry_union=True)
        funcs_to_execute = []

        for registry_entry in registry[cls.trigger_type].get(event, []):
            funcs_to_execute.append(registry_entry["func"])

        cls.invoke_funcs_threaded(funcs_to_execute, func_params)


def hass_trigger(event: HassEvent) -> TriggerDecorator:
    """
    Decorator to register a function to fire upon a Home Assistant service event (eg. startup).

    Available function params:
        `None`
    """

    def decorator[**P, R](func: Callable[P, R]) -> Callable[P, R]:
        @wraps(func)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            return func(*args, **kwargs)

        trigger_args = HassParams.TriggerParams(event=event)
        registry_entry = TriggerRegistryEntry(
            func=wrapper,
            trigger_args=trigger_args,
            qual_name=TriggerManager._get_qual_name(func),
        )

        HassTriggerManager.register_function(
            trigger_type=TriggerType.HASS,
            registry_key=event,
            registry_entry=registry_entry,
        )

        return wrapper

    return decorator
