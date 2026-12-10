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

    async def test_explicit_tailscale_origin_and_magicdns_host_are_allowed(self):
        app = create_app(
            '127.0.0.1',
            '127.0.0.0/24',
            frontend_origins=['http://desk.tailnet.ts.net:4201'],
            allowed_hosts=['desk.tailnet.ts.net:8765'],
        )
        client = TestClient(TestServer(app))
        await client.start_server()
        try:
            response = await client.options('/api/health', headers={
                'Host': 'desk.tailnet.ts.net:8765',
                'Origin': 'http://desk.tailnet.ts.net:4201',
            })
            self.assertEqual(response.status, 204)
            self.assertEqual(response.headers['Access-Control-Allow-Origin'], 'http://desk.tailnet.ts.net:4201')
            rejected_origin = await client.options('/api/health', headers={
                'Host': 'desk.tailnet.ts.net:8765',
                'Origin': 'http://other.tailnet.ts.net:4201',
            })
            self.assertEqual(rejected_origin.status, 403)
            missing_origin = await client.post('/api/health', headers={'Host': 'desk.tailnet.ts.net:8765'})
            self.assertEqual(missing_origin.status, 403)
            rejected_host = await client.get('/api/health', headers={'Host': 'other.tailnet.ts.net:8765'})
            self.assertEqual(rejected_host.status, 403)
        finally: await client.close()

    def test_tailscale_mode_requires_cgnat_address_and_subnet(self):
        with self.assertRaises(ValueError):
            create_app('100.93.240.27', '100.64.0.0/10', tailscale=False)
        with self.assertRaises(ValueError):
            create_app('100.93.240.27', '100.64.0.0/8', tailscale=True)
        with self.assertRaises(ValueError):
            create_app('192.168.40.75', '100.64.0.0/10', tailscale=True)
        with self.assertRaises(ValueError):
            create_app('100.93.240.27', '100.64.0.0/10', tailscale=True, frontend_origins=['not-an-origin'])
        create_app(
            '100.93.240.27',
            '100.64.0.0/10',
            frontend_origins=['http://100.93.240.27:4201', 'http://desk.tailnet.ts.net:4201'],
            allowed_hosts=['100.93.240.27:8765', 'desk.tailnet.ts.net:8765'],
            tailscale=True,
        )
