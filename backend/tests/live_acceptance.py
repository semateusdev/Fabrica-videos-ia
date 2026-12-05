"""Read-only checks and one cached, offline postproduction job against a running server."""
import asyncio
import json
import time
import httpx
import websockets

BASE = 'http://127.0.0.1:8765'

async def main():
    async with httpx.AsyncClient(base_url=BASE, timeout=20) as client:
        assert (await client.get('/openapi.json')).status_code == 200
        assert len((await client.get('/api/channels')).json()) >= 2
        projects = (await client.get('/api/projects')).json()
        for channel, project in [('timo','piloto_integral_001'), ('colombia_antano','plazas_50')]:
            assert any(p['channel'] == channel and p['project'] == project for p in projects)
            detail = (await client.get(f'/api/projects/{channel}/{project}')).json()
            assert detail['scenes']
            items = (await client.get(f'/api/projects/{channel}/{project}/artifacts')).json()
            video = next(x for x in items if x['path'].endswith('.mp4'))
            response = await client.get(f'/api/projects/{channel}/{project}/media/{video["path"]}', headers={'Range':'bytes=0-99'})
            assert response.status_code == 206 and len(response.content) == 100
            print(channel, project, len(detail['scenes']), len(items), 'range', response.status_code)
        assert (await client.get('/api/projects/timo/piloto_integral_001/media/%2e%2e/%2e%2e/%2e%2e/.env')).status_code == 404
        assert (await client.post('/api/jobs/video', json={'channel':'timo','project':'../escape'})).status_code == 422
        payload = {'channel':'colombia_antano', 'project':'plazas_50', 'source':'final/video_narrado_4c0bc0f1abb8c3b77145.mp4', 'use_channel_branding':True}
        response = await client.post('/api/jobs/postproduction', json=payload); assert response.status_code == 202, response.text
        job = response.json()['id']; duplicate = await client.post('/api/jobs/postproduction', json=payload)
        print('duplicate', duplicate.status_code)
        assert duplicate.status_code == 409
        types = set()
        async with websockets.connect(f'ws://127.0.0.1:8765/api/jobs/{job}/events', origin='http://localhost:4200') as ws:
            end = time.monotonic() + 90
            while time.monotonic() < end:
                event = json.loads(await asyncio.wait_for(ws.recv(), timeout=15)); types.add(event['type'])
                if event['type'] == 'state' and event['data']['state'] in ('completed','failed'):
                    assert event['data']['state'] == 'completed', event
                    break
            else: raise AssertionError('job timed out')
        print('job', job, 'events', sorted(types))
        assert {'snapshot','state','stage','artifact'} <= types
        result = (await client.get(f'/api/jobs/{job}')).json(); assert result['state'] == 'completed'
        print('acceptance passed')

if __name__ == '__main__': asyncio.run(main())
