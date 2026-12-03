from __future__ import annotations

from ipaddress import ip_network

from django_spec_agents.connectors import UrlPolicy


def loopback_url_policy() -> UrlPolicy:
    """The default policy plus http and loopback, for the local OAuth MCP server in development."""
    return UrlPolicy(
        schemes=frozenset({"https", "http"}),
        allowed_networks=(ip_network("127.0.0.0/8"), ip_network("::1/128")),
    )
