from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable

from pluto.activity.collector import ActivityCollector, ActivityEvent, is_end_action, is_start_action
from pluto.core.errors import ValidationError

_SYSTEM_PROCESSES = {
    "bluetoothd",
    "cfprefsd",
    "configd",
    "coreaudiod",
    "cupsd",
    "distnoted",
    "kernel_task",
    "launchd",
    "launchservicesd",
    "loginwindow",
    "locationd",
    "mDNSResponder",
    "mdworker_shared",
    "softwareupdated",
    "notifyd",
    "nfcd",
    "powerd",
    "shipit",
    "reportcrash",
    "storeagent",
    "studentd",
    "WindowServer",
    "DictationIM",
}
_SYSTEM_PREFIXES = ("com.apple.",)
_FOCUS_KEYWORDS = (
    "code",
    "visual studio code",
    "xcode",
    "terminal",
    "iterm",
    "warp",
    "pycharm",
    "intellij",
    "sublime text",
    "vim",
    "emacs",
)
_DISTRACTION_KEYWORDS = (
    "chrome",
    "safari",
    "firefox",
    "youtube",
    "discord",
    "tiktok",
    "instagram",
    "reddit",
)
_WAKE_DOMAINS = {"Wake", "DarkWake"}
_SLEEP_DOMAINS = {"Sleep", "Shutdown", "Standby"}


@dataclass(slots=True)
class ActivityInterval:
    start: datetime
    end: datetime
    label: str
    source: str

    @property
    def duration_seconds(self) -> float:
        return max(0.0, (self.end - self.start).total_seconds())


class ActivityAnalyzer:
    def __init__(self, collector: ActivityCollector | None = None) -> None:
        self.collector = collector or ActivityCollector()

    def yesterday(self) -> dict[str, Any]:
        local_now = datetime.now().astimezone()
        start_date = local_now.date() - timedelta(days=1)
        return self._summarize_day(start_date)

    def week(self) -> dict[str, Any]:
        local_now = datetime.now().astimezone()
        start_date = local_now.date() - timedelta(days=6)
        return self._summarize_week(start_date, local_now.date())

    def insights(self) -> dict[str, Any]:
        week = self.week()
        app_usage = week.get("app_usage", [])
        peak_hours = week.get("peak_hours", [])
        focus_seconds = float(week.get("focus_seconds") or 0.0)
        distraction_seconds = float(week.get("distraction_seconds") or 0.0)

        most_productive = None
        if isinstance(peak_hours, list) and peak_hours:
            first_peak = peak_hours[0]
            if isinstance(first_peak, dict):
                most_productive = first_peak.get("range")

        biggest_distraction = None
        distraction_duration = None
        if isinstance(app_usage, list):
            distraction_apps = [item for item in app_usage if isinstance(item, dict) and item.get("category") == "distraction"]
            if distraction_apps:
                top = distraction_apps[0]
                biggest_distraction = top.get("name")
                distraction_duration = top.get("duration")
            elif app_usage:
                top = app_usage[0]
                biggest_distraction = top.get("name")
                distraction_duration = top.get("duration")

        deep_work_avg = _format_duration_hours(focus_seconds / 7 if focus_seconds else 0.0)
        payload = {
            "period": "insights",
            "source": "pmset",
            "most_productive": most_productive or "unknown",
            "biggest_distraction": biggest_distraction or "unknown",
            "biggest_distraction_time": distraction_duration or "0m",
            "deep_work_avg": deep_work_avg,
            "focus_time": _format_duration(focus_seconds),
            "distraction_time": _format_duration(distraction_seconds),
            "app_usage": app_usage[:5] if isinstance(app_usage, list) else [],
            "peak_hours": peak_hours[:3] if isinstance(peak_hours, list) else [],
        }
        return payload

    def _summarize_day(self, day: date) -> dict[str, Any]:
        local_now = datetime.now().astimezone()
        tz = local_now.tzinfo or timezone.utc
        start = datetime.combine(day, time.min, tzinfo=tz)
        end = start + timedelta(days=1)
        events = self._collect_events()
        return self._summarize_window(events, start, end, period="yesterday", label=day.strftime("%A"))

    def _summarize_week(self, start_day: date, end_day: date) -> dict[str, Any]:
        local_now = datetime.now().astimezone()
        tz = local_now.tzinfo or timezone.utc
        events = self._collect_events()
        days: list[dict[str, Any]] = []
        total_active_seconds = 0.0
        total_idle_seconds = 0.0
        all_app_usage: dict[str, dict[str, Any]] = {}
        focus_seconds = 0.0
        distraction_seconds = 0.0
        hourly_buckets: dict[int, float] = defaultdict(float)

        current_day = start_day
        while current_day <= end_day:
            start = datetime.combine(current_day, time.min, tzinfo=tz)
            end = start + timedelta(days=1)
            day_summary = self._summarize_window(events, start, end, period="week", label=current_day.strftime("%a"))
            days.append(
                {
                    "day": current_day.strftime("%a"),
                    "date": current_day.isoformat(),
                    "active_seconds": day_summary["active_seconds"],
                    "active_time": day_summary["active_time"],
                    "idle_seconds": day_summary["idle_seconds"],
                    "idle_time": day_summary["idle_time"],
                }
            )
            total_active_seconds += float(day_summary["active_seconds"] or 0.0)
            total_idle_seconds += float(day_summary["idle_seconds"] or 0.0)
            focus_seconds += float(day_summary["focus_seconds"] or 0.0)
            distraction_seconds += float(day_summary["distraction_seconds"] or 0.0)
            for hour, seconds in day_summary.get("hourly_buckets", {}).items():
                hourly_buckets[int(hour)] += float(seconds)
            for item in day_summary.get("app_usage", []):
                if not isinstance(item, dict):
                    continue
                name = item.get("name")
                if not isinstance(name, str):
                    continue
                existing = all_app_usage.get(name)
                if existing is None:
                    all_app_usage[name] = dict(item)
                else:
                    existing_seconds = float(existing.get("seconds") or 0.0) + float(item.get("seconds") or 0.0)
                    existing["seconds"] = existing_seconds
                    existing["duration"] = _format_duration(existing_seconds)
            current_day += timedelta(days=1)

        app_usage = sorted(
            all_app_usage.values(),
            key=lambda item: (
                -float(item.get("seconds") or 0.0),
                str(item.get("name") or ""),
            ),
        )[:5]
        peak_hours = _rank_peak_hours(hourly_buckets)
        total_days = len(days) or 1
        return {
            "period": "week",
            "source": "pmset",
            "start_date": start_day.isoformat(),
            "end_date": end_day.isoformat(),
            "days": days,
            "active_seconds": total_active_seconds,
            "active_time": _format_duration(total_active_seconds, compact_hours=True),
            "idle_seconds": total_idle_seconds,
            "idle_time": _format_duration(total_idle_seconds),
            "total_active_seconds": total_active_seconds,
            "total_active_time": _format_duration(total_active_seconds, compact_hours=True),
            "avg_active_seconds": total_active_seconds / total_days,
            "avg_active_time": _format_duration(total_active_seconds / total_days),
            "total_idle_seconds": total_idle_seconds,
            "total_idle_time": _format_duration(total_idle_seconds),
            "app_usage": app_usage,
            "focus_seconds": focus_seconds,
            "focus_time": _format_duration(focus_seconds),
            "focus_time_per_day": _format_duration(focus_seconds / total_days),
            "distraction_seconds": distraction_seconds,
            "distraction_time": _format_duration(distraction_seconds),
            "distraction_time_per_day": _format_duration(distraction_seconds / total_days),
            "peak_hours": peak_hours[:3],
        }

    def _summarize_window(
        self,
        events: list[ActivityEvent],
        start: datetime,
        end: datetime,
        *,
        period: str,
        label: str,
    ) -> dict[str, Any]:
        active_intervals = _pair_assertion_intervals(events, assertion_name="UserIsActive")
        app_intervals = _pair_assertion_intervals(
            events,
            assertion_filter=lambda event: _is_user_app(event.process) and event.assertion != "UserIsActive",
        )
        awake_intervals = _build_awake_intervals(events, start, end)

        active_seconds = _overlap_seconds(active_intervals, start, end)
        awake_seconds = _overlap_seconds(awake_intervals, start, end)
        if awake_seconds <= 0.0 and active_intervals:
            awake_seconds = max(
                0.0,
                (min(end, active_intervals[-1].end) - max(start, active_intervals[0].start)).total_seconds(),
            )
        idle_seconds = max(0.0, awake_seconds - active_seconds)

        day_app_usage = _aggregate_app_usage(app_intervals, start, end)
        distraction_seconds = sum(item["seconds"] for item in day_app_usage if item["category"] == "distraction")
        focus_seconds = max(0.0, active_seconds - distraction_seconds)
        hourly_buckets = _hourly_buckets(active_intervals, start, end)
        peak_hours = _rank_peak_hours(hourly_buckets)

        return {
            "period": period,
            "label": label,
            "start": start.isoformat(),
            "end": end.isoformat(),
            "active_seconds": active_seconds,
            "active_time": _format_duration(active_seconds),
            "idle_seconds": idle_seconds,
            "idle_time": _format_duration(idle_seconds),
            "awake_seconds": awake_seconds,
            "awake_time": _format_duration(awake_seconds),
            "app_usage": day_app_usage[:5],
            "focus_seconds": focus_seconds,
            "focus_time": _format_duration(focus_seconds),
            "distraction_seconds": distraction_seconds,
            "distraction_time": _format_duration(distraction_seconds),
            "peak_hours": peak_hours[:3],
            "hourly_buckets": hourly_buckets,
        }

    def _collect_events(self) -> list[ActivityEvent]:
        try:
            return self.collector.collect(lookback_days=8)
        except ValidationError:
            return []


def _pair_assertion_intervals(
    events: list[ActivityEvent],
    *,
    assertion_name: str | None = None,
    assertion_filter: Callable[[ActivityEvent], bool] | None = None,
) -> list[ActivityInterval]:
    open_events: dict[str, ActivityEvent] = {}
    intervals: list[ActivityInterval] = []
    for event in events:
        if event.domain != "Assertions" or event.identifier is None:
            continue
        if not is_start_action(event.action) and not is_end_action(event.action):
            continue
        if assertion_name is not None and event.assertion != assertion_name:
            continue
        if assertion_filter is not None and not assertion_filter(event):
            continue
        if is_start_action(event.action):
            open_events.setdefault(event.identifier, event)
            continue
        start_event = open_events.pop(event.identifier, None)
        if start_event is None:
            continue
        start = start_event.timestamp
        end = event.timestamp
        if end <= start:
            continue
        label = start_event.process or "unknown"
        intervals.append(
            ActivityInterval(
                start=start,
                end=end,
                label=label,
                source=start_event.assertion or "unknown",
            )
        )
    intervals.sort(key=lambda item: item.start)
    return intervals


def _build_awake_intervals(events: list[ActivityEvent], start: datetime, end: datetime) -> list[ActivityInterval]:
    intervals: list[ActivityInterval] = []
    awake_start: datetime | None = None
    for event in events:
        if event.timestamp < start - timedelta(days=1):
            continue
        if event.domain in _WAKE_DOMAINS:
            if awake_start is None:
                awake_start = max(event.timestamp, start)
            continue
        if event.domain in _SLEEP_DOMAINS and awake_start is not None:
            interval_end = min(event.timestamp, end)
            if interval_end > awake_start:
                intervals.append(ActivityInterval(awake_start, interval_end, "awake", event.domain))
            awake_start = None
    if awake_start is not None:
        intervals.append(ActivityInterval(awake_start, end, "awake", "open"))
    if not intervals:
        active_intervals = _pair_assertion_intervals(events, assertion_name="UserIsActive")
        if active_intervals:
            intervals.append(ActivityInterval(active_intervals[0].start, active_intervals[-1].end, "awake", "fallback"))
    return intervals


def _aggregate_app_usage(
    intervals: list[ActivityInterval],
    start: datetime,
    end: datetime,
) -> list[dict[str, Any]]:
    usage: dict[str, dict[str, Any]] = {}
    for interval in intervals:
        seconds = _overlap_interval_seconds(interval.start, interval.end, start, end)
        if seconds <= 0:
            continue
        name = _normalize_app_name(interval.label)
        item = usage.setdefault(
            name,
            {
                "name": name,
                "seconds": 0.0,
                "duration": "0m",
                "category": _classify_app(name),
            },
        )
        item["seconds"] += seconds
        item["duration"] = _format_duration(item["seconds"])
    ordered = sorted(
        usage.values(),
        key=lambda item: (
            -float(item.get("seconds") or 0.0),
            str(item.get("name") or ""),
        ),
    )
    return ordered


def _hourly_buckets(intervals: list[ActivityInterval], start: datetime, end: datetime) -> dict[int, float]:
    buckets: dict[int, float] = defaultdict(float)
    for interval in intervals:
        current = max(interval.start, start)
        final = min(interval.end, end)
        while current < final:
            next_hour = (current.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1))
            chunk_end = min(next_hour, final)
            buckets[current.hour] += max(0.0, (chunk_end - current).total_seconds())
            current = chunk_end
    return dict(sorted(buckets.items()))


def _rank_peak_hours(hourly_buckets: dict[int, float]) -> list[dict[str, Any]]:
    ordered = sorted(hourly_buckets.items(), key=lambda item: (-item[1], item[0]))
    peaks: list[dict[str, Any]] = []
    for hour, seconds in ordered[:3]:
        peaks.append(
            {
                "hour": hour,
                "label": _format_hour(hour),
                "seconds": seconds,
                "duration": _format_duration(seconds),
                "range": _format_hour_range(hour, hour + 2),
            }
        )
    return peaks


def _overlap_seconds(intervals: list[ActivityInterval], start: datetime, end: datetime) -> float:
    return sum(_overlap_interval_seconds(interval.start, interval.end, start, end) for interval in intervals)


def _overlap_interval_seconds(start_a: datetime, end_a: datetime, start_b: datetime, end_b: datetime) -> float:
    start = max(start_a, start_b)
    end = min(end_a, end_b)
    if end <= start:
        return 0.0
    return (end - start).total_seconds()


def _format_duration(seconds: float, *, compact_hours: bool = False) -> str:
    total_minutes = max(0, int(round(seconds / 60.0)))
    hours, minutes = divmod(total_minutes, 60)
    if compact_hours and minutes == 0:
        return f"{hours}h"
    if hours and minutes:
        return f"{hours}h {minutes:02d}m"
    if hours:
        return f"{hours}h"
    return f"{minutes}m"


def _format_duration_hours(seconds: float) -> str:
    if seconds <= 0:
        return "0.0h/day"
    return f"{seconds / 3600:.1f}h/day"


def _format_hour(hour: int) -> str:
    normalized = hour % 24
    suffix = "am" if normalized < 12 else "pm"
    display = normalized % 12
    if display == 0:
        display = 12
    return f"{display}{suffix}"


def _format_hour_range(start_hour: int, end_hour: int) -> str:
    return f"{_format_hour(start_hour)}–{_format_hour(end_hour)}"


def _normalize_app_name(name: str) -> str:
    lowered = name.lower().strip()
    if "visual studio code" in lowered or lowered == "code":
        return "VS Code"
    if "google chrome" in lowered or lowered == "chrome":
        return "Chrome"
    if "safari" in lowered:
        return "Safari"
    if "youtube" in lowered:
        return "YouTube"
    if "terminal" in lowered:
        return "Terminal"
    if "iterm" in lowered:
        return "iTerm"
    return name.strip()


def _is_user_app(name: str | None) -> bool:
    if not isinstance(name, str) or not name.strip():
        return False
    lowered = name.strip().lower()
    if lowered in {item.lower() for item in _SYSTEM_PROCESSES}:
        return False
    if lowered.startswith(_SYSTEM_PREFIXES):
        return False
    return True


def _classify_app(name: str) -> str:
    lowered = name.lower()
    if any(keyword in lowered for keyword in _FOCUS_KEYWORDS):
        return "focus"
    if any(keyword in lowered for keyword in _DISTRACTION_KEYWORDS):
        return "distraction"
    return "other"
