# Build from the palette-image-builder/ directory. The engine remains unchanged;
# this example selects Platform 3.0.1 from the same public agate release repository.
ARG PIB_BASE_IMAGE=ghcr.io/sima-neat/palette-image-builder-develop:latest
FROM ${PIB_BASE_IMAGE}
COPY examples/neat-minimal/ /usr/share/pib/examples/neat-minimal/
RUN chmod -R go-w /usr/share/pib/examples/neat-minimal && \
    python3 -c 'import json; from pathlib import Path; p=Path("/usr/share/pib/examples/neat-minimal/versions.json"); Path("/etc/pib-release").write_text(json.loads(p.read_text())["platform"] + "\n")'
