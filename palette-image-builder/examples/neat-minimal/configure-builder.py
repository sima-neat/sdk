#!/usr/bin/env python3
"""Select the example's platform for image assembly and kernel package builds."""
import json
from pathlib import Path


def configure(example=Path('/usr/share/pib/examples/neat-minimal'),
              release_file=Path('/etc/pib-release'),
              sources_file=Path('/usr/share/pib/sbp/sources.json')):
    release = json.loads((example / 'versions.json').read_text())['platform']
    release_file.write_text(release + '\n')
    # Older PIB engines can assemble images without carrying the sbp tools.
    if sources_file.exists():
        sources = json.loads(sources_file.read_text())
        sources['release'] = release
        sources_file.write_text(json.dumps(sources, indent=2) + '\n')


if __name__ == '__main__':
    configure()
