"""Server-local recurring upgrade windows with unambiguous UTC handover bounds."""
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


@dataclass(frozen=True)
class NightWindow:
    zone: str
    start_minute: int
    end_minute: int

    def bounds(self, now: float) -> tuple[int, int]:
        if (not isinstance(self.zone, str) or not self.zone or
                not all(type(m) is int and 0 <= m < 1440 for m in (self.start_minute, self.end_minute))
                or self.start_minute == self.end_minute):
            raise ValueError("window")
        try:
            clock = ZoneInfo(self.zone)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("window") from exc
        day = datetime.fromtimestamp(now, clock).date()

        def endpoint(date, minutes, end):
            wall = datetime.combine(date, time(*divmod(minutes, 60)))
            # Skip a nonexistent wall time. For repeated times prefer the shorter window.
            choices = {int(wall.replace(tzinfo=clock, fold=f).timestamp()) for f in (0, 1)}
            valid = [t for t in choices if datetime.fromtimestamp(t, clock).replace(tzinfo=None) == wall]
            if valid:
                return min(valid) if end else max(valid)
            return None

        overnight = self.start_minute > self.end_minute
        for delta in range(-1, 8):
            date = day + timedelta(days=delta)
            start = endpoint(date, self.start_minute, False)
            stop = endpoint(date + timedelta(days=int(overnight)), self.end_minute, True)
            if start is not None and stop is not None and start < stop and now < stop and stop - start < 86400:
                return start, stop
        raise ValueError("window")
