"""Integrations: everything Nymrax can connect to.

Each integration is one module in this package that defines:

* ``INTEGRATION`` - an :class:`~nymrax.integrations.base.Integration` describing
  what it is, which secrets and Python extras it needs, and where to get them.
  The setup wizard and ``CHECKLIST.md`` are built from these.
* ``health()`` - a cheap check that returns ``(ok, detail)``.
* tools registered with :func:`nymrax.tools.tool`. Outward actions are also
  wrapped in :func:`nymrax.approvals.requires_approval`.

Every tool must work in demo mode (``nymrax.config.load().demo``) by returning
realistic fake data instead of calling the network.
"""
from .base import Integration, all_integrations, load_enabled

__all__ = ["Integration", "all_integrations", "load_enabled"]
