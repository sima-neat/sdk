# Build from the palette-image-builder/ directory. The engine remains unchanged;
# this example selects Platform 3.0.1 from the same public agate release repository.
ARG PIB_BASE_IMAGE=ghcr.io/sima-neat/palette-image-builder-develop:latest
FROM ${PIB_BASE_IMAGE}
COPY examples/neat-minimal/ /usr/share/pib/examples/neat-minimal/
RUN chmod -R go-w /usr/share/pib/examples/neat-minimal
# Both image assembly and pib package must select the derived platform release.
# Older PIB engines without sbp remain usable for the ordinary Neat example.
RUN python3 - <<'PYTHON'
import json
from pathlib import Path
example = Path('/usr/share/pib/examples/neat-minimal/versions.json')
release = json.loads(example.read_text())['platform']
Path('/etc/pib-release').write_text(release + '\n')
sources = Path('/usr/share/pib/sbp/sources.json')
if sources.exists():
    data = json.loads(sources.read_text())
    data['release'] = release
    sources.write_text(json.dumps(data, indent=2) + '\n')
PYTHON
