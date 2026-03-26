"""
Tests for migration/rollback_manager.py

Covers:
- Cutover lifecycle (begin, complete, rollback)
- Health check logic
- State persistence
- Traffic split recording
- Auto-rollback on health failure
- Edge cases
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from migration.rollback_manager import (
    RollbackManager,
    HealthChecker,
    HealthCheckConfig,
    HealthCheckResult,
    HealthStatus,
    DeploymentSlot,
    CutoverState,
    CutoverRecord,
    StateStore,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def state_file(tmp_path):
    return str(tmp_path / "cutover_state.json")


@pytest.fixture
def manager(state_file):
    return RollbackManager(state_file=state_file)


@pytest.fixture
def health_config():
    return HealthCheckConfig(
        url="http://localhost:8080/health",
        expected_status=200,
        timeout_seconds=2,
        retries=2,
        retry_delay_seconds=0.1,
        unhealthy_threshold=2,
    )


@pytest.fixture
def in_progress_record(manager):
    """Start a cutover and return the record."""
    return manager.begin_cutover("my-service", DeploymentSlot.GREEN)


# ---------------------------------------------------------------------------
# StateStore tests
# ---------------------------------------------------------------------------

class TestStateStore:
    def test_default_active_slot_is_blue(self, tmp_path):
        store = StateStore(state_file=str(tmp_path / "state.json"))
        assert store.get_active_slot("unknown-service") == DeploymentSlot.BLUE

    def test_set_and_get_active_slot(self, tmp_path):
        store = StateStore(state_file=str(tmp_path / "state.json"))
        store.set_active_slot("my-service", DeploymentSlot.GREEN)
        assert store.get_active_slot("my-service") == DeploymentSlot.GREEN

    def test_state_persists_to_file(self, tmp_path):
        state_file = str(tmp_path / "state.json")
        store1 = StateStore(state_file=state_file)
        store1.set_active_slot("my-service", DeploymentSlot.GREEN)

        store2 = StateStore(state_file=state_file)
        assert store2.get_active_slot("my-service") == DeploymentSlot.GREEN

    def test_save_and_get_cutover(self, tmp_path):
        store = StateStore(state_file=str(tmp_path / "state.json"))
        record = CutoverRecord(
            cutover_id="test-001",
            service_name="svc",
            from_slot=DeploymentSlot.BLUE,
            to_slot=DeploymentSlot.GREEN,
            state=CutoverState.IN_PROGRESS,
            started_at="2024-03-25T10:00:00Z",
        )
        store.save_cutover(record)
        retrieved = store.get_cutover("test-001")
        assert retrieved is not None
        assert retrieved["cutover_id"] == "test-001"

    def test_list_cutovers_filtered_by_service(self, tmp_path):
        store = StateStore(state_file=str(tmp_path / "state.json"))
        for i, svc in enumerate(["svc-a", "svc-a", "svc-b"]):
            record = CutoverRecord(
                cutover_id=f"id-{i}",
                service_name=svc,
                from_slot=DeploymentSlot.BLUE,
                to_slot=DeploymentSlot.GREEN,
                state=CutoverState.COMPLETED,
                started_at="2024-03-25T10:00:00Z",
            )
            store.save_cutover(record)
        results = store.list_cutovers(service_name="svc-a")
        assert len(results) == 2


# ---------------------------------------------------------------------------
# RollbackManager lifecycle tests
# ---------------------------------------------------------------------------

class TestRollbackManagerLifecycle:
    def test_begin_cutover_returns_record(self, manager):
        record = manager.begin_cutover("my-service", DeploymentSlot.GREEN)
        assert isinstance(record, CutoverRecord)
        assert record.state == CutoverState.IN_PROGRESS

    def test_begin_cutover_from_slot_is_blue_by_default(self, manager):
        record = manager.begin_cutover("my-service", DeploymentSlot.GREEN)
        assert record.from_slot == DeploymentSlot.BLUE

    def test_begin_cutover_to_slot_matches_target(self, manager):
        record = manager.begin_cutover("my-service", DeploymentSlot.GREEN)
        assert record.to_slot == DeploymentSlot.GREEN

    def test_complete_cutover_updates_state(self, manager, in_progress_record):
        completed = manager.complete_cutover(in_progress_record)
        assert completed.state == CutoverState.COMPLETED
        assert completed.completed_at is not None

    def test_complete_cutover_updates_active_slot(self, manager, in_progress_record):
        manager.complete_cutover(in_progress_record)
        assert manager.get_active_slot("my-service") == DeploymentSlot.GREEN

    def test_trigger_rollback_updates_state(self, manager, in_progress_record):
        rolled = manager.trigger_rollback(in_progress_record, reason="Test")
        assert rolled.state == CutoverState.ROLLED_BACK

    def test_trigger_rollback_reverts_active_slot(self, manager, in_progress_record):
        original_slot = in_progress_record.from_slot
        manager.trigger_rollback(in_progress_record)
        assert manager.get_active_slot("my-service") == original_slot

    def test_trigger_rollback_stores_reason(self, manager, in_progress_record):
        rolled = manager.trigger_rollback(in_progress_record, reason="Health checks failed")
        assert "Health checks failed" in (rolled.failure_reason or "")

    def test_record_traffic_split(self, manager, in_progress_record):
        manager.record_traffic_split(in_progress_record, blue_weight=80, green_weight=20)
        assert len(in_progress_record.traffic_split_history) == 1
        event = in_progress_record.traffic_split_history[0]
        assert event["blue_weight"] == 80
        assert event["green_weight"] == 20

    def test_get_cutover_history(self, manager):
        # Use explicit unique IDs so they don't collide on same-second timestamps
        manager.begin_cutover("svc", DeploymentSlot.GREEN, cutover_id="svc-history-001")
        manager.begin_cutover("svc", DeploymentSlot.BLUE, cutover_id="svc-history-002")
        history = manager.get_cutover_history("svc")
        assert len(history) >= 2

    def test_custom_cutover_id(self, manager):
        record = manager.begin_cutover("svc", DeploymentSlot.GREEN, cutover_id="my-custom-id-001")
        assert record.cutover_id == "my-custom-id-001"


# ---------------------------------------------------------------------------
# Health checker tests
# ---------------------------------------------------------------------------

class TestHealthChecker:
    def test_healthy_response(self, health_config):
        checker = HealthChecker()
        mock_response = MagicMock()
        mock_response.__enter__ = MagicMock(return_value=mock_response)
        mock_response.__exit__ = MagicMock(return_value=False)
        mock_response.status = 200

        with patch("urllib.request.urlopen", return_value=mock_response):
            result = checker.check(health_config)

        assert result.status == HealthStatus.HEALTHY
        assert result.http_status == 200

    def test_unexpected_status_code(self, health_config):
        checker = HealthChecker()
        mock_response = MagicMock()
        mock_response.__enter__ = MagicMock(return_value=mock_response)
        mock_response.__exit__ = MagicMock(return_value=False)
        mock_response.status = 503

        with patch("urllib.request.urlopen", return_value=mock_response):
            result = checker.check(health_config)

        assert result.status == HealthStatus.DEGRADED

    def test_connection_error_returns_unhealthy(self, health_config):
        import urllib.error
        checker = HealthChecker()
        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("Connection refused")):
            result = checker.check(health_config)
        assert result.status == HealthStatus.UNHEALTHY

    def test_verify_health_succeeds_when_healthy(self, manager, in_progress_record, health_config):
        mock_result = HealthCheckResult(
            timestamp="2024-03-25T10:00:00Z",
            status=HealthStatus.HEALTHY,
            http_status=200,
            response_time_ms=50.0,
            error=None,
        )
        with patch.object(manager.health_checker, "check", return_value=mock_result):
            healthy = manager.verify_health(
                record=in_progress_record,
                health_check=health_config,
                required_successes=2,
                check_interval_seconds=0,
            )
        assert healthy is True

    def test_verify_health_fails_when_unhealthy(self, manager, in_progress_record, health_config):
        mock_result = HealthCheckResult(
            timestamp="2024-03-25T10:00:00Z",
            status=HealthStatus.UNHEALTHY,
            http_status=None,
            response_time_ms=None,
            error="Connection refused",
        )
        health_config.unhealthy_threshold = 2
        with patch.object(manager.health_checker, "check", return_value=mock_result):
            healthy = manager.verify_health(
                record=in_progress_record,
                health_check=health_config,
                required_successes=5,
                check_interval_seconds=0,
            )
        assert healthy is False
