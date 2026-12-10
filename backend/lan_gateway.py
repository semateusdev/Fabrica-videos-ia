"""Explicit, address-limited gateway to the existing localhost backend."""
import argparse
import asyncio
import ipaddress
from urllib.parse import urlsplit

from aiohttp import ClientSession, ClientTimeout, WSMsgType, web

LOCAL = 'http://127.0.0.1:8765'
LOCAL_ORIGIN = 'http://127.0.0.1:4200'
TAILSCALE_NETWORK = ipaddress.ip_network('100.64.0.0/10')
HOP = {'host', 'connection', 'keep-alive', 'transfer-encoding', 'upgrade', 'proxy-authorization', 'proxy-authenticate', 'te', 'trailers'}


def _normalize_origin(value):
    parsed = urlsplit(value.strip())
    if (parsed.scheme.lower() not in ('http', 'https') or not parsed.hostname or parsed.username
            or parsed.password or parsed.path not in ('', '/') or parsed.query or parsed.fragment):
        raise ValueError(f'Invalid frontend origin: {value!r}')
    return f'{parsed.scheme.lower()}://{parsed.netloc.lower()}'


def _normalize_host(value):
    host = value.strip().lower().rstrip('.')
    if not host or '://' in host or any(char in host for char in '/@?#'):
        raise ValueError(f'Invalid allowed host: {value!r}')
    return host


def create_app(address, network, frontend_origins=None, allowed_hosts=None, tailscale=False):
    ip = ipaddress.ip_address(address)
    subnet = ipaddress.ip_network(network, strict=True)
    if tailscale:
        if (ip.version != 4 or subnet.version != 4 or ip not in TAILSCALE_NETWORK
                or not subnet.subnet_of(TAILSCALE_NETWORK) or ip not in subnet):
            raise ValueError('A Tailscale IPv4 address and a subnet inside 100.64.0.0/10 are required')
    elif ip.version != 4 or not ip.is_private or not subnet.is_private or subnet.prefixlen < 24 or ip not in subnet:
        raise ValueError('A private IPv4 address and a matching subnet of at most 256 addresses are required')

    origins = {_normalize_origin(value) for value in (frontend_origins or [f'http://{ip}:4201'])}
    hosts = {_normalize_host(value) for value in (allowed_hosts or [])}
    hosts.add(f'{ip}:8765')
    app = web.Application(client_max_size=100 * 1024 * 1024)

    @web.middleware
    async def guard(request, handler):
        try:
            peer_ok = ipaddress.ip_address(request.remote) in subnet
            host_ok = _normalize_host(request.host) in hosts
        except ValueError:
            peer_ok = host_ok = False
        if not peer_ok or not host_ok:
            raise web.HTTPForbidden()
        incoming_origin = (request.headers.get('Origin') or '').strip().lower()
        if incoming_origin and incoming_origin not in origins:
            raise web.HTTPForbidden()
        if request.method not in ('GET', 'HEAD', 'OPTIONS') and incoming_origin not in origins:
            raise web.HTTPForbidden()
        if request.method == 'OPTIONS':
            response = web.Response(status=204)
        else:
            response = await handler(request)
        if incoming_origin in origins:
            response.headers['Access-Control-Allow-Origin'] = incoming_origin
            response.headers['Access-Control-Allow-Methods'] = 'GET, POST, PUT, OPTIONS'
            response.headers['Access-Control-Allow-Headers'] = 'Content-Type, Range'
            response.headers['Vary'] = 'Origin'
        return response

    app.middlewares.append(guard)

    async def proxy(request):
        if request.method not in ('GET', 'HEAD', 'POST', 'PUT'):
            raise web.HTTPMethodNotAllowed(request.method, ['GET', 'HEAD', 'POST', 'PUT'])
        target = LOCAL + request.rel_url.raw_path_qs
        headers = {key: value for key, value in request.headers.items()
                   if key.lower() not in HOP | {'origin', 'content-length'}}
        headers['Origin'] = LOCAL_ORIGIN
        timeout = ClientTimeout(total=120, sock_connect=5, sock_read=60)
        async with ClientSession(timeout=timeout, auto_decompress=False) as client:
            async with client.request(request.method, target, headers=headers, data=await request.read(),
                                      allow_redirects=False) as upstream:
                result = web.StreamResponse(
                    status=upstream.status,
                    headers={key: value for key, value in upstream.headers.items()
                             if key.lower() not in HOP and not key.lower().startswith('access-control-')},
                )
                incoming_origin = (request.headers.get('Origin') or '').strip().lower()
                if incoming_origin in origins:
                    result.headers.update({'Access-Control-Allow-Origin': incoming_origin, 'Vary': 'Origin'})
                await result.prepare(request)
                async for chunk in upstream.content.iter_chunked(65536):
                    await result.write(chunk)
                await result.write_eof()
                return result

    async def events(request):
        if request.headers.get('Upgrade', '').lower() != 'websocket':
            return await proxy(request)
        incoming_origin = (request.headers.get('Origin') or '').strip().lower()
        if incoming_origin not in origins:
            raise web.HTTPForbidden()
        target = 'ws://127.0.0.1:8765' + request.rel_url.raw_path_qs
        async with ClientSession() as client:
            async with client.ws_connect(target, origin=LOCAL_ORIGIN, timeout=10) as upstream:
                downstream = web.WebSocketResponse()
                await downstream.prepare(request)

                async def forward():
                    async for message in upstream:
                        if message.type == WSMsgType.TEXT:
                            await downstream.send_str(message.data)
                        elif message.type == WSMsgType.BINARY:
                            await downstream.send_bytes(message.data)

                task = asyncio.create_task(forward())
                try:
                    async for message in downstream:
                        if message.type == WSMsgType.TEXT:
                            await upstream.send_str(message.data)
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
    parser.add_argument('--frontend-origin', action='append', dest='frontend_origins')
    parser.add_argument('--allowed-host', action='append', dest='allowed_hosts')
    parser.add_argument('--tailscale', action='store_true')
    args = parser.parse_args()
    application = create_app(
        args.address,
        args.subnet,
        frontend_origins=args.frontend_origins,
        allowed_hosts=args.allowed_hosts,
        tailscale=args.tailscale,
    )
    web.run_app(application, host=args.address, port=8765, access_log=None)
