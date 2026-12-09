"""Explicit, subnet-limited gateway to the existing localhost backend."""
import argparse
import asyncio
import ipaddress
from aiohttp import ClientSession, ClientTimeout, WSMsgType, web

LOCAL = 'http://127.0.0.1:8765'
LOCAL_ORIGIN = 'http://127.0.0.1:4200'
HOP = {'host', 'connection', 'keep-alive', 'transfer-encoding', 'upgrade', 'proxy-authorization', 'proxy-authenticate', 'te', 'trailers'}

def create_app(address, network):
    ip = ipaddress.ip_address(address)
    subnet = ipaddress.ip_network(network, strict=True)
    if ip.version != 4 or not ip.is_private or not subnet.is_private or subnet.prefixlen < 24 or ip not in subnet:
        raise ValueError('A private IPv4 address and a matching subnet of at most 256 addresses are required')
    origin = f'http://{ip}:4201'
    app = web.Application(client_max_size=100 * 1024 * 1024)

    @web.middleware
    async def guard(request, handler):
        try: peer_ok = ipaddress.ip_address(request.remote) in subnet
        except ValueError: peer_ok = False
        if not peer_ok or request.host != f'{ip}:8765': raise web.HTTPForbidden()
        incoming_origin = request.headers.get('Origin')
        if incoming_origin and incoming_origin != origin: raise web.HTTPForbidden()
        if request.method not in ('GET', 'HEAD', 'OPTIONS') and incoming_origin != origin: raise web.HTTPForbidden()
        if request.method == 'OPTIONS':
            response = web.Response(status=204)
        else:
            response = await handler(request)
        if incoming_origin == origin:
            response.headers['Access-Control-Allow-Origin'] = origin
            response.headers['Access-Control-Allow-Methods'] = 'GET, POST, PUT, OPTIONS'
            response.headers['Access-Control-Allow-Headers'] = 'Content-Type, Range'
            response.headers['Vary'] = 'Origin'
        return response

    app.middlewares.append(guard)

    async def proxy(request):
        if request.method not in ('GET', 'HEAD', 'POST', 'PUT'): raise web.HTTPMethodNotAllowed(request.method, ['GET','HEAD','POST','PUT'])
        target = LOCAL + request.rel_url.raw_path_qs
        headers = {k:v for k,v in request.headers.items() if k.lower() not in HOP | {'origin','content-length'}}
        headers['Origin'] = LOCAL_ORIGIN
        timeout = ClientTimeout(total=120, sock_connect=5, sock_read=60)
        async with ClientSession(timeout=timeout, auto_decompress=False) as client:
            async with client.request(request.method, target, headers=headers, data=await request.read(), allow_redirects=False) as upstream:
                result = web.StreamResponse(status=upstream.status, headers={k:v for k,v in upstream.headers.items() if k.lower() not in HOP and not k.lower().startswith('access-control-')})
                incoming_origin = request.headers.get('Origin')
                if incoming_origin == origin: result.headers.update({'Access-Control-Allow-Origin': origin, 'Vary':'Origin'})
                await result.prepare(request)
                async for chunk in upstream.content.iter_chunked(65536): await result.write(chunk)
                await result.write_eof()
                return result

    async def events(request):
        if request.headers.get('Upgrade', '').lower() != 'websocket':
            return await proxy(request)
        if request.headers.get('Origin') != origin: raise web.HTTPForbidden()
        target = 'ws://127.0.0.1:8765' + request.rel_url.raw_path_qs
        async with ClientSession() as client:
            async with client.ws_connect(target, origin=LOCAL_ORIGIN, timeout=10) as upstream:
                downstream = web.WebSocketResponse()
                await downstream.prepare(request)
                async def forward():
                    async for msg in upstream:
                        if msg.type == WSMsgType.TEXT: await downstream.send_str(msg.data)
                        elif msg.type == WSMsgType.BINARY: await downstream.send_bytes(msg.data)
                task = asyncio.create_task(forward())
                try:
                    async for msg in downstream:
                        if msg.type == WSMsgType.TEXT: await upstream.send_str(msg.data)
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                return downstream

    app.router.add_get('/api/jobs/{job_id}/events', events)
    app.router.add_route('*', '/api/{tail:.*}', proxy)
    return app

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--address', required=True)
    parser.add_argument('--subnet', required=True)
    args = parser.parse_args()
    web.run_app(create_app(args.address, args.subnet), host=args.address, port=8765, access_log=None)
