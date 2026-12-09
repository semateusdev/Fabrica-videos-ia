import unittest
from aiohttp.test_utils import TestClient, TestServer
from backend.lan_gateway import create_app

class GatewayTests(unittest.IsolatedAsyncioTestCase):
    async def test_rejects_remote_client_outside_subnet_and_invalid_networks(self):
        with self.assertRaises(ValueError): create_app('8.8.8.8', '8.8.8.0/24')
        with self.assertRaises(ValueError): create_app('192.168.40.1', '192.168.0.0/16')
        client = TestClient(TestServer(create_app('192.168.40.75', '192.168.40.0/24')))
        await client.start_server()
        try:
            response = await client.options('/api/health', headers={'Host':'192.168.40.75:8765', 'Origin':'http://192.168.40.75:4201'})
            self.assertEqual(response.status, 403)  # Test client is 127.0.0.1, not on the allowed network.
        finally: await client.close()
