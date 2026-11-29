"""with_auth on every protected endpoint, the token checked on each request,
and the signed-in user's login used as sudo_as_login."""

from __future__ import annotations

from unittest import mock

import pytest
from auth_helpers import is_auth_protected
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from dna.auth_providers.auth_provider_base import AuthPrincipal, AuthProviderBase

ARTIST = AuthPrincipal(email="artist@studio.com", login="artist", provider="shotgrid")
HEADERS = {"Authorization": "Bearer sg-token", "X-User-Id": "artist@studio.com"}

PUBLIC_ROUTES = {
    ("GET", "/"),
    ("GET", "/health"),
    ("POST", "/test/broadcast-transcript"),
    ("GET", "/api/mock-thumbnails/{version_id}"),
    ("GET", "/version-statuses"),
    ("GET", "/transcription/extension/health"),
    ("POST", "/auth/login"),
    ("POST", "/auth/refresh"),
}


class _StubAuthProvider(AuthProviderBase):
    """Real base-class identity check; ShotGrid validation is a mock."""

    provider_name = "shotgrid"

    def __init__(self):
        self.validate = mock.Mock(return_value=ARTIST)

    def validate_token(self, token):
        return self.validate(token)


@pytest.fixture
def app():
    from main import app as fastapi_app

    yield fastapi_app
    fastapi_app.dependency_overrides.clear()


@pytest.fixture
def client(app):
    return TestClient(app)


@pytest.fixture
def shotgrid_auth(app, monkeypatch):
    from main import get_auth_provider_cached

    monkeypatch.setenv("AUTH_PROVIDER", "shotgrid")
    monkeypatch.setenv("PRODTRACK_PROVIDER", "shotgrid")
    provider = _StubAuthProvider()
    app.dependency_overrides[get_auth_provider_cached] = lambda: provider
    return provider


@pytest.fixture
def script_provider(app):
    from main import get_prodtrack_provider_cached

    provider = mock.MagicMock(name="script_provider")
    app.dependency_overrides[get_prodtrack_provider_cached] = lambda: provider
    return provider


@pytest.fixture
def user_providers(monkeypatch):
    """Record the sudo login of every user-scoped provider created."""
    import main

    created = {}

    def factory(sudo_login=None):
        created.setdefault(sudo_login, mock.MagicMock(name=f"as-{sudo_login}"))
        return created[sudo_login]

    monkeypatch.setattr(main, "get_prodtrack_provider", factory)
    main.get_user_provider_pool.cache_clear()
    yield created
    main.get_user_provider_pool.cache_clear()


def test_every_non_public_route_is_wrapped_with_auth(app):
    unprotected = sorted(
        f"{method} {route.path}"
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in route.methods
        if (method, route.path) not in PUBLIC_ROUTES
        and not is_auth_protected(route.endpoint)
    )
    assert not unprotected, f"Routes missing @with_auth: {unprotected}"


def test_with_auth_rejects_missing_token(client, shotgrid_auth):
    assert client.get("/models").status_code == 401


def test_with_auth_rejects_mismatched_identity(client, shotgrid_auth):
    response = client.get(
        "/models",
        headers={"Authorization": "Bearer sg-token", "X-User-Id": "x@studio.com"},
    )
    assert response.status_code == 403


def test_with_auth_rejects_token_shotgrid_refuses(client, shotgrid_auth):
    shotgrid_auth.validate.side_effect = ValueError("Token Expired")
    assert client.get("/auth/me", headers=HEADERS).status_code == 401


def test_token_checked_with_shotgrid_on_every_request(client, shotgrid_auth):
    for _ in range(3):
        assert client.get("/auth/me", headers=HEADERS).status_code == 200
    assert shotgrid_auth.validate.call_count == 3


def test_requests_run_as_signed_in_user(
    client, shotgrid_auth, script_provider, user_providers
):
    from dna.models.entity import Version

    user_providers["artist"] = mock.MagicMock()
    user_providers["artist"].get_entity.return_value = Version(id="7", name="v7")
    assert client.get("/version/7", headers=HEADERS).status_code == 200
    user_providers["artist"].get_entity.assert_called_once()
    script_provider.get_entity.assert_not_called()


def test_missing_login_is_refused(
    client, shotgrid_auth, script_provider, user_providers
):
    shotgrid_auth.validate.return_value = AuthPrincipal(
        email="artist@studio.com", login="", provider="shotgrid"
    )
    assert client.get("/version/7", headers=HEADERS).status_code == 401
    script_provider.get_entity.assert_not_called()
    assert user_providers == {}


def test_other_auth_providers_keep_script_account(
    client, monkeypatch, script_provider, user_providers
):
    from dna.models.entity import Version

    monkeypatch.setenv("AUTH_PROVIDER", "none")
    script_provider.get_entity.return_value = Version(id="7", name="v7")
    assert client.get("/version/7").status_code == 200
    assert user_providers == {}


def test_version_statuses_stay_public(
    client, shotgrid_auth, script_provider, user_providers
):
    script_provider.get_version_statuses.return_value = []
    assert client.get("/version-statuses").status_code == 200
    assert user_providers == {}
