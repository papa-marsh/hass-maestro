from abc import ABC, abstractmethod
from collections import defaultdict
from inspect import signature
from threading import Thread
from typing import Any, ClassVar, final

from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from flask import Flask

from maestro._config import get_config
from maestro.triggers._types import (
    TriggerFuncParamsT,
    TriggerFuncT,
    TriggerRegistryEntry,
    TriggerType,
)
from maestro.utils._internal import callable_name, test_mode_active
from maestro.utils._logging import get_process_id, log, set_process_id

RegistryKeyT = str | CronTrigger | DateTrigger
RegistryT = dict[TriggerType, defaultdict[RegistryKeyT, list[TriggerRegistryEntry]]]


def initialize_trigger_registry() -> RegistryT:
    """Build the trigger registry dictionary that will map triggers to functions."""
    return {trig_type: defaultdict(list) for trig_type in TriggerType}


class TriggerManager(ABC):
    trigger_type: TriggerType
    _registry: ClassVar[RegistryT] = initialize_trigger_registry()
    _test_registry: ClassVar[RegistryT]  # Temporary registry for testing if initialized

    @classmethod
    @final
    def get_registry(cls, registry_union: bool = False) -> RegistryT:
        """
        Return the test registry if one exists, otherwise the production registry.
        Setting `registry_union` will return a dictionary union of the two.
        """
        test_registry = getattr(cls, "_test_registry", {})
        if registry_union:
            return test_registry | cls._registry
        return test_registry or cls._registry

    @classmethod
    @final
    def register_function(
        cls,
        trigger_type: TriggerType,
        registry_key: RegistryKeyT,
        registry_entry: TriggerRegistryEntry,
    ) -> None:
        """Register a function to be called when the specified trigger fires."""
        registry_entries = cls.get_registry()[trigger_type][registry_key]
        for existing_entry in registry_entries:
            if registry_entry["qual_name"] == existing_entry["qual_name"]:
                log.info(
                    "Skipping duplicate trigger registration",
                    function_name=callable_name(registry_entry["func"]),
                    trigger_type=trigger_type,
                    registry_key=registry_key,
                )
                return

        registry_entries.append(registry_entry)
        log.info(
            "Registered trigger function",
            function_name=callable_name(registry_entry["func"]),
            trigger_type=trigger_type,
            registry_key=registry_key,
        )

    @staticmethod
    @final
    def _get_qual_name(func: TriggerFuncT) -> str:
        """Build the normalized, fully qualified name for a function"""
        module = func.__module__
        normalized_module = module.removeprefix(f"{get_config().scripts_dir.name}.")
        return f"{normalized_module}.{callable_name(func, qualified=True)}"

    @classmethod
    @abstractmethod
    def fire_triggers(cls, *args: Any, **kwargs: Any) -> None:
        """Execute registered functions for the given trigger. Should call `cls.invoke_funcs`"""
        raise NotImplementedError

    @classmethod
    @final
    def invoke_funcs_threaded(
        cls,
        funcs_to_execute: list[TriggerFuncT],
        func_params: TriggerFuncParamsT,
    ) -> None:
        """Execute a list of trigger functions in background threads."""
        from flask import current_app

        app: Flask = current_app._get_current_object()  # ty: ignore[missing-attribute]

        if test_mode_active():
            cls.invoke_funcs_sync(funcs_to_execute, func_params, app)
            return

        func_params_dict = dict(func_params)
        process_id = get_process_id()

        for func in funcs_to_execute:
            thread = Thread(
                target=cls._invoke_func_with_param_handling,
                args=(func, func_params_dict, app, process_id),
                daemon=True,
            )
            thread.start()
            log.info(
                "Thread created for triggered script",
                function_name=callable_name(func),
                trigger_type=cls.trigger_type,
                thread_name=thread.name,
            )

    @classmethod
    @final
    def invoke_funcs_sync(
        cls,
        funcs_to_execute: list[TriggerFuncT],
        func_params: TriggerFuncParamsT,
        app: Flask,
    ) -> None:
        """Execute a list of trigger functions synchronously (blocking)."""
        func_params_dict = dict(func_params)

        for func in funcs_to_execute:
            cls._invoke_func_with_param_handling(func, func_params_dict, app)
            log.info(
                "Executed triggered script synchronously",
                function_name=callable_name(func),
                trigger_type=cls.trigger_type,
            )

    @classmethod
    @final
    def _invoke_func_with_param_handling(
        cls,
        func: TriggerFuncT,
        func_params_dict: dict[str, Any],
        app: Flask,
        process_id: str | None = None,
    ) -> None:
        """
        Wrapper logic to handle a varied number of optional args passed to a decorated function.
        Each function is executed in its own thread for concurrent execution.

        Both of these examples are valid depending on whether or not the state change arg is needed:
            @state_change_trigger(): ...
            @state_change_trigger(state_change: StateChangeEvent): ...

        trigger_params is a typeddict to enumerate the available valid arguments.
        """
        if process_id is not None:
            set_process_id(process_id)

        try:
            execution_args = []
            for signature_param in signature(func).parameters:
                if signature_param not in func_params_dict:
                    log.error(
                        "Invalid argument for trigger decorated function",
                        trigger_type=cls.trigger_type,
                        function_name=callable_name(func),
                        arg=signature_param,
                    )
                    continue
                execution_args.append(func_params_dict[signature_param])

            if test_mode_active():
                func(*execution_args)
            else:
                with app.app_context():
                    func(*execution_args)

        except Exception:
            log.exception(
                "Error executing triggered function",
                module=func.__module__,
                function=callable_name(func),
            )
