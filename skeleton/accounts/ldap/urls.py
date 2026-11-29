"""allauth includes ``<provider package>.urls`` for each provider; the LDAP login route lives in
``skeleton.conf.urls`` (``ldap_login``), so this module is empty on purpose (#32)."""

from typing import Any

urlpatterns: list[Any] = []
