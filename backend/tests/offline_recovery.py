"""Recover isolated copies of existing completed projects without network access."""
import argparse
import os
from unittest.mock import patch

import fabrica


def forbidden(*args, **kwargs):
    raise AssertionError('Offline recovery attempted a network or inference operation')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('colombia_copy')
    parser.add_argument('timo_copy')
    args = parser.parse_args()
    os.environ['COLOMBIA_TTS_VOICE'] = 'es-CO-SalomeNeural'
    with patch('historical_topic_pipeline.submit_workflow', side_effect=forbidden), \
            patch('generar_proyecto.submit_workflow', side_effect=forbidden), \
            patch('audio_production.EdgeTTS.synthesize', side_effect=forbidden), \
            patch('requests.sessions.Session.request', side_effect=forbidden), \
            patch('urllib.request.urlopen', side_effect=forbidden):
        colombia = fabrica.reanudar_fabrica(args.colombia_copy)
        timo = fabrica.reanudar_fabrica(args.timo_copy)
    print('Offline recovery completed for both copies:', bool(colombia), bool(timo))


if __name__ == '__main__':
    main()
