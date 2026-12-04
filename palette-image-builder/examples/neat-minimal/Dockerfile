# Build from the palette-image-builder/ directory. The engine remains unchanged;
# this example selects Platform 3.0.1 from the same public agate release repository.
ARG PIB_BASE_IMAGE=ghcr.io/sima-neat/palette-image-builder-develop:latest
FROM ${PIB_BASE_IMAGE}
COPY examples/neat-minimal/ /usr/share/pib/examples/neat-minimal/
RUN chmod -R go-w /usr/share/pib/examples/neat-minimal
# Use a script rather than a RUN heredoc so the platform selection also runs
# on Docker hosts using the legacy builder.
RUN python3 /usr/share/pib/examples/neat-minimal/configure-builder.py
