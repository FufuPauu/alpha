

import pytest


@pytest.fixture
def forecast_scenario(monkeypatch):
    """Fixed positive forecast for legacy execution scenarios, separate from model tests."""
    from finding_alphas.portfolio import manager
    def forecast(snapshot, filters, bundle, clock):
        return dict(status="APPROVED",horizons={"21":dict(approval_state="APPROVED",sessions=21,
            model_id="simulated",available_at=clock.isoformat(),mean_total_return=.05,parameter_standard_error=.001)})
    monkeypatch.setattr(manager,"economic_forecast",forecast)
