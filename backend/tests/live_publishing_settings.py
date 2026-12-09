"""Exercise publishing settings against an explicitly isolated running backend."""
import argparse
import httpx


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--base',default='http://127.0.0.1:18765')
    parser.add_argument('--verify',action='store_true')
    args=parser.parse_args()
    with httpx.Client(base_url=args.base,timeout=10) as client:
        channel='misterios_universales';other='misterios_copia'
        path=f'/api/publishing/channels/{channel}/settings'
        assert client.get('/api/publishing/pause').json()['global_paused'] is True
        assert client.get('/api/publishing/publications').json()==[]
        if not args.verify:
            current=client.get(path).json();revision=current.pop('revision')
            current.update(enabled=True,days=[0,2],publishing_language='es-CO',target_countries=['CO','MX'],agent_mode='off')
            current['platforms']['tiktok']['enabled']=True
            response=client.put(path,json={'expected_revision':revision,'settings':current})
            assert response.status_code==200,response.text
            assert client.put(path,json={'expected_revision':revision,'settings':current}).status_code==409
        saved=client.get(path).json()
        assert saved['revision']==1 and saved['days']==[0,2] and saved['target_countries']==['CO','MX']
        assert saved['platforms']['tiktok']['enabled'] and not saved['platforms']['youtube']['automatic']
        assert client.get(f'/api/publishing/channels/{other}/settings').json()['enabled'] is False
        preview=client.post(f'/api/publishing/channels/{channel}/schedule-preview',
            json={'current':'2026-12-08T15:00:00Z','occupied':[]}).json()
        assert preview['scheduled_at']=='2026-12-09T14:00:00+00:00' and preview['measured_data'] is False
        print('Isolated live backend: settings, conflict checks, cold-start schedule and pause verified')


if __name__=='__main__':main()
