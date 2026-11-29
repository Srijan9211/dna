"""ShotGrid identity rules behind sudo_as_login, and per-user connection reuse."""

from __future__ import annotations

import base64
import json
from unittest import mock

import pytest

from dna.auth_providers.shotgrid_auth_provider import ShotgridAuthProvider
from dna.prodtrack_providers.prodtrack_provider_base import UserScopedProviderPool


class _Response:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


def _jwt(claims):
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode()
    return f"aaa.{payload.rstrip('=')}.ccc"


def _user(login="artist", status="act"):
    attributes = {"login": login, "email": "artist@studio.com", "name": "Artist"}
    if status is not None:
        attributes["sg_status_list"] = status
    return _Response(200, {"data": {"id": 42, "attributes": attributes}})


def _provider(http):
    return ShotgridAuthProvider(
        site_url="https://example.shotgunstudio.com", http_client=http
    )


def test_login_is_never_derived_from_email():
    http = mock.Mock()
    http.get.return_value = _user(login=None)
    with pytest.raises(ValueError, match="missing email or login"):
        _provider(http).validate_token("opaque-token")


def test_inactive_account_is_refused():
    http = mock.Mock()
    http.get.return_value = _user(status="dis")
    with pytest.raises(ValueError, match="not active"):
        _provider(http).validate_token("opaque-token")


def test_generic_sub_claim_is_not_trusted():
    http = mock.Mock()
    http.get.return_value = _user()
    _provider(http).validate_token(_jwt({"sub": "999"}))
    assert "/human_users/999" not in http.get.call_args.args[0]


def test_user_claim_trusted_only_for_human_user():
    http = mock.Mock()
    http.get.return_value = _user()
    _provider(http).validate_token(_jwt({"user": {"type": "ApiUser", "id": 5}}))
    assert "/human_users/5" not in http.get.call_args.args[0]


def test_human_user_claim_is_used():
    http = mock.Mock()
    http.get.return_value = _user()
    _provider(http).validate_token(_jwt({"user": {"type": "HumanUser", "id": 187}}))
    assert "/human_users/187" in http.get.call_args.args[0]


def test_login_never_falls_back_to_typed_username():
    http = mock.Mock()
    http.post.return_value = _Response(
        200, {"access_token": "opaque", "refresh_token": "r", "expires_in": 600}
    )
    http.get.return_value = _Response(200, {"data": []})
    with pytest.raises(ValueError):
        _provider(http).authenticate("artist", "secret")
    assert all("filter[login]" not in c.args[0] for c in http.get.call_args_list)


def test_pool_reuses_connections_per_user():
    created = []
    pool = UserScopedProviderPool(lambda login: created.append(login) or mock.Mock())
    with pool.acquire("artist") as first:
        pass
    with pool.acquire("artist") as second:
        pass
    assert first is second
    assert created == ["artist"]


def test_pool_keeps_users_apart_and_never_shares_concurrently():
    pool = UserScopedProviderPool(lambda login: mock.Mock(login=login))
    with pool.acquire("artist") as a, pool.acquire("artist") as b:
        assert a is not b
    with pool.acquire("lead") as lead:
        assert lead.login == "lead"


def test_pool_discards_connection_after_failure():
    pool = UserScopedProviderPool(lambda login: mock.Mock())
    with pytest.raises(RuntimeError):
        with pool.acquire("artist") as failed:
            raise RuntimeError("request failed")
    with pool.acquire("artist") as fresh:
        assert fresh is not failed


def test_pool_requires_login():
    pool = UserScopedProviderPool(lambda login: mock.Mock())
    with pytest.raises(ValueError):
        with pool.acquire(""):
            pass
