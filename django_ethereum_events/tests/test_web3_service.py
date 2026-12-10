from django.test import SimpleTestCase, override_settings
from eth_tester import EthereumTester, PyEVMBackend
from web3 import EthereumTesterProvider, HTTPProvider
from web3.middleware import ExtraDataToPOAMiddleware

from django_ethereum_events.web3_service import Web3Service


class Web3ServiceTestCase(SimpleTestCase):
    def test_default_http_provider_and_default_timeout(self):
        with override_settings(ETHEREUM_NODE_URI="http://rpc.example.com:8545"):
            service = Web3Service()

        self.assertIsInstance(service.web3.provider, HTTPProvider)
        self.assertEqual(service.web3.provider.endpoint_uri, "http://rpc.example.com:8545")
        self.assertEqual(service.web3.provider._request_kwargs, {"timeout": 10})
        self.assertNotIn(ExtraDataToPOAMiddleware, service.web3.middleware_onion)

    def test_non_singleton_respects_override_settings(self):
        with override_settings(
            ETHEREUM_NODE_URI="http://node-one.local:8545",
            ETHEREUM_NODE_TIMEOUT=5,
            ETHEREUM_GETH_POA=False,
        ):
            first = Web3Service()

        with override_settings(
            ETHEREUM_NODE_URI="http://node-two.local:9545",
            ETHEREUM_NODE_TIMEOUT=30,
            ETHEREUM_GETH_POA=True,
        ):
            second = Web3Service()

        self.assertIsNot(first, second)
        self.assertIsNot(first.web3, second.web3)
        self.assertEqual(first.web3.provider.endpoint_uri, "http://node-one.local:8545")
        self.assertEqual(first.web3.provider._request_kwargs, {"timeout": 5})
        self.assertNotIn(ExtraDataToPOAMiddleware, first.web3.middleware_onion)

        self.assertEqual(second.web3.provider.endpoint_uri, "http://node-two.local:9545")
        self.assertEqual(second.web3.provider._request_kwargs, {"timeout": 30})
        self.assertIn(ExtraDataToPOAMiddleware, second.web3.middleware_onion)

    def test_poa_middleware_injected_at_layer_zero_when_enabled(self):
        provider = EthereumTesterProvider(EthereumTester(backend=PyEVMBackend()))

        with override_settings(ETHEREUM_GETH_POA=True):
            service = Web3Service(rpc_provider=provider)

        self.assertIn(ExtraDataToPOAMiddleware, service.web3.middleware_onion)
        self.assertEqual(service.web3.middleware_onion.middleware[-1][0], ExtraDataToPOAMiddleware)

    def test_poa_middleware_omitted_when_disabled(self):
        provider = EthereumTesterProvider(EthereumTester(backend=PyEVMBackend()))

        with override_settings(ETHEREUM_GETH_POA=False):
            service = Web3Service(rpc_provider=provider)

        self.assertNotIn(ExtraDataToPOAMiddleware, service.web3.middleware_onion)

    def test_explicit_rpc_provider_is_used_directly(self):
        provider = EthereumTesterProvider(EthereumTester(backend=PyEVMBackend()))
        service = Web3Service(rpc_provider=provider)

        self.assertIs(service.web3.provider, provider)
