"""Tests for autoscale_tick() per-app failure isolation.

Verifies that an exception (PlatformAtCapacity, RuntimeError, etc.) from one app
does not abort the autoscale loop for other apps in the same tick.
"""
import json, time, logging, pytest
from paas import controller, engine
from paas.db import q
from paas.capacity import PlatformAtCapacity


def _setup_app(name, status, autoscale, cur_instances=1, account_id=1, updated=None):
    """Insert an app with autoscale config and instances."""
    spec = {"plan": "shared-1x-256mb", "autoscale": autoscale, "_image": "test:latest"}
    now = updated or time.time()
    q("insert or replace into apps(name,account_id,spec,status,provider,created,updated) values(?,?,?,?,?,?,?)",
      (name, account_id, json.dumps(spec), status, "local-docker", now - 1000, now))
    q("delete from instances where app=?", (name,))
    for i in range(cur_instances):
        q("insert into instances(id,app,provider,host,port,status,started) values(?,?,?,?,?,?,?)",
          (f"{name}-i{i}", name, "local-docker", "127.0.0.1", 8000 + i, "running", now - 100))
    return name


def _cleanup_apps(*names):
    """Remove test apps and their instances."""
    for name in names:
        q("delete from instances where app=?", (name,))
        q("delete from apps where name=?", (name,))


class TestAutoscaleIsolation:
    """Tests that one app's exception doesn't abort the loop for other apps."""

    def test_platform_at_capacity_does_not_stop_other_apps(self, monkeypatch):
        """App A's scale-up raises PlatformAtCapacity, app B still scales to zero in the same tick."""
        now = time.time()
        _setup_app("iso-app-a", "running", {"min": 0, "max": 3, "target_concurrency": 10, "idle_seconds": 60},
                   cur_instances=1, updated=now - 1000)
        _setup_app("iso-app-b", "running", {"min": 0, "max": 3, "target_concurrency": 10, "idle_seconds": 60},
                   cur_instances=1, updated=now - 1000)

        controller.M.peak["iso-app-a"] = 50  # triggers scale-up for app A (want = 5, capped to max=3)
        controller.M.last["iso-app-a"] = now
        controller.M.last["iso-app-b"] = now - 1000  # idle for 1000s, beyond idle_seconds=60
        controller._low_since.pop("iso-app-a", None)
        controller._low_since.pop("iso-app-b", None)
        controller._capacity_warned.pop("iso-app-a", None)

        scale_calls = []

        def mock_scale(name, n, reason=""):
            if name == "iso-app-a" and n > 1:
                raise PlatformAtCapacity("test capacity error")
            scale_calls.append((name, n, reason))

        monkeypatch.setattr(engine, "scale", mock_scale)

        controller.autoscale_tick()

        _cleanup_apps("iso-app-a", "iso-app-b")

        b_calls = [c for c in scale_calls if c[0] == "iso-app-b"]
        assert len(b_calls) == 1, f"Expected app B to scale, got: {scale_calls}"
        assert b_calls[0][1] == 0, f"Expected app B to scale to 0, got: {b_calls[0]}"
        assert "scale-to-zero" in b_calls[0][2] or "idle" in b_calls[0][2].lower()

    def test_runtime_error_does_not_stop_other_apps(self, monkeypatch):
        """A generic RuntimeError from driver cpu_percent for one app doesn't stop others."""
        now = time.time()
        _setup_app("iso-err-a", "running",
                   {"min": 0, "max": 3, "target_concurrency": 10, "idle_seconds": 60, "cpu_percent": 80},
                   cur_instances=1, updated=now - 1000)
        _setup_app("iso-err-b", "running",
                   {"min": 0, "max": 3, "target_concurrency": 10, "idle_seconds": 60},
                   cur_instances=1, updated=now - 1000)

        controller.M.last["iso-err-a"] = now
        controller.M.last["iso-err-b"] = now - 1000  # idle
        controller._low_since.pop("iso-err-a", None)
        controller._low_since.pop("iso-err-b", None)

        scale_calls = []

        def mock_scale(name, n, reason=""):
            scale_calls.append((name, n, reason))

        class FailingDriver:
            def cpu_percent(self, inst_id):
                raise RuntimeError("driver cpu_percent error")

        monkeypatch.setattr(engine, "scale", mock_scale)
        monkeypatch.setattr(controller, "get_drivers", lambda: {"local-docker": FailingDriver()})

        controller.autoscale_tick()

        _cleanup_apps("iso-err-a", "iso-err-b")

        b_calls = [c for c in scale_calls if c[0] == "iso-err-b"]
        assert len(b_calls) == 1, f"Expected app B to scale even after app A error, got: {scale_calls}"
        assert b_calls[0][1] == 0, f"Expected app B to scale to 0, got: {b_calls[0]}"

    def test_bad_spec_json_does_not_stop_other_apps(self, monkeypatch):
        """An app with invalid spec JSON doesn't abort the loop."""
        now = time.time()
        q("insert or replace into apps(name,account_id,spec,status,provider,created,updated) values(?,?,?,?,?,?,?)",
          ("iso-bad-json", 1, "{{invalid json", "running", "local-docker", now - 1000, now))
        _setup_app("iso-good", "running",
                   {"min": 0, "max": 3, "target_concurrency": 10, "idle_seconds": 60},
                   cur_instances=1, updated=now - 1000)

        controller.M.last["iso-good"] = now - 1000  # idle
        controller._low_since.pop("iso-good", None)

        scale_calls = []

        def mock_scale(name, n, reason=""):
            scale_calls.append((name, n, reason))

        monkeypatch.setattr(engine, "scale", mock_scale)

        controller.autoscale_tick()

        _cleanup_apps("iso-bad-json", "iso-good")

        good_calls = [c for c in scale_calls if c[0] == "iso-good"]
        assert len(good_calls) == 1, f"Expected good app to scale, got: {scale_calls}"
        assert good_calls[0][1] == 0


class TestCapacityWarningRateLimiting:
    """Tests that PlatformAtCapacity warnings are logged with app name and rate-limited."""

    def test_warning_logged_with_app_name(self, monkeypatch, caplog):
        """PlatformAtCapacity warning includes the app name and instance counts."""
        now = time.time()
        _setup_app("iso-warn-app", "running",
                   {"min": 0, "max": 5, "target_concurrency": 10, "idle_seconds": 60},
                   cur_instances=2, updated=now)

        controller.M.peak["iso-warn-app"] = 100  # triggers scale-up
        controller.M.last["iso-warn-app"] = now
        controller._low_since.pop("iso-warn-app", None)
        controller._capacity_warned.pop("iso-warn-app", None)

        def mock_scale(name, n, reason=""):
            if n > 2:
                raise PlatformAtCapacity("test: no capacity available")

        monkeypatch.setattr(engine, "scale", mock_scale)

        with caplog.at_level(logging.WARNING, logger="paas.controller"):
            controller.autoscale_tick()

        _cleanup_apps("iso-warn-app")

        warnings = [r for r in caplog.records if r.levelno == logging.WARNING and "iso-warn-app" in r.message]
        assert len(warnings) >= 1, f"Expected warning with app name, got: {[r.message for r in caplog.records]}"
        msg = warnings[0].message
        assert "PlatformAtCapacity" in msg
        assert "iso-warn-app" in msg
        assert "cur=" in msg or "requested" in msg

    def test_warning_rate_limited(self, monkeypatch, caplog):
        """PlatformAtCapacity warnings are rate-limited to once per app per ~60s."""
        now = time.time()
        _setup_app("iso-rate-app", "running",
                   {"min": 0, "max": 5, "target_concurrency": 10, "idle_seconds": 60},
                   cur_instances=1, updated=now)

        controller.M.peak["iso-rate-app"] = 100
        controller.M.last["iso-rate-app"] = now
        controller._low_since.pop("iso-rate-app", None)
        controller._capacity_warned["iso-rate-app"] = now - 30  # warned 30s ago (within 60s window)

        def mock_scale(name, n, reason=""):
            if n > 1:
                raise PlatformAtCapacity("test: no capacity")

        monkeypatch.setattr(engine, "scale", mock_scale)

        with caplog.at_level(logging.WARNING, logger="paas.controller"):
            controller.autoscale_tick()

        _cleanup_apps("iso-rate-app")

        warnings = [r for r in caplog.records if r.levelno == logging.WARNING and "iso-rate-app" in r.message]
        assert len(warnings) == 0, f"Warning should be rate-limited, got: {[r.message for r in warnings]}"

    def test_warning_logged_after_rate_limit_expires(self, monkeypatch, caplog):
        """PlatformAtCapacity warning is logged again after the rate-limit window expires."""
        now = time.time()
        _setup_app("iso-rate2-app", "running",
                   {"min": 0, "max": 5, "target_concurrency": 10, "idle_seconds": 60},
                   cur_instances=1, updated=now)

        controller.M.peak["iso-rate2-app"] = 100
        controller.M.last["iso-rate2-app"] = now
        controller._low_since.pop("iso-rate2-app", None)
        controller._capacity_warned["iso-rate2-app"] = now - 120  # warned 120s ago (outside 60s window)

        def mock_scale(name, n, reason=""):
            if n > 1:
                raise PlatformAtCapacity("test: no capacity")

        monkeypatch.setattr(engine, "scale", mock_scale)

        with caplog.at_level(logging.WARNING, logger="paas.controller"):
            controller.autoscale_tick()

        _cleanup_apps("iso-rate2-app")

        warnings = [r for r in caplog.records if r.levelno == logging.WARNING and "iso-rate2-app" in r.message]
        assert len(warnings) >= 1, f"Expected warning after rate-limit expired, got: {[r.message for r in caplog.records]}"


class TestLowSinceStatePreservation:
    """Tests that _low_since state for other apps is not affected by one app's failure."""

    def test_low_since_preserved_for_other_apps_on_capacity_error(self, monkeypatch):
        """_low_since state for app B is preserved when app A raises PlatformAtCapacity."""
        now = time.time()
        _setup_app("iso-fail-app", "running",
                   {"min": 0, "max": 5, "target_concurrency": 10, "idle_seconds": 60},
                   cur_instances=1, updated=now)
        _setup_app("iso-cooldown-app", "running",
                   {"min": 0, "max": 5, "target_concurrency": 10, "idle_seconds": 60},
                   cur_instances=3, updated=now)

        controller.M.peak["iso-fail-app"] = 100  # triggers scale-up attempt that will fail
        controller.M.last["iso-fail-app"] = now
        controller.M.peak["iso-cooldown-app"] = 5  # want = 1, cur = 3, so want < cur (scale down)
        controller.M.last["iso-cooldown-app"] = now
        cooldown_start = now - 5  # been in cooldown for 5s (less than 15s threshold)
        controller._low_since["iso-cooldown-app"] = cooldown_start
        controller._capacity_warned.pop("iso-fail-app", None)

        scale_calls = []

        def mock_scale(name, n, reason=""):
            if name == "iso-fail-app" and n > 1:
                raise PlatformAtCapacity("test: no capacity")
            scale_calls.append((name, n, reason))

        monkeypatch.setattr(engine, "scale", mock_scale)

        controller.autoscale_tick()

        after_low_since = controller._low_since.get("iso-cooldown-app")

        _cleanup_apps("iso-fail-app", "iso-cooldown-app")

        assert after_low_since == cooldown_start, \
            f"_low_since for cooldown app should be preserved, was {cooldown_start}, now {after_low_since}"
        cooldown_calls = [c for c in scale_calls if c[0] == "iso-cooldown-app"]
        assert len(cooldown_calls) == 0, \
            f"App in cooldown (< 15s) should not scale yet, got: {cooldown_calls}"


class TestNormalPathUnchanged:
    """Tests that the normal autoscale path still works correctly."""

    def test_scale_up_works_normally(self, monkeypatch):
        """Normal scale-up path works when no exceptions occur."""
        now = time.time()
        _setup_app("iso-normal-up", "running",
                   {"min": 0, "max": 5, "target_concurrency": 10, "idle_seconds": 60},
                   cur_instances=1, updated=now)

        controller.M.peak["iso-normal-up"] = 50  # want = ceil(50/10) = 5
        controller.M.last["iso-normal-up"] = now
        controller._low_since.pop("iso-normal-up", None)

        scale_calls = []

        def mock_scale(name, n, reason=""):
            scale_calls.append((name, n, reason))

        monkeypatch.setattr(engine, "scale", mock_scale)

        controller.autoscale_tick()

        _cleanup_apps("iso-normal-up")

        calls = [c for c in scale_calls if c[0] == "iso-normal-up"]
        assert len(calls) == 1
        assert calls[0][1] == 5  # scale up to max
        assert "autoscale up" in calls[0][2]

    def test_scale_down_works_normally(self, monkeypatch):
        """Normal scale-down path works when no exceptions occur."""
        now = time.time()
        _setup_app("iso-normal-down", "running",
                   {"min": 0, "max": 5, "target_concurrency": 10, "idle_seconds": 60},
                   cur_instances=3, updated=now - 1000)

        controller.M.peak["iso-normal-down"] = 5  # want = ceil(5/10) = 1
        controller.M.last["iso-normal-down"] = now
        controller._low_since["iso-normal-down"] = now - 20  # been low for 20s (> 15s cooldown)

        scale_calls = []

        def mock_scale(name, n, reason=""):
            scale_calls.append((name, n, reason))

        monkeypatch.setattr(engine, "scale", mock_scale)

        controller.autoscale_tick()

        _cleanup_apps("iso-normal-down")

        calls = [c for c in scale_calls if c[0] == "iso-normal-down"]
        assert len(calls) == 1
        assert calls[0][1] == 1  # scale down to 1
        assert "autoscale down" in calls[0][2]

    def test_scale_to_zero_works_normally(self, monkeypatch):
        """Scale-to-zero works when idle and no exceptions occur."""
        now = time.time()
        _setup_app("iso-normal-zero", "running",
                   {"min": 0, "max": 3, "target_concurrency": 10, "idle_seconds": 60},
                   cur_instances=1, updated=now - 1000)

        controller.M.peak["iso-normal-zero"] = 0
        controller.M.last["iso-normal-zero"] = now - 1000  # idle for 1000s
        controller._low_since.pop("iso-normal-zero", None)

        scale_calls = []

        def mock_scale(name, n, reason=""):
            scale_calls.append((name, n, reason))

        monkeypatch.setattr(engine, "scale", mock_scale)

        controller.autoscale_tick()

        _cleanup_apps("iso-normal-zero")

        calls = [c for c in scale_calls if c[0] == "iso-normal-zero"]
        assert len(calls) == 1
        assert calls[0][1] == 0
        assert "scale-to-zero" in calls[0][2]
