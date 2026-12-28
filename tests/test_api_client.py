"""Tests for API client factory."""

from unittest.mock import MagicMock, call, patch

import pytest
from atlassian.rest_client import AtlassianRestAPI
from pydantic import AnyHttpUrl, SecretStr

from roundtripper.api_client import (
    ConfluenceClientFactory,
    check_connection,
    fetch_space,
    get_confluence_client,
)
from roundtripper.config import ApiDetails


class TestConfluenceClientFactory:
    """Tests for ConfluenceClientFactory."""

    def test_create_with_token_auth(self) -> None:
        """Test creating client with token (username + API token) authentication."""
        auth = ApiDetails(
            url=AnyHttpUrl("https://example.atlassian.net/wiki"),
            username=SecretStr("user@example.com"),
            api_token=SecretStr("test-token"),
        )
        connection_config: dict[str, int | bool | list[int]] = {
            "timeout": 30,
            "backoff_and_retry": True,
        }
        factory = ConfluenceClientFactory(connection_config)

        with patch("roundtripper.api_client.ConfluenceApiSdk") as mock_confluence_class:
            mock_client = MagicMock()
            mock_confluence_class.return_value = mock_client

            result = factory.create(auth)

            assert result is mock_client
            mock_confluence_class.assert_called_once_with(
                url="https://example.atlassian.net/wiki",
                username="user@example.com",
                password="test-token",
                token=None,
                **connection_config,
            )

    def test_create_with_pat_auth(self) -> None:
        """Test creating client with PAT authentication."""
        auth = ApiDetails(
            url=AnyHttpUrl("https://confluence.example.com"),
            pat=SecretStr("pat-token-123"),
        )
        connection_config: dict[str, int | bool | list[int]] = {"timeout": 30}
        factory = ConfluenceClientFactory(connection_config)

        with patch("roundtripper.api_client.ConfluenceApiSdk") as mock_confluence_class:
            mock_client = MagicMock()
            mock_confluence_class.return_value = mock_client

            result = factory.create(auth)

            assert result is mock_client
            # AnyHttpUrl adds trailing slash to URLs without path
            mock_confluence_class.assert_called_once_with(
                url="https://confluence.example.com/",
                username=None,
                password=None,
                token="pat-token-123",
                **connection_config,
            )

    def test_create_raises_connection_error(self) -> None:
        """Test that connection errors are raised properly."""
        auth = ApiDetails(
            url=AnyHttpUrl("https://example.com"),
            pat=SecretStr("token"),
        )
        factory = ConfluenceClientFactory({})

        with patch("roundtripper.api_client.ConfluenceApiSdk") as mock_confluence_class:
            mock_client = MagicMock()
            mock_client.cloud = False
            mock_client.get_all_spaces.side_effect = Exception("Network error")
            mock_confluence_class.return_value = mock_client

            with pytest.raises(ConnectionError, match="Confluence connection failed"):
                factory.create(auth)

    def test_cloud_client_uses_v1_space_endpoint(self) -> None:
        """Test that an Atlassian Cloud client looks up spaces by key via the v1 REST API.

        atlassian-python-api 5.x routes ``*.atlassian.net`` URLs to a Cloud v2 client whose
        ``get_space`` requests ``spaces/<id>`` and 404s for a space key (#31).
        """
        auth = ApiDetails(
            url=AnyHttpUrl("https://example.atlassian.net/"),
            username=SecretStr("user@example.com"),
            api_token=SecretStr("test-token"),
        )

        with patch.object(AtlassianRestAPI, "get", return_value={"results": []}) as mock_get:
            client = ConfluenceClientFactory({}).create(auth)
            client.get_space("MGMBI", expand="homepage")

        path = mock_get.call_args.args[0]
        assert path == "rest/api/space/MGMBI"


def _cloud_client() -> MagicMock:
    client = MagicMock()
    client.cloud = True
    return client


class TestSpaceEndpoints:
    """Tests for the space lookups, which differ between Cloud and Server."""

    def test_cloud_client_uses_v2_space_endpoint(self) -> None:
        """Test that a real Atlassian Cloud client never calls the removed v1 space endpoints.

        This also fails with atlassian-python-api 5.x, whose Cloud client has other paths (#31).
        """
        auth = ApiDetails(
            url=AnyHttpUrl("https://example.atlassian.net/"),
            username=SecretStr("user@example.com"),
            api_token=SecretStr("test-token"),
        )
        response = {"results": [{"key": "MGMBI", "name": "Test", "homepageId": "7"}]}

        with patch.object(AtlassianRestAPI, "get", return_value=response) as mock_get:
            client = ConfluenceClientFactory({}).create(auth)
            space = fetch_space(client, "MGMBI")

        assert client.url == "https://example.atlassian.net/wiki"
        assert mock_get.call_args_list == [
            call("api/v2/spaces", params={"limit": 1}),
            call("api/v2/spaces", params={"keys": "MGMBI", "limit": 1}),
        ]
        assert space == {"key": "MGMBI", "name": "Test", "homepage": {"id": "7"}}

    def test_cloud_space_without_homepage(self) -> None:
        """Test that a Cloud space without homepage has none in the result."""
        client = _cloud_client()
        client.get.return_value = {"results": [{"key": "A", "name": "B", "homepageId": None}]}

        assert fetch_space(client, "A")["homepage"] is None

    def test_cloud_space_not_found(self) -> None:
        """Test that an unknown Cloud space raises a clear error."""
        client = _cloud_client()
        client.get.return_value = {"results": []}

        with pytest.raises(ValueError, match="Space not found or not visible: NOPE"):
            fetch_space(client, "NOPE")

    def test_server_uses_v1_space_endpoints(self) -> None:
        """Test that Confluence Server and Data Center keep the v1 endpoints."""
        client = MagicMock()
        client.cloud = False
        client.get_space.return_value = {"key": "A"}

        check_connection(client)

        assert fetch_space(client, "A") == {"key": "A"}
        client.get_all_spaces.assert_called_once_with(limit=1)
        client.get_space.assert_called_once_with("A", expand="homepage")
        client.get.assert_not_called()


class TestGetConfluenceClient:
    """Tests for get_confluence_client function."""

    def test_returns_client_when_settings_valid(self) -> None:
        """Test that client is returned when settings are valid."""
        with (
            patch("roundtripper.api_client.get_settings") as mock_get_settings,
            patch("roundtripper.api_client.ConfluenceApiSdk") as mock_confluence_class,
        ):
            mock_settings = MagicMock()
            mock_settings.auth.confluence = ApiDetails(
                url=AnyHttpUrl("https://example.com"),
                pat=SecretStr("token"),
            )
            mock_settings.connection_config.model_dump.return_value = {}
            mock_get_settings.return_value = mock_settings

            mock_client = MagicMock()
            mock_confluence_class.return_value = mock_client

            result = get_confluence_client()

            assert result is mock_client
