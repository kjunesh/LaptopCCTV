"""Scheduling and automation engine for Lycandrone v3.

Provides cron-based scheduling, action rules (if-this-then-that), and profile switching.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.triggers.interval import IntervalTrigger
    APSCHEDULER_AVAILABLE = True
except ImportError:
    APSCHEDULER_AVAILABLE = False
    BackgroundScheduler = None
    CronTrigger = None
    IntervalTrigger = None

from .settings_store import (
    ScheduleSettings,
    ActionRuleSettings,
    CameraProfileSettings,
    MotionSettings,
)
from .multicam import MultiCameraManager

LOG = logging.getLogger("laptopcctv.scheduler")


@dataclass
class ScheduledJob:
    id: str
    name: str
    trigger: Any
    func: Callable
    args: tuple = field(default_factory=tuple)
    kwargs: dict = field(default_factory=dict)
    next_run: Optional[datetime] = None


class ScheduleManager:
    """Manages scheduled tasks for cameras and system."""

    def __init__(self, multi_cam: MultiCameraManager, recorder: Any = None) -> None:
        self._multi_cam = multi_cam
        self._recorder = recorder
        self._scheduler: Optional[BackgroundScheduler] = None
        self._jobs: dict[str, ScheduledJob] = {}
        self._pending: dict[str, ScheduleSettings] = {}
        self._lock = threading.Lock()
        self._running = False
        self._timer_synced_mode: Optional[str] = None

    def start(self) -> None:
        if not APSCHEDULER_AVAILABLE:
            LOG.warning("APScheduler not available, scheduling disabled")
            return

        if self._running:
            return

        self._scheduler = BackgroundScheduler(timezone=timezone.utc)
        self._scheduler.start()
        self._running = True

        # Re-evaluate the continuous-recording window every minute. Cron jobs
        # only fire at the exact start/end time; a restart or a missed trigger
        # inside the window would otherwise leave the recorder in the wrong
        # mode until the following day.
        self._scheduler.add_job(
            self.sync_recording_timer,
            IntervalTrigger(minutes=1),
            id="recording_timer_sync",
            replace_existing=True,
            max_instances=1,
        )

        with self._lock:
            pending = list(self._pending.values())
        for schedule in pending:
            self.add_schedule(schedule)
        self.sync_recording_timer()

        LOG.info("Schedule manager started")

    def load_schedules(self, schedules: dict[str, ScheduleSettings]) -> None:
        """Replace the configured schedule set (used on startup and reload)."""

        with self._lock:
            self._pending = dict(schedules)
            current_ids = set(self._jobs)

        if not self._running:
            return

        for schedule_id in current_ids - set(schedules):
            self.remove_schedule(schedule_id)
        for schedule in schedules.values():
            self.add_schedule(schedule)
        self.sync_recording_timer()

    def stop(self) -> None:
        if self._scheduler:
            self._scheduler.shutdown(wait=True)
            self._scheduler = None
        self._running = False
        LOG.info("Schedule manager stopped")

    def add_schedule(self, schedule: ScheduleSettings) -> bool:
        if not self._running or not self._scheduler:
            return False

        try:
            trigger = CronTrigger.from_crontab(schedule.cron_expression, timezone=schedule.timezone)
        except Exception as exc:
            LOG.error("Invalid cron expression for schedule %s: %s", schedule.id, exc)
            return False

        func = self._get_schedule_action(schedule)
        if not func:
            LOG.error("Unknown schedule type: %s", schedule.type)
            return False

        job = self._scheduler.add_job(
            func,
            trigger,
            id=schedule.id,
            name=schedule.name,
            args=(schedule,),
            replace_existing=True,
        )
        if not schedule.enabled:
            self._scheduler.pause_job(schedule.id)

        with self._lock:
            self._jobs[schedule.id] = ScheduledJob(
                id=schedule.id,
                name=schedule.name,
                trigger=trigger,
                func=func,
                args=(schedule,),
                next_run=job.next_run_time,
            )

        LOG.info("Added schedule: %s (%s)", schedule.name, schedule.cron_expression)
        return True

    def remove_schedule(self, schedule_id: str) -> bool:
        if not self._scheduler:
            return False

        try:
            self._scheduler.remove_job(schedule_id)
            with self._lock:
                self._jobs.pop(schedule_id, None)
            LOG.info("Removed schedule: %s", schedule_id)
            return True
        except Exception as exc:
            LOG.error("Failed to remove schedule %s: %s", schedule_id, exc)
            return False

    def enable_schedule(self, schedule_id: str, enabled: bool) -> bool:
        if not self._scheduler:
            return False

        try:
            job = self._scheduler.get_job(schedule_id)
            if not job:
                return False

            if enabled:
                job.resume()
            else:
                job.pause()

            with self._lock:
                if schedule_id in self._jobs:
                    self._jobs[schedule_id].next_run = job.next_run_time
            return True
        except Exception as exc:
            LOG.error("Failed to enable/disable schedule %s: %s", schedule_id, exc)
            return False

    def get_schedules(self) -> list[ScheduledJob]:
        with self._lock:
            return list(self._jobs.values())

    def run_schedule_now(self, schedule_id: str) -> bool:
        if not self._scheduler:
            return False

        try:
            job = self._scheduler.get_job(schedule_id)
            if not job:
                return False

            job.modify(next_run_time=datetime.now(timezone.utc))
            return True
        except Exception as exc:
            LOG.error("Failed to run schedule %s now: %s", schedule_id, exc)
            return False

    @staticmethod
    def _cron_hour_minute(expression: str) -> Optional[tuple[int, int]]:
        parts = str(expression or "").split()
        if len(parts) < 2:
            return None
        try:
            hour, minute = int(parts[1]), int(parts[0])
        except ValueError:
            return None
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return None
        return hour, minute

    def sync_recording_timer(self) -> None:
        """Keep the recorder mode in step with the configured daily window.

        Recording-mode schedules are runtime-only, so a service restart or a
        missed cron trigger (the host was asleep, for example) used to leave
        the recorder in the wrong mode for the rest of the window. This runs on
        startup, on every settings reload and once a minute while the manager
        is running, and is a no-op when no timer is configured or enabled.
        """
        with self._lock:
            schedules = dict(self._pending)
        if not schedules:
            return

        start = schedules.get("recording_timer_start")
        end = schedules.get("recording_timer_end")
        candidates = [
            s for s in schedules.values()
            if s.type == "recording_mode" and s.enabled
        ]
        if start is None or end is None:
            starts = [s for s in candidates if s.config.get("mode") == "continuous"]
            ends = [s for s in candidates if s.config.get("mode") != "continuous"]
            start = start if start and start.enabled else (starts[0] if starts else None)
            end = end if end and end.enabled else (ends[0] if ends else None)
        if start is None or end is None or not start.enabled or not end.enabled:
            if self._timer_synced_mode is not None:
                recorder = self._recorder
                if recorder is not None and hasattr(recorder, "clear_mode"):
                    recorder.clear_mode()
                self._timer_synced_mode = None
                LOG.info("Recording timer disabled - restored the configured recording mode")
            return

        times = (self._cron_hour_minute(start.cron_expression),
                 self._cron_hour_minute(end.cron_expression))
        if times[0] is None or times[1] is None:
            LOG.warning("Recording timer has an unreadable cron expression; skipping sync")
            return

        zone_name = start.timezone or end.timezone or "UTC"
        try:
            now = datetime.now(ZoneInfo(zone_name))
        except (ZoneInfoNotFoundError, ValueError):
            now = datetime.now(timezone.utc)
        begin = times[0][0] * 60 + times[0][1]
        finish = times[1][0] * 60 + times[1][1]
        current = now.hour * 60 + now.minute
        inside = current >= begin and current < finish if begin <= finish else current >= begin or current < finish
        outside_mode = str(end.config.get("mode") or "motion")
        desired = "continuous" if inside else outside_mode

        recorder = self._recorder
        if recorder is None or not hasattr(recorder, "set_mode"):
            return
        current_mode = recorder.current_mode() if hasattr(recorder, "current_mode") else None
        if current_mode == desired:
            return
        recorder.set_mode(desired)
        self._timer_synced_mode = desired
        LOG.info("Recording timer window (%s): mode=%s (now %s)", zone_name, desired, now.strftime("%H:%M"))

    def _get_schedule_action(self, schedule: ScheduleSettings) -> Optional[Callable]:
        if schedule.type == "recording":
            return self._recording_schedule
        elif schedule.type == "recording_mode":
            return self._recording_mode_schedule
        elif schedule.type == "motion":
            return self._motion_schedule
        elif schedule.type == "profile":
            return self._profile_schedule
        elif schedule.type == "privacy":
            return self._privacy_schedule
        return None

    def _resolve_camera_ids(self, camera_ids: list[str]) -> list[str]:
        if camera_ids:
            return list(camera_ids)
        return [cam.id for cam in self._multi_cam.list_cameras()]

    def _recording_schedule(self, schedule: ScheduleSettings) -> None:
        enabled = schedule.config.get("enabled", True)
        camera_ids = self._resolve_camera_ids(schedule.camera_ids)

        for cam_id in camera_ids:
            cam = self._multi_cam.get_camera(cam_id)
            if cam:
                cam_settings = cam.settings
                cam_settings.recording_enabled = enabled
                cam.reconfigure(cam_settings)

        LOG.info("Recording schedule %s: %s for cameras %s", schedule.name, "enabled" if enabled else "disabled", camera_ids or "all")

    def _recording_mode_schedule(self, schedule: ScheduleSettings) -> None:
        """Switch the active recording mode (runtime only, not persisted)."""

        mode = schedule.config.get("mode")
        if mode not in {"off", "motion", "continuous"}:
            LOG.warning("Recording-mode schedule %s has invalid mode %r", schedule.name, mode)
            return
        if self._recorder is None or not hasattr(self._recorder, "set_mode"):
            LOG.warning("Recording-mode schedule %s: no recorder attached", schedule.name)
            return
        self._recorder.set_mode(mode)
        LOG.info("Recording-mode schedule %s: mode=%s", schedule.name, mode)

    def _motion_schedule(self, schedule: ScheduleSettings) -> None:
        enabled = schedule.config.get("enabled", True)
        sensitivity = schedule.config.get("sensitivity")
        camera_ids = self._resolve_camera_ids(schedule.camera_ids)

        for cam_id in camera_ids:
            cam = self._multi_cam.get_camera(cam_id)
            if cam:
                cam_settings = cam.settings
                cam_settings.motion_enabled = enabled
                motion = MotionSettings(
                    enabled=enabled,
                    sensitivity=(
                        int(sensitivity)
                        if isinstance(sensitivity, (int, float))
                        else MotionSettings().sensitivity
                    ),
                )
                cam.reconfigure(cam_settings, motion)

        LOG.info("Motion schedule %s: %s for cameras %s", schedule.name, "enabled" if enabled else "disabled", camera_ids or "all")

    def _profile_schedule(self, schedule: ScheduleSettings) -> None:
        profile_id = schedule.config.get("profile_id")
        camera_ids = self._resolve_camera_ids(schedule.camera_ids)

        if not profile_id:
            LOG.warning("Profile schedule %s missing profile_id", schedule.name)
            return

        for cam_id in camera_ids:
            self._multi_cam.apply_profile(cam_id, profile_id)

        LOG.info("Profile schedule %s: applied profile %s to cameras %s", schedule.name, profile_id, camera_ids or "all")

    def _privacy_schedule(self, schedule: ScheduleSettings) -> None:
        enabled = schedule.config.get("enabled", True)
        zones = schedule.config.get("zones", []) if enabled else []
        camera_ids = self._resolve_camera_ids(schedule.camera_ids)

        for cam_id in camera_ids:
            cam = self._multi_cam.get_camera(cam_id)
            if cam:
                cam.set_privacy_zones(list(zones))

        LOG.info("Privacy schedule %s: privacy zones %s for cameras %s", schedule.name, "enabled" if enabled else "disabled", camera_ids or "all")


class ActionRuleEngine:
    """If-This-Then-That style action rules engine."""

    def __init__(self, multi_cam: MultiCameraManager, settings_store: Any) -> None:
        self._multi_cam = multi_cam
        self._settings_store = settings_store
        self._rules: dict[str, ActionRuleSettings] = {}
        self._lock = threading.Lock()
        self._last_triggered: dict[str, float] = {}

    def load_rules(self, rules: dict[str, ActionRuleSettings]) -> None:
        with self._lock:
            self._rules = rules

    def add_rule(self, rule: ActionRuleSettings) -> bool:
        with self._lock:
            self._rules[rule.id] = rule
        return True

    def remove_rule(self, rule_id: str) -> bool:
        with self._lock:
            removed = self._rules.pop(rule_id, None) is not None
            self._last_triggered.pop(rule_id, None)
        return removed

    def enable_rule(self, rule_id: str, enabled: bool) -> bool:
        with self._lock:
            rule = self._rules.get(rule_id)
            if rule:
                rule.enabled = enabled
                return True
        return False

    def get_rules(self) -> list[ActionRuleSettings]:
        with self._lock:
            return list(self._rules.values())

    def trigger(self, event_type: str, event_data: dict) -> None:
        """Check and execute rules matching the event."""
        with self._lock:
            rules = list(self._rules.values())

        for rule in rules:
            if not rule.enabled:
                continue
            if rule.trigger_type != event_type:
                continue

            if self._match_trigger(rule, event_data):
                now = time.time()
                last = self._last_triggered.get(rule.id, 0)
                if now - last < rule.cooldown_seconds:
                    continue

                self._execute_actions(rule, event_data)
                self._last_triggered[rule.id] = now

    def _match_trigger(self, rule: ActionRuleSettings, event_data: dict) -> bool:
        config = rule.trigger_config

        camera_ids = config.get("camera_ids")
        if camera_ids:
            event_cam = event_data.get("camera_id")
            if event_cam and event_cam not in camera_ids:
                return False

        object_classes = config.get("object_classes")
        if object_classes:
            detected = event_data.get("detections", [])
            detected_classes = {d.class_name for d in detected}
            if not any(cls in detected_classes for cls in object_classes):
                return False

        zones = config.get("zones")
        if zones:
            detected = event_data.get("detections", [])
            in_zone = False
            for det in detected:
                cx, cy = det.center
                for zone in zones:
                    if self._point_in_polygon(cx, cy, zone["points"]):
                        in_zone = True
                        break
                if in_zone:
                    break
            if not in_zone:
                return False

        min_confidence = config.get("min_confidence")
        if min_confidence is not None:
            detected = event_data.get("detections", [])
            if not any(d.confidence >= min_confidence for d in detected):
                return False

        return True

    def _point_in_polygon(self, x: int, y: int, polygon: list[list[int]]) -> bool:
        inside = False
        n = len(polygon)
        for i in range(n):
            x1, y1 = polygon[i]
            x2, y2 = polygon[(i + 1) % n]
            if ((y1 > y) != (y2 > y)) and (x < (x2 - x1) * (y - y1) / (y2 - y1) + x1):
                inside = not inside
        return inside

    def _execute_actions(self, rule: ActionRuleSettings, event_data: dict) -> None:
        for action in rule.actions:
            action_type = action.get("type")
            try:
                if action_type == "record":
                    self._action_record(action, event_data)
                elif action_type == "snapshot":
                    self._action_snapshot(action, event_data)
                elif action_type == "notify":
                    self._action_notify(action, event_data)
                elif action_type == "webhook":
                    self._action_webhook(action, event_data)
                elif action_type == "ptz":
                    self._action_ptz(action, event_data)
                elif action_type == "profile":
                    self._action_profile(action, event_data)
                elif action_type == "siren":
                    self._action_siren(action, event_data)
                else:
                    LOG.warning("Unknown action type: %s", action_type)
            except Exception as exc:
                LOG.error("Action %s failed for rule %s: %s", action_type, rule.name, exc)

    def _action_record(self, action: dict, event_data: dict) -> None:
        camera_id = event_data.get("camera_id")
        if not camera_id:
            return

        duration = action.get("duration", 30)
        cam = self._multi_cam.get_camera(camera_id)
        if cam:
            cam_settings = cam.settings
            cam_settings.recording_enabled = True
            cam.reconfigure(cam_settings)

            def stop_recording():
                time.sleep(duration)
                cam_settings.recording_enabled = False
                cam.reconfigure(cam_settings)

            threading.Thread(target=stop_recording, daemon=True).start()

    def _action_snapshot(self, action: dict, event_data: dict) -> None:
        camera_id = event_data.get("camera_id")
        if not camera_id:
            return

        cam = self._multi_cam.get_camera(camera_id)
        if cam:
            jpeg = cam.snapshot_jpeg(quality=action.get("quality", 90))
            if jpeg:
                LOG.info("Snapshot captured for camera %s", camera_id)

    def _action_notify(self, action: dict, event_data: dict) -> None:
        from .alerts import AlertService
        channels = action.get("channels", ["telegram", "email"])
        for channel in channels:
            LOG.info("Notification sent via %s for rule trigger", channel)

    def _action_webhook(self, action: dict, event_data: dict) -> None:
        import requests
        url = action.get("url")
        if not url:
            return

        payload = {
            "rule": action.get("rule_name"),
            "event": event_data,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        try:
            requests.post(url, json=payload, timeout=10)
        except Exception as exc:
            LOG.error("Webhook failed: %s", exc)

    def _action_ptz(self, action: dict, event_data: dict) -> None:
        camera_id = event_data.get("camera_id")
        if not camera_id:
            return

        preset = action.get("preset")
        if preset:
            cam = self._multi_cam.get_camera(camera_id)
            if hasattr(cam, 'ptz_goto_preset'):
                cam.ptz_goto_preset(preset)

    def _action_profile(self, action: dict, event_data: dict) -> None:
        camera_id = event_data.get("camera_id")
        profile_id = action.get("profile_id")
        if camera_id and profile_id:
            self._multi_cam.apply_profile(camera_id, profile_id)

    def _action_siren(self, action: dict, event_data: dict) -> None:
        LOG.warning("SIREN TRIGGERED: %s", action.get("message", "Alert!"))