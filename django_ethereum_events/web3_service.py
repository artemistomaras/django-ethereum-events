from __future__ import annotations

from typing import TYPE_CHECKING

from django.conf import settings
from web3 import HTTPProvider, Web3
from web3.middleware import ExtraDataToPOAMiddleware

if TYPE_CHECKING:
    from web3.providers import BaseProvider


class Web3Service:
    """Creates a `web3` instance based on the given provider."""

    web3: Web3

    def __init__(self, rpc_provider: BaseProvider | None = None) -> None:
        """Initialize the `web3` object.

        Args:
            rpc_provider: Valid `web3` provider instance (optional).
        """
        if rpc_provider is None:
            timeout = getattr(settings, "ETHEREUM_NODE_TIMEOUT", 10)
            uri = settings.ETHEREUM_NODE_URI
            rpc_provider = HTTPProvider(
                endpoint_uri=uri,
                request_kwargs={"timeout": timeout},
            )

        self.web3 = Web3(rpc_provider)

        # If running in a network with PoA consensus, inject the middleware
        if getattr(settings, "ETHEREUM_GETH_POA", False):
            self.web3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
