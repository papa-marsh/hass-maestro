from collections.abc import Callable
from enum import StrEnum, auto
from functools import wraps

from flask import Flask

from maestro.triggers._trigger_manager import TriggerManager
from maestro.triggers._types import (
    MaestroParams,
    TriggerDecorator,
    TriggerRegistryEntry,
    TriggerType,
)


class MaestroEvent(StrEnum):
    STARTUP = auto()
    SHUTDOWN = auto()


class MaestroTriggerManager(TriggerManager):
    trigger_type = TriggerType.MAESTRO

    @classmethod
    def fire_triggers(cls, event: MaestroEvent, app: Flask | None = None) -> None:
        """Execute registered Maestro event (eg. startup or shutdown) functions."""
        func_params = MaestroParams.FuncParams()
        registry = cls.get_registry(registry_union=True)
        funcs_to_execute = []

        for registry_entry in registry[cls.trigger_type].get(event, []):
            funcs_to_execute.append(registry_entry["func"])

        if event == MaestroEvent.SHUTDOWN and app is not None:
            cls.invoke_funcs_sync(funcs_to_execute, func_params, app)
        else:
            cls.invoke_funcs_threaded(funcs_to_execute, func_params)


def maestro_trigger(event: MaestroEvent) -> TriggerDecorator:
    """
    Decorator to register a function to fire upon a Maestro service event (eg. startup).

    Available function params:
        `None`
    """

    def decorator[**P, R](func: Callable[P, R]) -> Callable[P, R]:
        @wraps(func)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            return func(*args, **kwargs)

        trigger_args = MaestroParams.TriggerParams(event=event)
        registry_entry = TriggerRegistryEntry(
            func=wrapper,
            trigger_args=trigger_args,
            qual_name=TriggerManager._get_qual_name(func),
        )

        MaestroTriggerManager.register_function(
            trigger_type=TriggerType.MAESTRO,
            registry_key=event,
            registry_entry=registry_entry,
        )

        return wrapper

    return decorator
