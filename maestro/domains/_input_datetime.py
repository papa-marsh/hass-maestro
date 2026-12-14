from datetime import date, datetime, time

from maestro.domains._entity import Entity
from maestro.integrations._home_assistant.domain import Domain


class InputDatetime(Entity):
    domain = Domain.INPUT_DATETIME

    def set_datetime(self, value: datetime) -> None:
        """Set the datetime value"""
        self.perform_action("set_datetime", datetime=value.isoformat())

    def set_date(self, value: date) -> None:
        """Set the date value"""
        self.perform_action("set_datetime", date=value.isoformat())

    def set_time(self, value: time) -> None:
        """Set the time value"""
        self.perform_action("set_datetime", time=value.strftime("%H:%M:%S"))

    def set_timestamp(self, value: int) -> None:
        """Set the value from a Unix timestamp"""
        self.perform_action("set_datetime", timestamp=value)
