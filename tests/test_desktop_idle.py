from api.desktop_idle import DesktopActivity, start


def test_idle_waits_for_requests_and_jobs_and_health_does_not_renew():
    now = [0.0]
    activity = DesktopActivity(180, clock=lambda: now[0])
    now[0] = 181
    activity.enter('/health')
    assert not activity.expired()
    activity.leave()
    assert activity.expired()
    assert not activity.expired(busy=True)
    activity.enter('/desk/session/heartbeat')
    activity.leave()
    assert not activity.expired()
    now[0] += 181
    assert activity.expired()


def test_idle_exit_requires_desktop_opt_in(monkeypatch):
    monkeypatch.delenv('FINDING_ALPHAS_DESKTOP_IDLE_SECONDS', raising=False)
    assert not start(DesktopActivity(), lambda: False).is_set()


def test_cloud_watchdog_exits_before_starting_runtime(monkeypatch, tmp_path):
    from scripts import background_manager
    marker = tmp_path / '.cache' / 'manager' / 'cloud_authority.json'
    marker.parent.mkdir(parents=True)
    marker.write_text('{}')
    monkeypatch.setattr(background_manager, 'ROOT', tmp_path)
    assert background_manager.main() is None
