"""
Rollback Manager
Manages blue/green deployment cutover state and triggers rollback
if health checks fail post-migration.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.request
import urllib.error
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Enums and data models
# ---------------------------------------------------------------------------

class DeploymentSlot(str, Enum):
    BLUE = "blue"
    GREEN = "green"


class CutoverState(str, Enum):
    IDLE = "idle"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    ROLLED_BACK = "rolled_back"
    FAILED = "failed"


class HealthStatus(str, Enum):
    HEALTHY = "healthy"
    UNHEALTHY = "unhealthy"
    UNKNOWN = "unknown"
    DEGRADED = "degraded"


@dataclass
class HealthCheckConfig:
    url: str
    expected_status: int = 200
    timeout_seconds: int = 5
    retries: int = 3
    retry_delay_seconds: float = 2.0
    healthy_threshold: int = 2
    unhealthy_threshold: int = 3


@dataclass
class HealthCheckResult:
    timestamp: str
    status: HealthStatus
    http_status: int | None
    response_time_ms: float | None
    error: str | None


@dataclass
class ServiceEndpoint:
    name: str
    url: str
    slot: DeploymentSlot
    health_check: HealthCheckConfig | None = None
    weight: int = 100         # traffic weight (0-100)


@dataclass
class CutoverRecord:
    cutover_id: str
    service_name: str
    from_slot: DeploymentSlot
    to_slot: DeploymentSlot
    state: CutoverState
    started_at: str
    completed_at: str | None = None
    rolled_back_at: str | None = None
    failure_reason: str | None = None
    health_check_results: list[HealthCheckResult] = field(default_factory=list)
    traffic_split_history: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# Health checker
# ---------------------------------------------------------------------------

class HealthChecker:
    """Performs HTTP health checks against a service endpoint."""

    def check(self, config: HealthCheckConfig) -> HealthCheckResult:
        timestamp = datetime.utcnow().isoformat() + "Z"
        start = time.monotonic()

        for attempt in range(config.retries):
            try:
                req = urllib.request.Request(config.url)
                with urllib.request.urlopen(req, timeout=config.timeout_seconds) as resp:
                    elapsed = (time.monotonic() - start) * 1000
                    http_status = resp.status

                    if http_status == config.expected_status:
                        return HealthCheckResult(
                            timestamp=timestamp,
                            status=HealthStatus.HEALTHY,
                            http_status=http_status,
                            response_time_ms=round(elapsed, 2),
                            error=None,
                        )
                    else:
                        return HealthCheckResult(
                            timestamp=timestamp,
                            status=HealthStatus.DEGRADED,
                            http_status=http_status,
                            response_time_ms=round(elapsed, 2),
                            error=f"Unexpected status: {http_status}",
                        )

            except urllib.error.URLError as exc:
                if attempt < config.retries - 1:
                    time.sleep(config.retry_delay_seconds)
                else:
                    return HealthCheckResult(
                        timestamp=timestamp,
                        status=HealthStatus.UNHEALTHY,
                        http_status=None,
                        response_time_ms=None,
                        error=str(exc),
                    )
            except Exception as exc:
                return HealthCheckResult(
                    timestamp=timestamp,
                    status=HealthStatus.UNKNOWN,
                    http_status=None,
                    response_time_ms=None,
                    error=str(exc),
                )

        return HealthCheckResult(
            timestamp=timestamp,
            status=HealthStatus.UNHEALTHY,
            http_status=None,
            response_time_ms=None,
            error="Max retries exceeded",
        )


# ---------------------------------------------------------------------------
# State store
# ---------------------------------------------------------------------------

class StateStore:
    """Persists cutover state to a JSON file."""

    def __init__(self, state_file: str = "cutover_state.json"):
        self.state_file = Path(state_file)
        self._state: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        if self.state_file.exists():
            with open(self.state_file) as fh:
                return json.load(fh)
        return {"cutovers": {}, "active_slot": {}}

    def _save(self) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        with open(self.state_file, "w") as fh:
            json.dump(self._state, fh, indent=2, default=str)

    def get_active_slot(self, service_name: str) -> DeploymentSlot:
        slot = self._state["active_slot"].get(service_name, DeploymentSlot.BLUE.value)
        return DeploymentSlot(slot)

    def set_active_slot(self, service_name: str, slot: DeploymentSlot) -> None:
        self._state["active_slot"][service_name] = slot.value
        self._save()

    def save_cutover(self, record: CutoverRecord) -> None:
        if "cutovers" not in self._state:
            self._state["cutovers"] = {}
        self._state["cutovers"][record.cutover_id] = record.to_dict()
        self._save()

    def get_cutover(self, cutover_id: str) -> dict[str, Any] | None:
        return self._state.get("cutovers", {}).get(cutover_id)

    def list_cutovers(self, service_name: str | None = None) -> list[dict[str, Any]]:
        cutovers = list(self._state.get("cutovers", {}).values())
        if service_name:
            cutovers = [c for c in cutovers if c.get("service_name") == service_name]
        return sorted(cutovers, key=lambda c: c.get("started_at", ""), reverse=True)


# ---------------------------------------------------------------------------
# Rollback manager
# ---------------------------------------------------------------------------

class RollbackManager:
    """
    Manages blue/green deployment cutover lifecycle.

    Workflow:
        1. begin_cutover()  — marks cutover as in-progress
        2. verify_health()  — polls health endpoint
        3. complete_cutover() or trigger_rollback() depending on health
    """

    def __init__(
        self,
        state_file: str = "cutover_state.json",
        health_checker: HealthChecker | None = None,
    ):
        self.store = StateStore(state_file=state_file)
        self.health_checker = health_checker or HealthChecker()

    # ------------------------------------------------------------------
    # Cutover lifecycle
    # ------------------------------------------------------------------

    def begin_cutover(
        self,
        service_name: str,
        target_slot: DeploymentSlot,
        cutover_id: str | None = None,
    ) -> CutoverRecord:
        """Initiate a blue/green cutover."""
        current_slot = self.store.get_active_slot(service_name)
        if cutover_id is None:
            cutover_id = f"{service_name}-{datetime.utcnow().strftime('%Y%m%d%H%M%S')}"

        record = CutoverRecord(
            cutover_id=cutover_id,
            service_name=service_name,
            from_slot=current_slot,
            to_slot=target_slot,
            state=CutoverState.IN_PROGRESS,
            started_at=datetime.utcnow().isoformat() + "Z",
        )
        self.store.save_cutover(record)
        logger.info("Cutover %s started: %s -> %s", cutover_id, current_slot, target_slot)
        return record

    def verify_health(
        self,
        record: CutoverRecord,
        health_check: HealthCheckConfig,
        required_successes: int = 3,
        check_interval_seconds: float = 5.0,
    ) -> bool:
        """
        Poll the health endpoint for the new deployment slot.

        Returns True if the required number of consecutive healthy checks pass,
        False otherwise (triggers rollback).
        """
        consecutive_healthy = 0
        consecutive_unhealthy = 0
        max_unhealthy = health_check.unhealthy_threshold

        logger.info("Verifying health for cutover %s, target: %s", record.cutover_id, health_check.url)

        while consecutive_healthy < required_successes:
            result = self.health_checker.check(health_check)
            record.health_check_results.append(result)
            self.store.save_cutover(record)

            if result.status == HealthStatus.HEALTHY:
                consecutive_healthy += 1
                consecutive_unhealthy = 0
                logger.debug(
                    "Health check %d/%d passed (%.1fms)",
                    consecutive_healthy,
                    required_successes,
                    result.response_time_ms or 0,
                )
            else:
                consecutive_unhealthy += 1
                consecutive_healthy = 0
                logger.warning(
                    "Health check failed (%s): %s",
                    result.status,
                    result.error,
                )

            if consecutive_unhealthy >= max_unhealthy:
                logger.error(
                    "Health check failed %d consecutive times, triggering rollback",
                    consecutive_unhealthy,
                )
                return False

            if consecutive_healthy < required_successes:
                time.sleep(check_interval_seconds)

        return True

    def complete_cutover(self, record: CutoverRecord) -> CutoverRecord:
        """Mark a cutover as successfully completed and update active slot."""
        record.state = CutoverState.COMPLETED
        record.completed_at = datetime.utcnow().isoformat() + "Z"
        self.store.set_active_slot(record.service_name, record.to_slot)
        self.store.save_cutover(record)
        logger.info("Cutover %s completed: active slot is now %s", record.cutover_id, record.to_slot)
        return record

    def trigger_rollback(self, record: CutoverRecord, reason: str = "") -> CutoverRecord:
        """Roll back to the previous deployment slot."""
        record.state = CutoverState.ROLLED_BACK
        record.rolled_back_at = datetime.utcnow().isoformat() + "Z"
        record.failure_reason = reason
        self.store.set_active_slot(record.service_name, record.from_slot)
        self.store.save_cutover(record)
        logger.warning(
            "Rollback triggered for %s. Reverted to %s. Reason: %s",
            record.cutover_id,
            record.from_slot,
            reason,
        )
        return record

    def get_active_slot(self, service_name: str) -> DeploymentSlot:
        return self.store.get_active_slot(service_name)

    def record_traffic_split(
        self,
        record: CutoverRecord,
        blue_weight: int,
        green_weight: int,
    ) -> None:
        """Record a traffic split event during canary-style cutover."""
        event = {
            "timestamp": datetime.utcnow().isoformat() + "Z",
            "blue_weight": blue_weight,
            "green_weight": green_weight,
        }
        record.traffic_split_history.append(event)
        self.store.save_cutover(record)

    def get_cutover_history(self, service_name: str) -> list[dict[str, Any]]:
        return self.store.list_cutovers(service_name=service_name)

    # ------------------------------------------------------------------
    # Convenience: full automated cutover with auto-rollback
    # ------------------------------------------------------------------

    def execute_cutover_with_auto_rollback(
        self,
        service_name: str,
        target_slot: DeploymentSlot,
        health_check: HealthCheckConfig,
        required_successes: int = 3,
    ) -> CutoverRecord:
        """
        High-level method: begin cutover, verify health, complete or rollback.
        """
        record = self.begin_cutover(service_name=service_name, target_slot=target_slot)
        healthy = self.verify_health(
            record=record,
            health_check=health_check,
            required_successes=required_successes,
        )

        if healthy:
            return self.complete_cutover(record)
        else:
            return self.trigger_rollback(
                record=record,
                reason="Automated rollback: health checks failed after cutover",
            )


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main():
    import argparse

    parser = argparse.ArgumentParser(description="Manage blue/green cutover and rollback")
    subparsers = parser.add_subparsers(dest="command")

    begin_p = subparsers.add_parser("begin", help="Begin a cutover")
    begin_p.add_argument("--service", required=True)
    begin_p.add_argument("--target", choices=["blue", "green"], required=True)
    begin_p.add_argument("--state-file", default="cutover_state.json")

    rollback_p = subparsers.add_parser("rollback", help="Trigger manual rollback")
    rollback_p.add_argument("--cutover-id", required=True)
    rollback_p.add_argument("--reason", default="Manual rollback triggered")
    rollback_p.add_argument("--state-file", default="cutover_state.json")

    status_p = subparsers.add_parser("status", help="Show active slot")
    status_p.add_argument("--service", required=True)
    status_p.add_argument("--state-file", default="cutover_state.json")

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        return

    mgr = RollbackManager(state_file=args.state_file)

    if args.command == "begin":
        record = mgr.begin_cutover(args.service, DeploymentSlot(args.target))
        print(f"Cutover {record.cutover_id} started")
    elif args.command == "rollback":
        state_data = mgr.store.get_cutover(args.cutover_id)
        if not state_data:
            print(f"Cutover {args.cutover_id} not found")
            return
        record = CutoverRecord(**state_data)
        mgr.trigger_rollback(record, reason=args.reason)
        print(f"Rolled back {args.cutover_id}")
    elif args.command == "status":
        slot = mgr.get_active_slot(args.service)
        print(f"Active slot for {args.service}: {slot}")


if __name__ == "__main__":
    main()
