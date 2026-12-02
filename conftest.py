"""Test-wide default: run as the Admin PC (full access), as the dashboard tests were written. Licence and
User-access behaviour is tested explicitly in test_licence.py / test_dashboard_access.py, which opt out."""
import pytest

import licence

ADMIN = dict(role='admin', tabs=list(licence.ALL_TABS), agents=None, agent_rules=None, name='Admin')


@pytest.fixture(autouse=True)
def _admin_access(monkeypatch, request):
    if request.module.__name__ in ('test_licence', 'test_dashboard_access', 'test_licence_sync'):
        return
    monkeypatch.setattr(licence, 'access', lambda *a, **k: dict(ADMIN))
