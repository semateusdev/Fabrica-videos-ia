"""Exercise a running isolated backend without submitting inference jobs."""
import argparse
import httpx


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base', default='http://127.0.0.1:18765')
    parser.add_argument('--verify', action='store_true')
    args = parser.parse_args()
    with httpx.Client(base_url=args.base, timeout=15) as client:
        assert client.get('/openapi.json').status_code == 200
        channels = client.get('/api/channels').json()
        assert {'timo', 'colombia_antano'} <= {c['id'] for c in channels}
        projects = client.get('/api/projects').json()
        for channel, project in [('timo', 'piloto_integral_001'), ('colombia_antano', 'plazas_50')]:
            assert any(p['channel'] == channel and p['project'] == project for p in projects)
            assert client.get(f'/api/projects/{channel}/{project}').status_code == 200
        if args.verify:
            channel = client.get('/api/channels/misterios_universales').json()
            assert channel['name'] == 'Misterios universales editado' and channel['revision'] == 4 and not channel['archived']
            print('Restart preserved test channel revision', channel['revision'])
            return
        templates = client.get('/api/channel-templates').json()
        settings = next(t['settings'] for t in templates if t['id'] == 'mystery')
        payload = {**settings, 'id': 'misterios_universales', 'name': 'Misterios universales'}
        response = client.post('/api/channels', json=payload)
        assert response.status_code == 201, response.text
        channel = response.json()
        assert channel['strategy'] == 'direct_t2v' and channel['production_available']
        update = {**settings, 'name': 'Misterios universales editado', 'revision': channel['revision']}
        assert client.put('/api/channels/misterios_universales', json=update).json()['revision'] == 2
        duplicate = client.post('/api/channels/misterios_universales/duplicate', json={'id': 'misterios_copia', 'name': 'Copia'})
        assert duplicate.status_code == 201, duplicate.text
        assert client.post('/api/channels/misterios_universales/archive', json={'revision': 2}).json()['archived']
        assert not client.post('/api/channels/misterios_universales/restore', json={'revision': 3}).json()['archived']
        assert client.put('/api/channels/misterios_universales', json=update).status_code == 409
        assert client.post('/api/channels', json={**payload, 'id': '../bad'}).status_code == 422
        print('Real backend: legacy projects and channel lifecycle passed; no production job submitted')


if __name__ == '__main__':
    main()
