"""Check that migrated defaults reuse an existing isolated delivery exactly."""
import argparse
import json
from pathlib import Path

from backend.channel_registry import normalized_config
from postproduction import channel_postproduction_options, colombia_postproduction_options, export


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('channel', choices=['colombia_antano','timo'])
    parser.add_argument('project')
    parser.add_argument('source')
    parser.add_argument('expected')
    parser.add_argument('--config')
    args = parser.parse_args()
    expected = Path(args.expected).resolve()
    before = (expected.stat().st_mtime_ns, expected.read_bytes())
    snapshot = normalized_config(args.channel, {'name':args.channel})
    if args.channel == 'timo':
        options = channel_postproduction_options(snapshot)
    else:
        base = json.loads(Path(args.config).read_text(encoding='utf-8'))[args.channel]
        options = colombia_postproduction_options(snapshot, base)
    output = export(args.project, args.source, args.channel, options)
    assert output == expected
    assert (expected.stat().st_mtime_ns, expected.read_bytes()) == before
    print('Migrated default snapshot reused existing delivery:', args.channel)


if __name__ == '__main__':
    main()
