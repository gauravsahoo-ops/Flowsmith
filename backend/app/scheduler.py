"""Schedule daemon (spec 33, 13): fires due cron triggers.

A background task on the worker loop scans `schedule_triggers` every 30
seconds. Per (workflow, node) it tracks the next fire time and only
fires once per occurrence; if the app was down across an occurrence it
does not catch up (missed > 5 minutes are skipped). Spec 8.4: never run
two executions of the same workflow at once — skip if one is running.

Timing rules (audit H18): occurrences are resolved on the rule's wall
clock and converted to UTC instants; seconds schedules are pure UTC
arithmetic, so a DST transition can neither duplicate nor drop a fire.
The next occurrence is advanced from the occurrence that just fired (not
from "now"), and an in-memory watermark refuses to fire the same
occurrence twice.

Locking (audit H29): on PostgreSQL a tick only runs while it holds the
advisory lock. Non-PostgreSQL engines (tests) run unlocked.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from croniter import croniter
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from zoneinfo import ZoneInfo

from app import db as app_db
from app.db import get_session
from app.models import ScheduleTrigger, WorkflowRecord

logger = logging.getLogger("scheduler")

# Bound scheduler start lag to ~1s (0.5s when second-level triggers exist).
# The tick itself is cheap (one indexed scan + advisory lock); the previous
# 30s cadence meant a cron schedule could start almost half a minute late.
TICK_INTERVAL_S = 1.0
SECONDS_TICK_INTERVAL_S = 0.5
CATCH_UP_WINDOW = timedelta(minutes=5)
# Advisory-lock key for distributed scheduler coordination (audit phase 18).
# Fits in signed 32-bit range expected by pg_try_advisory_lock(int).
SCHEDULER_LOCK_KEY = 0x7EED01  # 8293471
# Safety bound for occurrence-resolution loops (1440 minutes = one day of
# minute-granular candidates); unreachable for any valid 5-field cron.
_MAX_OCCURRENCE_STEPS = 1440


class Scheduler:
    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._next_fire: dict[tuple[str, str], datetime] = {}
        # Watermark of the last occurrence consumed per rule (audit H18):
        # blocks a duplicate fire when wall time repeats across a DST
        # transition or the system clock steps backwards.
        self._last_fired_for: dict[tuple[str, str], datetime] = {}
        self._signatures: dict[tuple[str, str], tuple[Any, ...]] = {}
        self._cached_tick_s: float = float(TICK_INTERVAL_S)  # avoids DB call every sleep cycle

    async def ensure_started(self) -> None:
        """Start the daemon (runs on the worker loop)."""
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:
                logger.exception("scheduler tick failed")
            await asyncio.sleep(self._cached_tick_s)

    def _compute_tick_interval(self) -> float:
        """Return the optimal sleep duration before the next tick."""
        return self._cached_tick_s

    async def tick(self, now: datetime | None = None) -> int:
        """One scan; returns the number of executions fired.

        The whole scan (advisory lock, queries, firing) is synchronous DB
        work, so it runs on a worker thread instead of the event loop.
        """
        return await asyncio.to_thread(self._tick_sync, now)

    def _tick_sync(self, now: datetime | None) -> int:
        """One scan; returns the number of executions fired.

        Acquires a PostgreSQL advisory lock so that only ONE scheduler
        replica fires per interval when multiple API processes run (audit
        phase 18). A tick that cannot take the lock does NOT run: falling
        through unlocked is exactly the double-fire the lock exists to
        prevent (audit H29). Non-PostgreSQL engines (tests) run unlocked.
        """
        now = now or datetime.now(timezone.utc)
        lock_conn = None
        locked = False
        try:
            lock_conn, locked = self._try_acquire_lock()
            if not locked:
                # With a 1s tick this is expected on every non-owner worker;
                # keep it out of INFO logs to avoid per-second noise.
                logger.debug("scheduler tick skipped: advisory lock not acquired")
                return 0
            db = get_session()
            try:
                rules = db.scalars(
                    select(ScheduleTrigger)
                    .join(WorkflowRecord, ScheduleTrigger.workflow_id == WorkflowRecord.id)
                    .where(
                        ScheduleTrigger.status == "active",
                        WorkflowRecord.active.is_(True),
                        WorkflowRecord.deleted_at.is_(None),
                    )
                ).all()
                fired = 0
                has_seconds = False
                for rule in rules:
                    if getattr(rule, "interval_type", None) == "seconds":
                        has_seconds = True
                    if self._fire(rule, now, db):
                        fired += 1
                        logger.info(
                            "scheduler fired workflow=%s node=%s cron=%s tz=%s",
                            rule.workflow_id, rule.node_id, rule.cron, rule.timezone,
                        )
                self._cached_tick_s = (
                    SECONDS_TICK_INTERVAL_S if has_seconds else float(TICK_INTERVAL_S)
                )
                return fired
            finally:
                db.close()
        finally:
            if lock_conn is not None and locked:
                self._release_lock(lock_conn)

    def _try_acquire_lock(self):
        """Try pg advisory lock.

        Returns (conn, acquired). conn is the raw connection holding the
        lock when acquired, else None. On non-PostgreSQL engines returns
        (None, True) meaning "run unlocked" (tests).

        On PostgreSQL, any failure returns (None, False): a lock we could
        not take (busy or error) means another replica owns the tick, so
        this one must not run unlocked (audit H29).
        """
        pg = False
        try:
            # Resolve the engine at call time: init_db() rebinds app.db.engine
            # (tests point it at an isolated database per worker).
            pg = app_db.engine.dialect.name == "postgresql"
            if not pg:
                return None, True
            conn = app_db.engine.connect()
            acquired = conn.execute(
                text("SELECT pg_try_advisory_lock(:k)"),
                {"k": SCHEDULER_LOCK_KEY},
            ).scalar()
            if not acquired:
                conn.close()
                return None, False
            return conn, True
        except Exception as exc:
            logger.warning(
                "scheduler advisory lock unavailable (%s); %s",
                exc,
                "skipping tick" if pg else "running unlocked",
            )
            try:
                if "conn" in locals() and conn:  # type: ignore[possibly-undefined]
                    conn.close()
            except Exception:
                pass
            return None, not pg

    def _release_lock(self, conn) -> None:
        try:
            conn.execute(
                text("SELECT pg_advisory_unlock(:k)"),
                {"k": SCHEDULER_LOCK_KEY},
            )
        except Exception:
            pass
        finally:
            try:
                conn.close()
            except Exception:
                pass

    @staticmethod
    def _as_utc(value: datetime | None) -> datetime | None:
        """Normalize a persisted datetime for safe comparison.

        SQLite returns naive datetimes even for ``DateTime(timezone=True)``;
        treating them as local time can move a watermark by hours.
        """
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    @staticmethod
    def _next_occurrence(cron: str, after: datetime, tz: ZoneInfo, local_now: datetime) -> datetime:
        """Next cron occurrence (UTC instant) strictly after both inputs.

        The candidate is generated on the naive wall clock in the rule's
        timezone and then resolved to an instant, so the wall time and the
        instant can never disagree the way `croniter(..., local_now)` does
        across a DST fall-back (audit H18). Candidates at or before
        `local_now` are skipped: missed occurrences stay missed (no
        catch-up burst).
        """
        limit = max(after, local_now)
        limit_utc = limit.astimezone(timezone.utc)
        wall = limit.astimezone(tz).replace(tzinfo=None)
        it = croniter(cron, wall)
        for _ in range(_MAX_OCCURRENCE_STEPS):
            candidate = it.get_next(datetime).replace(tzinfo=tz).astimezone(timezone.utc)
            if candidate > limit_utc:
                return candidate
        # Unreachable for a valid cron; keep the daemon moving instead of
        # re-firing the same (pathological) occurrence forever.
        logger.warning(
            "scheduler: no future occurrence for cron %r in tz %s; retrying in 60s",
            cron, tz,
        )
        return limit_utc + timedelta(minutes=1)

    def _try_start(
        self,
        rule: ScheduleTrigger,
        trigger_item: dict[str, Any],
        db: Session,
        occurrence: datetime,
    ) -> bool:
        """Start one execution for a due occurrence; returns True if queued.

        Order: skip-if-running (spec 8.4), then start.
        """
        from app.api.executions import has_running_execution, start_execution, workflow_workspace

        if has_running_execution(db, rule.workflow_id):
            return False
        workspace_id = workflow_workspace(db, rule.workflow_id)
        try:
            start_execution(
                db,
                workflow_id=rule.workflow_id,
                user_id=rule.user_id,
                version=rule.workflow_version,
                workflow_data=rule.workflow_data,
                trigger="schedule",
                trigger_items=[trigger_item],
                workspace_id=workspace_id,
            )
        except Exception as exc:
            try:
                from app.services.error_monitoring import ErrorMonitoringService
                ErrorMonitoringService.capture_error(
                    db=db,
                    error_data=exc,
                    user_id=rule.user_id,
                    workflow_id=rule.workflow_id,
                )
            except Exception:
                pass
            from app.engine.errors import WorkflowValidationError
            if isinstance(exc, WorkflowValidationError):
                logger.warning("scheduler: workflow %s credential validation failed: %s", rule.workflow_id, exc.message)
                return False
            raise
        return True

    @staticmethod
    def _window_trigger_item(
        rule: ScheduleTrigger,
        tz: ZoneInfo,
        window_start: datetime,
        window_end: datetime,
    ) -> dict[str, Any]:
        """Build schedule trigger output with both run and polling window times.

        ``timestamp`` is the window start for start_at rules (so a downstream
        ``submitted_after`` filter fetches everything since the previous run),
        while ``window_end`` is the current firing time.
        """
        occ = window_end.astimezone(tz)
        day_names = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        month_names = [
            "January", "February", "March", "April", "May", "June",
            "July", "August", "September", "October", "November", "December",
        ]
        hour_12 = occ.hour % 12 or 12
        ampm = "am" if occ.hour < 12 else "pm"
        day = occ.day
        ordinal = f"{day}{'th' if 11 <= day <= 13 else {1:'st',2:'nd',3:'rd'}.get(day % 10, 'th')}"
        return {
            "timestamp": window_start.astimezone(tz).isoformat(),
            "window_start": window_start.astimezone(tz).isoformat(),
            "window_end": occ.isoformat(),
            "cron": rule.cron,
            "timezone": rule.timezone,
            "workflow_id": rule.workflow_id,
            "Readable date": f"{month_names[occ.month - 1]} {ordinal} {occ.year}, {hour_12}:{occ.minute:02d}:{occ.second:02d} {ampm}",
            "Readable time": f"{hour_12}:{occ.minute:02d}:{occ.second:02d} {ampm}",
            "Day of week": day_names[occ.weekday()],
            "Year": str(occ.year),
            "Month": month_names[occ.month - 1],
            "Day of month": f"{occ.day:02d}",
            "Hour": str(occ.hour),
            "Minute": f"{occ.minute:02d}",
            "Second": f"{occ.second:02d}",
            "Timezone": rule.timezone,
        }

    def _advance_started_rule(
        self,
        rule: ScheduleTrigger,
        reference: datetime,
        now_utc: datetime,
        tz: ZoneInfo,
        local_now: datetime,
    ) -> datetime:
        if rule.interval_type == "seconds" and rule.interval_value:
            return now_utc + timedelta(seconds=max(1, int(rule.interval_value)))
        return self._next_occurrence(rule.cron, reference, tz, local_now)

    def _fire_started(
        self,
        rule: ScheduleTrigger,
        now_utc: datetime,
        db: Session,
        tz: ZoneInfo,
        local_now: datetime,
        key: tuple[str, str],
        start_at: datetime,
    ) -> bool:
        """Schedule firing with an explicit start_at window watermark."""
        prev_fired = self._as_utc(rule.last_fired_at)
        if prev_fired is None:
            # First run: wait until start_at, then immediately process the full
            # window from start_at through the current time.
            if now_utc < start_at:
                self._next_fire[key] = start_at
                return False
            self._next_fire[key] = self._advance_started_rule(
                rule, now_utc, now_utc, tz, local_now
            )
            self._last_fired_for[key] = now_utc
            rule.last_fired_at = now_utc
            db.commit()
            trigger_item = self._window_trigger_item(rule, tz, start_at, now_utc)
            return self._try_start(rule, trigger_item, db, now_utc)

        next_fire = self._next_fire.get(key)
        if next_fire is None:
            if rule.interval_type == "seconds" and rule.interval_value:
                candidate = prev_fired + timedelta(seconds=max(1, int(rule.interval_value)))
                if now_utc < candidate:
                    self._next_fire[key] = candidate
                    return False
                # Due or overdue: fire now using the persisted watermark; this
                # recovers missed seconds slots without dropping the window.
                next_fire = candidate
            else:
                self._next_fire[key] = self._next_occurrence(
                    rule.cron, now_utc, tz, local_now
                )
                return False

        if now_utc < next_fire:
            return False
        if next_fire <= prev_fired:
            self._next_fire[key] = self._advance_started_rule(
                rule, next_fire, now_utc, tz, local_now
            )
            return False
        self._next_fire[key] = self._advance_started_rule(
            rule, next_fire, now_utc, tz, local_now
        )
        self._last_fired_for[key] = next_fire
        rule.last_fired_at = now_utc
        db.commit()
        trigger_item = self._window_trigger_item(rule, tz, prev_fired, now_utc)
        return self._try_start(rule, trigger_item, db, next_fire)

    def _fire(self, rule: ScheduleTrigger, now_utc: datetime, db: Session) -> bool:
        # Per-rule key (multi-rule support)
        key = (rule.id, "")
        tz = ZoneInfo(rule.timezone or "UTC")
        local_now = now_utc.astimezone(tz)

        # If the persisted rule was replaced or edited (activation resets its
        # schedule rows), invalidate the cached next-fire time so the cadence
        # is recomputed from the new rule instead of waiting for the old one.
        signature = (
            rule.cron,
            rule.timezone,
            rule.interval_type,
            rule.interval_value,
            rule.start_at,
            rule.created_at,
        )
        if self._signatures.get(key) != signature:
            self._next_fire.pop(key, None)
            self._last_fired_for.pop(key, None)
            self._signatures[key] = signature

        start_at = self._as_utc(getattr(rule, "start_at", None))
        if start_at is not None:
            return self._fire_started(rule, now_utc, db, tz, local_now, key, start_at)

        next_fire = self._next_fire.get(key)

        # Seconds-based rules: use simple interval math (croniter doesn't
        # reliably handle 6-field cron with seconds). Timing is pure UTC so
        # a DST wall-clock jump cannot stretch or compress the interval.
        if rule.interval_type == "seconds" and rule.interval_value:
            interval_s = rule.interval_value
            if next_fire is None:
                # First tick after restart: catch up if last_fired_at is set and we missed fires
                if rule.last_fired_at:
                    last_utc = self._as_utc(rule.last_fired_at) or now_utc
                    missed = now_utc - last_utc
                    if missed >= timedelta(seconds=interval_s):
                        # Fire immediately for missed interval(s), then schedule next
                        self._next_fire[key] = now_utc + timedelta(seconds=interval_s)
                        # persist and fire
                        rule.last_fired_at = now_utc
                        db.commit()
                        trigger_item: dict[str, Any] = {
                            "timestamp": local_now.isoformat(),
                            "cron": rule.cron,
                            "timezone": rule.timezone,
                            "workflow_id": rule.workflow_id,
                        }
                        return self._try_start(rule, trigger_item, db, now_utc)
                # No last_fired_at or within window: prime the timer
                self._next_fire[key] = now_utc + timedelta(seconds=interval_s)
                return False
            if now_utc < next_fire:
                return False
            # Cross-replica watermark: another scheduler may already have
            # consumed this slot while this process still holds its stale
            # in-memory next_fire. The persisted last_fired_at is refreshed
            # on every tick under the advisory lock.
            persisted_last = self._as_utc(rule.last_fired_at)
            if persisted_last is not None and next_fire <= persisted_last:
                logger.info(
                    "scheduler: workflow %s seconds slot %s already fired",
                    rule.workflow_id,
                    next_fire.isoformat(),
                )
                self._next_fire[key] = max(persisted_last, now_utc) + timedelta(seconds=interval_s)
                return False
            # Fire and schedule next from NOW (not from expected time)
            self._next_fire[key] = now_utc + timedelta(seconds=interval_s)
            rule.last_fired_at = now_utc
            db.commit()
            trigger_item = {
                "timestamp": next_fire.astimezone(tz).isoformat(),
                "cron": rule.cron,
                "timezone": rule.timezone,
                "workflow_id": rule.workflow_id,
            }
            return self._try_start(rule, trigger_item, db, next_fire)

        # All other intervals: use croniter (5-field cron works correctly)
        if next_fire is None:
            # First tick after restart: catch up if last_fired_at is set
            if rule.last_fired_at:
                last_utc = self._as_utc(rule.last_fired_at) or local_now.astimezone(timezone.utc)
                limit_utc = local_now.astimezone(timezone.utc)
                # Check how many fires were missed (wall clock in rule tz)
                missed_iter = croniter(rule.cron, last_utc.astimezone(tz).replace(tzinfo=None))
                catch_up_fires: list[datetime] = []
                for _ in range(_MAX_OCCURRENCE_STEPS):
                    candidate = missed_iter.get_next(datetime).replace(tzinfo=tz).astimezone(timezone.utc)
                    if candidate > limit_utc:
                        break
                    if (limit_utc - candidate) <= CATCH_UP_WINDOW:
                        catch_up_fires.append(candidate)
                    else:
                        break
                if catch_up_fires:
                    # Fire for the most recent missed occurrence
                    fire_at = catch_up_fires[-1]
                    self._next_fire[key] = self._next_occurrence(rule.cron, fire_at, tz, local_now)
                    self._last_fired_for[key] = fire_at
                    rule.last_fired_at = now_utc
                    db.commit()
                    occ = fire_at.astimezone(tz)
                    trigger_item = {
                        "timestamp": occ.isoformat(),
                        "cron": rule.cron,
                        "timezone": rule.timezone,
                        "workflow_id": rule.workflow_id,
                        # Standard human-readable fields
                        "Readable date": occ.strftime("%B ") + (
                            f"{occ.day}{'th' if 11 <= occ.day <= 13 else {1:'st',2:'nd',3:'rd'}.get(occ.day % 10, 'th')}"
                        ) + occ.strftime(f" %Y, {occ.hour % 12 or 12}:{occ.minute:02d}:{occ.second:02d} {'am' if occ.hour < 12 else 'pm'}"),
                        "Readable time": f"{occ.hour % 12 or 12}:{occ.minute:02d}:{occ.second:02d} {'am' if occ.hour < 12 else 'pm'}",
                        "Day of week": occ.strftime("%A"),
                        "Year": str(occ.year),
                        "Month": occ.strftime("%B"),
                        "Day of month": f"{occ.day:02d}",
                        "Hour": str(occ.hour),
                        "Minute": f"{occ.minute:02d}",
                        "Second": f"{occ.second:02d}",
                        "Timezone": rule.timezone,
                    }
                    return self._try_start(rule, trigger_item, db, fire_at)
            # No catch-up needed: prime the timer
            self._next_fire[key] = self._next_occurrence(rule.cron, local_now, tz, local_now)
            return False  # first registration: fire from the next boundary

        if local_now < next_fire:
            return False

        prev_fire = self._last_fired_for.get(key)
        persisted_last = self._as_utc(rule.last_fired_at)
        if (prev_fire is not None and next_fire <= prev_fire) or (
            persisted_last is not None and next_fire <= persisted_last
        ):
            # Same occurrence already consumed (DST wall-time repeat, a
            # clock step backwards, or another scheduler replica that won
            # the persisted watermark): skip it and move on.
            logger.warning(
                "scheduler: workflow %s occurrence %s already fired; skipping",
                rule.workflow_id, next_fire.isoformat(),
            )
            self._next_fire[key] = self._next_occurrence(rule.cron, next_fire, tz, local_now)
            self._last_fired_for[key] = next_fire
            return False

        # Advance from the OCCURRENCE just fired (not from the current wall
        # time) so the schedule stays anchored to its own cadence; the
        # helper drops any occurrence that already fell behind `local_now`.
        self._next_fire[key] = self._next_occurrence(rule.cron, next_fire, tz, local_now)
        self._last_fired_for[key] = next_fire
        rule.last_fired_at = now_utc
        db.commit()

        occ = next_fire.astimezone(tz)
        trigger_item = {
            "timestamp": occ.isoformat(),
            "cron": rule.cron,
            "timezone": rule.timezone,
            "workflow_id": rule.workflow_id,
            # Standard human-readable fields
            "Readable date": occ.strftime("%B ") + (
                f"{occ.day}{'th' if 11 <= occ.day <= 13 else {1:'st',2:'nd',3:'rd'}.get(occ.day % 10, 'th')}"
            ) + occ.strftime(f" %Y, {occ.hour % 12 or 12}:{occ.minute:02d}:{occ.second:02d} {'am' if occ.hour < 12 else 'pm'}"),
            "Readable time": f"{occ.hour % 12 or 12}:{occ.minute:02d}:{occ.second:02d} {'am' if occ.hour < 12 else 'pm'}",
            "Day of week": occ.strftime("%A"),
            "Year": str(occ.year),
            "Month": occ.strftime("%B"),
            "Day of month": f"{occ.day:02d}",
            "Hour": str(occ.hour),
            "Minute": f"{occ.minute:02d}",
            "Second": f"{occ.second:02d}",
            "Timezone": rule.timezone,
        }
        return self._try_start(rule, trigger_item, db, next_fire)


scheduler = Scheduler()
