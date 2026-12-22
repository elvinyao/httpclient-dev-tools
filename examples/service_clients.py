"""Example clients for Jira, Confluence and Mattermost.

Copy what you need into your application; this file is not part of the
installed package. The Jira and Confluence paths and the bearer token (personal
access token) are those of Server/Data Center. Cloud uses other paths and basic
authentication with an email address and API token.
"""

from __future__ import annotations

import time
from typing import Any, Optional
from urllib.parse import quote

import requests
from requests.auth import AuthBase

from resilient_http_client import ApiServerError, ApiTransportError, BaseApiClient


class BearerAuth(AuthBase):
    """Send a bearer token. Unlike a plain header, .netrc cannot replace it."""

    def __init__(self, token: str) -> None:
        self._token = token

    def __call__(self, request: requests.PreparedRequest) -> requests.PreparedRequest:
        request.headers["Authorization"] = f"Bearer {self._token}"
        return request


def _segment(value: str) -> str:
    """Escape one path segment so that input such as ``../x`` stays inside it."""

    return quote(value, safe="")


class JiraClient(BaseApiClient):
    service_name = "jira"
    request_id_headers = ("X-AREQUESTID",)

    def __init__(self, base_url: str, token: str, **kwargs: Any) -> None:
        super().__init__(base_url, auth=BearerAuth(token), **kwargs)

    def parse_error_message(self, response: requests.Response) -> str:
        body = response.json()
        messages = list(body.get("errorMessages") or [])
        messages += [f"{field}: {message}" for field, message in (body.get("errors") or {}).items()]
        return "; ".join(messages)

    def get_issue(self, key: str) -> dict[str, Any]:
        issue: dict[str, Any] = self.request_json("GET", f"/rest/api/2/issue/{_segment(key)}")
        return issue

    def search(self, jql: str, *, max_results: int = 50) -> list[dict[str, Any]]:
        # A read-only POST, so declare it safe to retry.
        body = {"jql": jql, "maxResults": max_results}
        issues: list[dict[str, Any]] = self.request_json("POST", "/rest/api/2/search", json=body, retry=True)["issues"]
        return issues

    def create_issue(self, fields: dict[str, Any]) -> dict[str, Any]:
        # Not idempotent: retried automatically only if nothing was sent.
        issue: dict[str, Any] = self.request_json("POST", "/rest/api/2/issue", json={"fields": fields})
        return issue

    def ensure_issue(
        self, fields: dict[str, Any], *, external_label: str, attempts: int = 3, delay: float = 5.0
    ) -> dict[str, Any]:
        """Create an issue unless one with ``external_label`` already exists.

        This is the manual retry for a write without an idempotency key: after
        an unclear failure, look for the result before trying again. The label
        must be unique per issue. Jira's search index lags slightly behind, so
        ``delay`` lowers the risk of a duplicate but cannot rule it out.
        """

        if not external_label.replace("-", "").replace("_", "").isalnum():
            raise ValueError("external_label may only contain letters, digits, '-' and '_'")
        labelled = {**fields, "labels": [*fields.get("labels", []), external_label]}

        last_error: Optional[Exception] = None
        for attempt in range(attempts):
            if attempt:
                time.sleep(delay * 2 ** (attempt - 1))
            existing = self.search(f'labels = "{external_label}"', max_results=1)
            if existing:
                return existing[0]
            try:
                return self.create_issue(labelled)
            except (ApiTransportError, ApiServerError) as error:
                last_error = error
        raise last_error or ValueError("attempts must be at least 1")


class ConfluenceClient(BaseApiClient):
    service_name = "confluence"
    request_id_headers = ("X-AREQUESTID",)

    def __init__(self, base_url: str, token: str, **kwargs: Any) -> None:
        super().__init__(base_url, auth=BearerAuth(token), **kwargs)

    def parse_error_message(self, response: requests.Response) -> str:
        return str(response.json()["message"])

    def get_page(self, page_id: str) -> dict[str, Any]:
        page: dict[str, Any] = self.request_json(
            "GET", f"/rest/api/content/{_segment(page_id)}", params={"expand": "body.storage,version"}
        )
        return page

    def update_page(self, page_id: str, *, title: str, storage: str, next_version: int) -> dict[str, Any]:
        # The version number makes a repeated update fail with 409 instead of
        # applying twice, but the 409 would hide the first success. Not retried.
        body = {
            "type": "page",
            "title": title,
            "version": {"number": next_version},
            "body": {"storage": {"value": storage, "representation": "storage"}},
        }
        page: dict[str, Any] = self.request_json("PUT", f"/rest/api/content/{_segment(page_id)}", json=body)
        return page


class MattermostClient(BaseApiClient):
    service_name = "mattermost"

    def __init__(self, base_url: str, token: str, **kwargs: Any) -> None:
        super().__init__(base_url, auth=BearerAuth(token), **kwargs)

    def parse_error_message(self, response: requests.Response) -> str:
        return str(response.json()["message"])

    def get_channel(self, channel_id: str) -> dict[str, Any]:
        channel: dict[str, Any] = self.request_json("GET", f"/api/v4/channels/{_segment(channel_id)}")
        return channel

    def post_message(self, channel_id: str, message: str) -> dict[str, Any]:
        # Not idempotent: a retry after an unclear failure could post twice.
        post: dict[str, Any] = self.request_json(
            "POST", "/api/v4/posts", json={"channel_id": channel_id, "message": message}
        )
        return post
