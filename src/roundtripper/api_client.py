"""Confluence API client for roundtripper.

Adapted from confluence-markdown-exporter by Sebastian Penhouet.
https://github.com/Spenhouet/confluence-markdown-exporter
"""

import logging
from typing import Any

from atlassian import Confluence as ConfluenceApiSdk

from roundtripper.config import ApiDetails
from roundtripper.config_store import get_settings

#: Logger instance.
LOGGER = logging.getLogger(__name__)


def check_connection(client: ConfluenceApiSdk) -> None:
    """Fetch one space to verify the connection.

    Confluence Cloud has removed the v1 space endpoints, so v2 is used there.

    Parameters
    ----------
    client
        Confluence API client.
    """
    if client.cloud:
        client.get("api/v2/spaces", params={"limit": 1})
    else:
        client.get_all_spaces(limit=1)


def fetch_space(client: ConfluenceApiSdk, space_key: str) -> dict[str, Any]:
    """Fetch a space with its homepage, in the shape of the v1 API.

    Parameters
    ----------
    client
        Confluence API client.
    space_key
        The space key.

    Returns
    -------
    dict[str, Any]
        Space data with ``key``, ``name`` and ``homepage``.

    Raises
    ------
    ValueError
        If the space does not exist or is not visible to the user.
    """
    if not client.cloud:
        space_data = client.get_space(space_key, expand="homepage")
        assert isinstance(space_data, dict)  # atlassian SDK return type is too broad
        return space_data

    response = client.get("api/v2/spaces", params={"keys": space_key, "limit": 1})
    assert isinstance(response, dict)  # atlassian SDK return type is too broad
    results = response.get("results", [])
    if not results:
        msg = f"Space not found or not visible: {space_key}"
        raise ValueError(msg)
    space = results[0]
    homepage_id = space.get("homepageId")
    return {
        "key": space["key"],
        "name": space["name"],
        "homepage": {"id": homepage_id} if homepage_id else None,
    }


class ConfluenceClientFactory:
    """Factory for creating authenticated Confluence API clients with retry config."""

    def __init__(self, connection_config: dict[str, Any]) -> None:
        """Initialize the factory with connection configuration.

        Parameters
        ----------
        connection_config
            Connection configuration dictionary with retry/timeout settings.
        """
        self.connection_config = connection_config

    def create(self, auth: ApiDetails) -> ConfluenceApiSdk:
        """Create an authenticated Confluence client.

        Parameters
        ----------
        auth
            API details including URL and credentials.

        Returns
        -------
        ConfluenceApiSdk
            Authenticated Confluence API client.

        Raises
        ------
        ConnectionError
            If the connection to Confluence fails.
        """
        try:
            LOGGER.debug("Creating Confluence API client for URL: %s", str(auth.url))

            # Determine authentication method for logging
            if auth.pat:
                LOGGER.debug("Using Personal Access Token (PAT) authentication")
            elif auth.api_token:
                LOGGER.debug("Using Basic authentication (username + API token)")

            instance = ConfluenceApiSdk(
                url=str(auth.url),
                username=auth.username.get_secret_value() if auth.api_token else None,
                password=auth.api_token.get_secret_value() if auth.api_token else None,
                token=auth.pat.get_secret_value() if auth.pat else None,
                **self.connection_config,
            )
            # Test connection
            LOGGER.debug("Testing connection by fetching space list...")
            check_connection(instance)
            LOGGER.debug("Connection test successful")
        except Exception as e:
            LOGGER.error("Confluence connection failed: %s", e)
            msg = f"Confluence connection failed: {e}"
            raise ConnectionError(msg) from e
        return instance


def get_confluence_client() -> ConfluenceApiSdk:
    """Get an authenticated Confluence API client using current settings.

    Returns
    -------
    ConfluenceApiSdk
        Authenticated Confluence API client.

    Raises
    ------
    ConnectionError
        If the connection to Confluence fails.
    """
    LOGGER.debug("Loading Confluence settings from configuration")
    settings = get_settings()
    auth = settings.auth.confluence
    connection_config = settings.connection_config.model_dump()

    LOGGER.debug("Initializing Confluence API client")
    return ConfluenceClientFactory(connection_config).create(auth)
