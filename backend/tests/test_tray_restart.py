"""Tray restart must never claim success when the backend is still running.

Regression for the silent no-op where the tray was non-elevated, the backend
had been started from an elevated shell, ``taskkill`` was denied, and
``restart_backend`` still logged "Backend restarted" because it trusted the
stale health endpoint.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from unittest import mock

import pytest

TRAY_DIR = Path(__file__).resolve().parents[2] / "tray"
sys.path.insert(0, str(TRAY_DIR))

import fleet_tray  # noqa: E402


@pytest.fixture(autouse=True)
def quiet_logs():
    """Keep the tray's file logger out of the test run."""
    logging.disable(logging.CRITICAL)
    try:
        yield
    finally:
        logging.disable(logging.NOTSET)


def test_stop_returns_false_when_kill_is_denied():
    with mock.patch.object(fleet_tray, "BACKEND_PROC", None), \
         mock.patch.object(fleet_tray, "_listener_pid", return_value=3236), \
         mock.patch.object(fleet_tray, "_kill_pid", return_value=False) as kill, \
         mock.patch.object(fleet_tray, "health_ok", return_value=True), \
         mock.patch.object(fleet_tray.time, "sleep"), \
         mock.patch.object(fleet_tray, "_close_logs"):
        assert fleet_tray.stop_backend() is False
        kill.assert_called_once_with(3236)


def test_stop_succeeds_only_after_listener_is_gone():
    pids = iter([3236, None, None])
    health = iter([True, False])
    with mock.patch.object(fleet_tray, "BACKEND_PROC", None), \
         mock.patch.object(fleet_tray, "_listener_pid", side_effect=lambda: next(pids)), \
         mock.patch.object(fleet_tray, "_kill_pid", return_value=True), \
         mock.patch.object(fleet_tray, "health_ok", side_effect=lambda: next(health)), \
         mock.patch.object(fleet_tray.time, "sleep"), \
         mock.patch.object(fleet_tray, "_close_logs"):
        assert fleet_tray.stop_backend() is True


def test_restart_aborts_without_starting_when_stop_fails():
    with mock.patch.object(fleet_tray, "stop_backend", return_value=False), \
         mock.patch.object(fleet_tray, "start_backend") as start, \
         mock.patch.object(fleet_tray.time, "sleep"):
        assert fleet_tray.restart_backend() is False
        start.assert_not_called()


def test_restart_starts_backend_after_clean_stop():
    with mock.patch.object(fleet_tray, "stop_backend", return_value=True), \
         mock.patch.object(fleet_tray, "start_backend", return_value=True) as start, \
         mock.patch.object(fleet_tray.time, "sleep"):
        assert fleet_tray.restart_backend() is True
        start.assert_called_once()
