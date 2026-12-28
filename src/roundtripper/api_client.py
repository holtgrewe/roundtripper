"""Confluence API client for roundtripper.

Adapted from confluence-markdown-exporter by Sebastian Penhouet.
https://github.com/Spenhouet/confluence-markdown-exporter
"""

import logging
from typing import Any
from urllib.parse import parse_qs, urlparse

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


def _get_dict(
    client: ConfluenceApiSdk, path: str, params: dict[str, Any] | None = None
) -> dict[str, Any]:
    response = client.get(path, params=params)
    assert isinstance(response, dict)  # atlassian SDK return type is too broad
    return response


def _get_all_v2(client: ConfluenceApiSdk, path: str) -> list[dict[str, Any]]:
    """Fetch all results of a paginated v2 endpoint."""
    params: dict[str, Any] = {"limit": 100}
    results: list[dict[str, Any]] = []
    while True:
        response = _get_dict(client, path, params)
        results.extend(response.get("results", []))
        next_link = response.get("_links", {}).get("next")
        if not next_link:
            return results
        params = {**params, "cursor": parse_qs(urlparse(next_link).query)["cursor"][0]}


def _version_to_v1(version: dict[str, Any]) -> dict[str, Any]:
    return {
        "number": version["number"],
        "when": version.get("createdAt", ""),
        "message": version.get("message", ""),
        "by": {"accountId": version.get("authorId") or ""},
    }


def fetch_page_content(client: ConfluenceApiSdk, page_id: int) -> dict[str, Any]:
    """Fetch title, version and storage body of a page, in the shape of the v1 API.

    Parameters
    ----------
    client
        Confluence API client.
    page_id
        The page ID.

    Returns
    -------
    dict[str, Any]
        Page data with ``version`` and ``body.storage``.
    """
    if not client.cloud:
        page_data = client.get_page_by_id(page_id, expand="body.storage,version")
        assert isinstance(page_data, dict)  # atlassian SDK return type is too broad
        return page_data

    page = _get_dict(client, f"api/v2/pages/{page_id}", {"body-format": "storage"})
    return {
        "id": page["id"],
        "type": "page",
        "status": page["status"],
        "title": page["title"],
        "spaceId": page["spaceId"],
        "version": _version_to_v1(page["version"]),
        "body": {"storage": page["body"]["storage"]},
    }


def fetch_page(client: ConfluenceApiSdk, page_id: int) -> dict[str, Any]:
    """Fetch a page with body, ancestors and space, in the shape of the v1 API.

    On Confluence Cloud, only the storage body is fetched, and no labels.

    Parameters
    ----------
    client
        Confluence API client.
    page_id
        The page ID.

    Returns
    -------
    dict[str, Any]
        Page data.
    """
    if not client.cloud:
        page_data = client.get_page_by_id(
            page_id,
            expand="body.storage,body.view,body.export_view,body.editor2,"
            "metadata.labels,ancestors,version,space",
        )
        assert isinstance(page_data, dict)  # atlassian SDK return type is too broad
        return page_data

    page = fetch_page_content(client, page_id)
    space = _get_dict(client, f"api/v2/spaces/{page['spaceId']}")
    ancestors = _get_all_v2(client, f"api/v2/pages/{page_id}/ancestors")
    return {
        **page,
        "space": {"id": space["id"], "key": space["key"], "name": space["name"]},
        "ancestors": [{"id": a["id"], "type": a["type"]} for a in ancestors],
    }


def fetch_page_title(client: ConfluenceApiSdk, page_id: int) -> str:
    """Fetch the title of a page.

    Parameters
    ----------
    client
        Confluence API client.
    page_id
        The page ID.

    Returns
    -------
    str
        The title, or a placeholder if the response has none.
    """
    if client.cloud:
        page_data = _get_dict(client, f"api/v2/pages/{page_id}")
    else:
        response = client.get_page_by_id(page_id, expand="")
        assert isinstance(response, dict)  # atlassian SDK return type is too broad
        page_data = response
    return page_data.get("title", f"Page-{page_id}")


def fetch_attachments(client: ConfluenceApiSdk, page_id: int) -> list[dict[str, Any]]:
    """Fetch the metadata of all attachments of a page, in the shape of the v1 API.

    Parameters
    ----------
    client
        Confluence API client.
    page_id
        The page ID.

    Returns
    -------
    list[dict[str, Any]]
        Attachment metadata.
    """
    if client.cloud:
        return [
            {
                "id": att["id"],
                "type": "attachment",
                "status": att["status"],
                "title": att["title"],
                "version": _version_to_v1(att["version"]),
                "extensions": {
                    "mediaType": att.get("mediaType", ""),
                    "fileSize": att.get("fileSize", 0),
                    "comment": att.get("comment", ""),
                    "fileId": att.get("fileId", ""),
                },
                "_links": {"download": att["downloadLink"]},
            }
            for att in _get_all_v2(client, f"api/v2/pages/{page_id}/attachments")
        ]

    limit = 50
    attachments: list[dict[str, Any]] = []
    while True:
        response = client.get_attachments_from_content(
            page_id, start=len(attachments), limit=limit, expand="version"
        )
        assert isinstance(response, dict)  # atlassian SDK return type is too broad
        results = response.get("results", [])
        attachments.extend(results)
        if not results or response.get("size", 0) < limit:
            return attachments


def update_page(
    client: ConfluenceApiSdk,
    page_id: int,
    *,
    title: str,
    body: str,
    message: str,
    base_version: int,
) -> None:
    """Write a new version of a page.

    Parameters
    ----------
    client
        Confluence API client.
    page_id
        The page ID.
    title
        The page title.
    body
        New content in storage format.
    message
        Version comment.
    base_version
        The version being replaced. Confluence Cloud rejects the update if the page has
        moved on since; the SDK looks up the version itself on Confluence Server.
    """
    if not client.cloud:
        client.update_page(
            page_id=page_id, title=title, body=body, type="page", version_comment=message
        )
        return

    client.put(
        f"api/v2/pages/{page_id}",
        data={
            "id": str(page_id),
            "status": "current",
            "title": title,
            "body": {"representation": "storage", "value": body},
            "version": {"number": base_version + 1, "message": message},
        },
    )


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
