# syntax=docker/dockerfile:1.7
# Generated Dockerfile for modalix.
ARG SDK_BASE_IMAGE=ubuntu:24.04
ARG SDK_CROSS_TOOLCHAIN_IMAGE=debian:trixie
FROM ${SDK_CROSS_TOOLCHAIN_IMAGE} AS cross-toolchain

ENV DEBIAN_FRONTEND=noninteractive

COPY scripts/install-cross-toolchain.sh /usr/local/bin/install-cross-toolchain.sh
RUN chmod 755 /usr/local/bin/install-cross-toolchain.sh && \
    install-cross-toolchain.sh

# Build GCC independently of the SDK platform and its rolling package versions.
# Ubuntu's AArch64 libc provides a stable bootstrap sysroot; the final image
# verifies the resulting compiler against the actual Modalix SDK sysroot.
FROM ${SDK_BASE_IMAGE} AS gcc16-toolchain
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update --allow-releaseinfo-change && \
    apt-get install -y --no-install-recommends \
      gcc g++ make binutils-aarch64-linux-gnu libc6-dev-arm64-cross \
      ca-certificates curl wget tar bzip2 xz-utils file zlib1g-dev && \
    rm -rf /var/lib/apt/lists/* && \
    mkdir -p /opt/toolchain/aarch64/modalix/usr && \
    cp -a /usr/aarch64-linux-gnu/include /opt/toolchain/aarch64/modalix/usr/ && \
    cp -a /usr/aarch64-linux-gnu/lib /opt/toolchain/aarch64/modalix/usr/
# Preserve the absolute paths used by the cross-libc linker scripts inside
# the bootstrap sysroot, plus the target dynamic loader path under /lib.
RUN ln -s . /opt/toolchain/aarch64/modalix/usr/aarch64-linux-gnu && \
    ln -s usr/lib /opt/toolchain/aarch64/modalix/lib
COPY scripts/install-gcc16-toolchain.sh /usr/local/bin/install-gcc16-toolchain.sh
RUN --mount=type=cache,id=sima-sdk-gcc16-v1,target=/var/cache/sima-sdk-gcc16,sharing=locked \
    GCC16_BUILD_CACHE=/var/cache/sima-sdk-gcc16 \
    bash /usr/local/bin/install-gcc16-toolchain.sh

FROM ${SDK_BASE_IMAGE} AS sdk-platform

ARG SDK_PKG_LIST
# No defaults: build.sh and the workflow resolve both from deps/manifest.json.
ARG BASE_SDK_VERSION
ARG SDK_APT_CHANNEL
ARG REQUESTED_PRE_RELEASE_BASE=
ARG MINIMAL_IMAGE=0
ARG NEAT_BRANCH=main
ARG NEAT_VERSION=latest
ARG NEAT_CORE_TARGET=
ARG NEAT_INSIGHT_BRANCH=
ARG NEAT_INSIGHT_VERSION=
ARG DOCKER_CLI_VERSION=29.8.2
ARG DOCKER_BUILDX_VERSION=0.37.2
ARG TARGETARCH
ENV SDK_PKG_LIST="\
	libgrpc-dev,\
	protobuf-compiler-grpc,\
	${SDK_PKG_LIST}"
ENV NEAT_INSIGHT_VENV_DIR=/opt/neat-insight/venv
ENV NEAT_INSIGHT_PORT=9900
ENV NEAT_INSIGHT_SUPERVISED=1
ENV CODE_SERVER_DIR=/opt/code-server
ENV PIP_DEFAULT_TIMEOUT=120
ENV SDK_APT_CHANNEL=${SDK_APT_CHANNEL}
ENV PIP_RETRIES=10
ENV RUSTUP_HOME=/opt/toolchain/rust
ENV CARGO_HOME=/opt/toolchain/rust
ENV PATH="${CODE_SERVER_DIR}/bin:${NEAT_INSIGHT_VENV_DIR}/bin:${CARGO_HOME}/bin:${PATH}"

ENV DEBIAN_FRONTEND=noninteractive

RUN if [ -f /etc/apt/sources.list.d/ubuntu.sources ]; then \
      sed -i "/^Types: deb/a Architectures: $(dpkg --print-architecture)" /etc/apt/sources.list.d/ubuntu.sources; \
    fi

RUN dpkg --add-architecture arm64 && \
    dpkg --add-architecture arc && \
    dpkg --add-architecture armhf

RUN apt-get clean && \
    apt-get update --allow-releaseinfo-change && \
    apt-get install -y --no-install-recommends \
      wget \
      gnupg \
      ca-certificates \
      iputils-ping \
      python3 \
      python3-apt && \
    rm -rf /var/lib/apt/lists/*

RUN python3 -c 'import apt'

RUN apt-get update --allow-releaseinfo-change && \
    apt-get install -y --no-install-recommends \
      vim \
      make \
      binutils \
      cmake \
      debian-archive-keyring \
      default-jre-headless \
      pkgconf \
      sudo \
      device-tree-compiler \
      bison \
      flex \
      quilt \
      zlib1g-dev \
      bzip2 \
      bc \
      binutils \
      rsync \
      kmod \
      cpio \
      git \
      curl \
      htop \
      tmux \
      file \
      libgmp10 \
      libisl23 \
      libjansson4 \
      libmpc3 \
      libmpfr6 \
      libssl-dev \
      libgnutls28-dev \
      libzstd1 \
      openssh-client \
      sshpass \
      nodejs \
      npm \
      python3-dev \
      python3-venv \
      ffmpeg \
      libffi8 \
      libmediainfo0v5 \
      plantuml \
      supervisor \
      mkcert && \
    npm --version && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

COPY components.json /usr/local/share/sima-sdk/components.json
COPY vscode-extension/src/components.js /usr/local/lib/sima-sdk/components.js
COPY scripts/components-catalog.js /usr/local/bin/components-catalog.js

RUN node /usr/local/bin/components-catalog.js install-cli /usr/local/share/sima-sdk/components.json && \
    npm cache clean --force

ENV DISABLE_AUTOUPDATER=1
RUN node /usr/local/bin/components-catalog.js install-claude-cli /usr/local/share/sima-sdk/components.json

# Install only the Docker client and Buildx plugin. The SDK deliberately does
# not run dockerd; sima-cli can opt in to mounting an existing builder socket.
RUN set -eux; \
    case "${TARGETARCH}" in \
      amd64) \
        docker_arch="x86_64"; \
        docker_sha256="995d1ef289677f74fd58d8d2c35727b6a4ee389c69db8638a3e42d0487aa5b0f"; \
        buildx_sha256="982ca20490b45ed1ec8d99795974d3d874a358f75938c9c237305010e6b7e548" \
        ;; \
      arm64) \
        docker_arch="aarch64"; \
        docker_sha256="76a624e4a8e5da654d1150e808175125efb5a6f1b6aa1cbd9caee18f51047a50"; \
        buildx_sha256="efa38cb7aa7db2dbb9ad049b00b0a9737f66f033626177b5a4e845184ad7ab29" \
        ;; \
      *) echo "Unsupported Docker CLI architecture: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    docker_archive="docker-${DOCKER_CLI_VERSION}.tgz"; \
    curl -fsSL --retry 3 --retry-delay 2 \
      "https://download.docker.com/linux/static/stable/${docker_arch}/${docker_archive}" \
      -o "/tmp/${docker_archive}"; \
    echo "${docker_sha256}  /tmp/${docker_archive}" | sha256sum -c -; \
    tar -xzf "/tmp/${docker_archive}" -C /tmp; \
    install -m 0755 /tmp/docker/docker /usr/local/bin/docker; \
    install -d -m 0755 /usr/local/lib/docker/cli-plugins; \
    buildx_asset="buildx-v${DOCKER_BUILDX_VERSION}.linux-${TARGETARCH}"; \
    curl -fsSL --retry 3 --retry-delay 2 \
      "https://github.com/docker/buildx/releases/download/v${DOCKER_BUILDX_VERSION}/${buildx_asset}" \
      -o /usr/local/lib/docker/cli-plugins/docker-buildx; \
    echo "${buildx_sha256}  /usr/local/lib/docker/cli-plugins/docker-buildx" | sha256sum -c -; \
    chmod 0755 /usr/local/lib/docker/cli-plugins/docker-buildx; \
    test "$(docker --version | awk '{print $3}' | tr -d ',')" = "${DOCKER_CLI_VERSION}"; \
    docker buildx version | grep -F "v${DOCKER_BUILDX_VERSION}"; \
    rm -rf /tmp/docker "/tmp/${docker_archive}"

COPY --from=cross-toolchain /opt/cross-toolchain/ /
COPY --from=cross-toolchain /opt/cross-toolchain/ /opt/sdk-cross-toolchain/
COPY scripts/pin-cross-toolchain.sh /usr/local/bin/pin-cross-toolchain.sh

RUN chmod 755 /usr/local/bin/pin-cross-toolchain.sh && \
    pin-cross-toolchain.sh && \
    aarch64-linux-gnu-gcc --version && \
    aarch64-linux-gnu-g++ --version && \
    aarch64-linux-gnu-ld --version && \
    printf 'int main(void) { return 0; }\n' > /tmp/cross-smoke.c && \
    aarch64-linux-gnu-gcc -c -o /tmp/cross-smoke.o /tmp/cross-smoke.c && \
    printf '#include <iostream>\nint main() { std::cout << "ok\\\\n"; return 0; }\n' > /tmp/cross-smoke.cpp && \
    aarch64-linux-gnu-g++ -o /tmp/cross-smoke-cxx /tmp/cross-smoke.cpp && \
    rm -f /tmp/cross-smoke.o /tmp/cross-smoke.c /tmp/cross-smoke.cpp /tmp/cross-smoke-cxx

COPY config/platform-package-patterns.txt /usr/local/share/sima-sdk/platform-package-patterns.txt
COPY scripts/resolve-platform-config.sh /usr/local/bin/resolve-platform-config.sh
COPY scripts/configure-apt-repos.sh /usr/local/bin/configure-apt-repos.sh

ENV SDK_PLATFORM_VERSION_FILE=/usr/local/share/sima-sdk/platform-version
RUN { [ -n "${BASE_SDK_VERSION}" ] && [ -n "${SDK_APT_CHANNEL}" ]; } || \
      { echo "BASE_SDK_VERSION and SDK_APT_CHANNEL build args are required; use build.sh" >&2; exit 1; } && \
    if { [ "${SDK_APT_CHANNEL}" = daily ] || { [ "${SDK_APT_CHANNEL}" = pre-release ] && [ "${BASE_SDK_VERSION%%.*}" = 3 ]; }; }; then \
      PRE_RELEASE_BASE="${BASE_SDK_VERSION}" STABLE_BASE_SDK_VERSION="${BASE_SDK_VERSION}" \
        bash /usr/local/bin/resolve-platform-config.sh > /tmp/platform-config && \
      sed -n 's/^base_sdk_version=//p' /tmp/platform-config > "${SDK_PLATFORM_VERSION_FILE}"; \
    else printf '%s\n' "${BASE_SDK_VERSION}" > "${SDK_PLATFORM_VERSION_FILE}"; fi && \
    test -s "${SDK_PLATFORM_VERSION_FILE}" && \
    chmod 755 /usr/local/bin/configure-apt-repos.sh && \
    configure-apt-repos.sh "$(cat "${SDK_PLATFORM_VERSION_FILE}")"

RUN mkdir -p /tmp/supervisor /var/log/supervisor && \
    mkdir -p /etc/supervisor/conf.available && \
    chmod 1777 /tmp/supervisor && \
    chmod -R a+rwX /var/log/supervisor && \
    sed -i \
      -e 's#file=/var/run/supervisor.sock#file=/tmp/supervisor/supervisor.sock#' \
      -e 's#pidfile=/var/run/supervisord.pid#pidfile=/tmp/supervisor/supervisord.pid#' \
      -e 's#serverurl=unix:///var/run/supervisor.sock#serverurl=unix:///tmp/supervisor/supervisor.sock#' \
      /etc/supervisor/supervisord.conf

COPY scripts/simaai-init-build-env /opt/bin/simaai-init-build-env
COPY scripts/simaai_setup_sdk.py /opt/bin/simaai_setup_sdk.py
COPY scripts/install-rustup.sh /usr/local/bin/install-rustup.sh
COPY scripts/install-sima-cli.sh /usr/local/bin/install-sima-cli.sh
COPY scripts/sima-code.sh /usr/local/bin/sima-code
COPY scripts/setup-sdk-sysroot.sh /usr/local/bin/setup-sdk-sysroot.sh
COPY scripts/install-gcc16-toolchain.sh /usr/local/bin/install-gcc16-toolchain.sh
COPY scripts/validate-sysroot-package-versions.sh /usr/local/bin/validate-sysroot-package-versions.sh
RUN chmod 755 /opt/bin/simaai-init-build-env \
              /opt/bin/simaai_setup_sdk.py \
              /usr/local/bin/install-rustup.sh \
              /usr/local/bin/install-sima-cli.sh \
              /usr/local/bin/sima-code \
              /usr/local/bin/setup-sdk-sysroot.sh \
              /usr/local/bin/install-gcc16-toolchain.sh \
              /usr/local/bin/validate-sysroot-package-versions.sh

# Ensure images expose a docker group so downstream setup scripts can
# reliably add users with `usermod -a -G docker <user>`.
RUN getent group docker >/dev/null || groupadd --system docker

RUN install-rustup.sh

RUN --mount=type=cache,id=sima-sdk-debs-v1,target=/var/cache/sima-sdk-debs,sharing=locked \
    SYSROOT_UPDATE_DOWNLOAD_DIR=/var/cache/sima-sdk-debs \
    setup-sdk-sysroot.sh "$(cat "${SDK_PLATFORM_VERSION_FILE}")" "${SDK_PKG_LIST}" && \
    cp -a /opt/sdk-cross-toolchain/. / && \
    pin-cross-toolchain.sh && \
    aarch64-linux-gnu-gcc --version && \
    aarch64-linux-gnu-g++ --version && \
    aarch64-linux-gnu-ld --version && \
    printf '#include <iostream>\nint main() { std::cout << "ok\\\\n"; return 0; }\n' > /tmp/cross-smoke.cpp && \
    aarch64-linux-gnu-g++ -o /tmp/cross-smoke-cxx /tmp/cross-smoke.cpp && \
    rm -f /tmp/cross-smoke.cpp /tmp/cross-smoke-cxx && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/*.deb /tmp/*

# Exercise the target libc/linker layout, not only the compiler's own sysroot.
RUN if { [ "${SDK_APT_CHANNEL}" = daily ] || [ "${BASE_SDK_VERSION%%.*}" = 3 ]; } && [ "${MINIMAL_IMAGE}" != 1 ]; then \
      printf '#include <gst/gst.h>\nint main() { gst_init(nullptr, nullptr); return 0; }\n' > /tmp/agate-smoke.cpp; \
      flags="$(PKG_CONFIG_LIBDIR=/opt/toolchain/aarch64/modalix/usr/lib/aarch64-linux-gnu/pkgconfig:/opt/toolchain/aarch64/modalix/usr/share/pkgconfig pkg-config --cflags --libs gstreamer-1.0)" && \
      aarch64-linux-gnu-g++ --sysroot=/opt/toolchain/aarch64/modalix /tmp/agate-smoke.cpp $flags \
        -L/opt/toolchain/aarch64/modalix/usr/lib/aarch64-linux-gnu \
        -Wl,--no-as-needed -lMLArt -Wl,--as-needed -o /tmp/agate-smoke && \
      aarch64-linux-gnu-readelf -h /tmp/agate-smoke | grep -q AArch64 && \
      rm -f /tmp/agate-smoke.cpp /tmp/agate-smoke; \
    fi

FROM sdk-platform
COPY --from=gcc16-toolchain \
  /opt/toolchain/gcc-16.2.0-aarch64-linux-gnu/ \
  /opt/toolchain/gcc-16.2.0-aarch64-linux-gnu/
RUN /usr/local/bin/install-gcc16-toolchain.sh --verify-only && \
    bash -c 'source /opt/bin/simaai-init-build-env modalix gcc16 >/dev/null && \
      test "$($CC -dumpfullversion -dumpversion)" = 16.2.0 && \
      test "$($CXX -dumpmachine)" = aarch64-linux-gnu'

# sima-cli uses /etc/sdk-release to distinguish a Palette SDK from a generic
# Linux host. Keep this build-time marker stable so dependency layers are not
# invalidated by the branch/commit identity written into the final image.
RUN platform_version="$(cat "${SDK_PLATFORM_VERSION_FILE}")" && \
    printf 'Platform Version = %s\nPlatform Base = %s\nSDK Version = %s_Palette_SDK\n' \
      "${platform_version}" "${platform_version%%~*}" "${platform_version}" > /etc/sdk-release

ARG SIMA_CLI_REF
ARG SIMA_CLI_VERSION
RUN SIMA_CLI_REF="${SIMA_CLI_REF}" \
    SIMA_CLI_VERSION="${SIMA_CLI_VERSION}" \
    install-sima-cli.sh && \
    rm -rf /tmp/*

COPY scripts/install-sysroot-overlay.sh /usr/local/bin/install-sysroot-overlay.sh
COPY scripts/install-sdk-sysroot-overlay.sh /usr/local/bin/install-sdk-sysroot-overlay.sh
COPY scripts/sysroot.sh /usr/local/bin/sysroot
COPY scripts/sysroot-directory.py /usr/local/bin/sysroot-directory.py
COPY scripts/neat-deps.sh /usr/local/bin/neat-deps.sh
COPY deps/manifest.json /usr/local/share/sima-sdk/deps/manifest.json
COPY config/sysroot-overlay.conf /usr/local/share/sima-sdk/sysroot-overlay.conf
COPY config/supervisor-neat-insight.conf /etc/supervisor/conf.available/neat-insight.conf
COPY config/supervisor-code-server.conf /etc/supervisor/conf.available/code-server.conf
COPY scripts/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
COPY scripts/insight-admin.sh /usr/local/bin/insight-admin
COPY scripts/neat-insight-supervised.sh /usr/local/bin/neat-insight-supervised
COPY scripts/insight-network-test.sh /usr/local/bin/insight-network-test
COPY scripts/code-server-supervised.sh /usr/local/bin/code-server-supervised
COPY scripts/devkit.sh /usr/local/bin/devkit.sh
COPY scripts/install-devkit-docker.sh /usr/local/libexec/sima-sdk/devkit-container-remote.sh
COPY scripts/devkit-sync-rsync.sh /usr/local/bin/devkit-sync-rsync.sh
RUN chmod 755 /usr/local/bin/install-sysroot-overlay.sh && \
    chmod 755 /usr/local/bin/install-sdk-sysroot-overlay.sh && \
    chmod 755 /usr/local/bin/sysroot && \
    chmod 755 /usr/local/bin/neat-deps.sh && \
    chmod 755 /usr/local/bin/docker-entrypoint.sh && \
    chmod 755 /usr/local/bin/insight-admin && \
    chmod 755 /usr/local/bin/neat-insight-supervised && \
    chmod 755 /usr/local/bin/insight-network-test && \
    chmod 755 /usr/local/bin/code-server-supervised && \
    ln -sf /usr/local/bin/insight-admin /usr/local/bin/install-neat-insight && \
    chmod 755 /usr/local/bin/devkit.sh && \
    chmod 755 /usr/local/libexec/sima-sdk/devkit-container-remote.sh && \
    chmod 755 /usr/local/bin/devkit-sync-rsync.sh && \
    install-sdk-sysroot-overlay.sh && \
    if { [ "${SDK_APT_CHANNEL}" = daily ] || [ "${BASE_SDK_VERSION%%.*}" = 3 ]; }; then \
      /usr/bin/python3 /usr/local/bin/sysroot-directory.py init /opt/toolchain/aarch64/modalix; \
    fi

ARG NEAT_CORE_RESOLUTION_ATTEMPT=manual
RUN echo "Dependency resolution attempt: ${NEAT_CORE_RESOLUTION_ATTEMPT}" && \
    if [ -n "${NEAT_INSIGHT_BRANCH}${NEAT_INSIGHT_VERSION}" ]; then \
      /usr/local/bin/insight-admin update "${NEAT_INSIGHT_BRANCH:-main}" "${NEAT_INSIGHT_VERSION:-latest}"; \
    else \
      /usr/local/bin/insight-admin update; \
    fi && \
    chmod -R a+rwX "${NEAT_INSIGHT_VENV_DIR}"

COPY config/profile.d/*.sh /etc/profile.d/
RUN chmod 755 /etc/profile.d/neat-sdk-prompt.sh \
              /etc/profile.d/pkg-config-sysroot.sh

WORKDIR /workspace

COPY scripts/sdk-component-pins.py /usr/local/bin/sdk-component-pins.py

# Install the exact code-server release from the SDK dependency manifest.
RUN set -eux; \
    component_pins="$(python3 /usr/local/bin/sdk-component-pins.py /usr/local/share/sima-sdk/deps/manifest.json)"; \
    eval "${component_pins}"; \
    case "$(dpkg --print-architecture)" in \
      amd64) code_server_arch="amd64"; code_server_sha256="${CODE_SERVER_SHA256_AMD64}" ;; \
      arm64) code_server_arch="arm64"; code_server_sha256="${CODE_SERVER_SHA256_ARM64}" ;; \
      *) echo "Unsupported code-server architecture: $(dpkg --print-architecture)" >&2; exit 1 ;; \
    esac; \
    code_server_archive="code-server-${CODE_SERVER_VERSION}-linux-${code_server_arch}.tar.gz"; \
    curl -fsSL --retry 3 --retry-delay 2 \
      "https://github.com/coder/code-server/releases/download/v${CODE_SERVER_VERSION}/${code_server_archive}" \
      -o "/tmp/${code_server_archive}"; \
    echo "${code_server_sha256}  /tmp/${code_server_archive}" | sha256sum -c -; \
    mkdir -p "${CODE_SERVER_DIR}"; \
    tar -xzf "/tmp/${code_server_archive}" -C "${CODE_SERVER_DIR}" --strip-components=1; \
    rm -f "/tmp/${code_server_archive}"; \
    chmod -R a+rX "${CODE_SERVER_DIR}"; \
    "${CODE_SERVER_DIR}/bin/code-server" --config /dev/null --version

# SDK setup and Palette use the same qualification policy for managed agent installs.
COPY scripts/sdk-component-service.js /usr/local/lib/sima-sdk/component-service.js
COPY scripts/sdk-components.js /usr/local/bin/sdk-components.js
COPY scripts/sdk-code-server-cli.js /usr/local/bin/sdk-code-server-cli.js
RUN printf '#!/bin/sh\nexec node /usr/local/bin/sdk-components.js "$@"\n' > /usr/local/bin/sdk-components && \
    chmod 755 /usr/local/bin/sdk-components && \
    mv "${CODE_SERVER_DIR}/bin/code-server" "${CODE_SERVER_DIR}/bin/code-server-upstream" && \
    printf '#!/bin/sh\nexec node /usr/local/bin/sdk-code-server-cli.js "$@"\n' > "${CODE_SERVER_DIR}/bin/code-server" && \
    chmod 755 "${CODE_SERVER_DIR}/bin/code-server"

# Bundle our own extension from this SDK revision; setup copies it per user offline.
COPY vscode-extension/package.json vscode-extension/LICENSE /opt/sima-neat/vscode-extension/
COPY vscode-extension/src/ /opt/sima-neat/vscode-extension/src/
COPY components.json /opt/sima-neat/vscode-extension/components.json
COPY vscode-extension/media/ /opt/sima-neat/vscode-extension/media/
COPY vscode-extension/themes/ /opt/sima-neat/vscode-extension/themes/
# Brand the installed login page and browser icons before publishing the image.
# No test fixtures are copied into the runtime installation.
COPY tools/brand_code_server.py /usr/local/bin/sima-brand-code-server
COPY tools/patch_insight_browser_resolver.py /usr/local/bin/sima-patch-insight-browser-resolver
RUN python3 /usr/local/bin/sima-patch-insight-browser-resolver --server-dir "${CODE_SERVER_DIR}"
COPY tools/patch_insight_camera_permissions.py /usr/local/bin/sima-patch-insight-camera-permissions
RUN python3 /usr/local/bin/sima-patch-insight-camera-permissions --server-dir "${CODE_SERVER_DIR}"
COPY tools/browser-trust/ /usr/local/bin/browser-trust/
RUN python3 /usr/local/bin/sima-brand-code-server --server-dir "${CODE_SERVER_DIR}" \
    --icon /opt/sima-neat/vscode-extension/media/neat-logo.png
COPY scripts/install-neat-vscode-extension.py /usr/local/bin/sima-install-neat-extension
RUN chmod 755 /usr/local/bin/sima-install-neat-extension && \
    chmod -R a+rX /opt/sima-neat/vscode-extension

# Preinstall Neat Framework and resources
COPY scripts/install-neat-resources.sh /usr/local/bin/install-neat-resources.sh
RUN chmod 755 /usr/local/bin/install-neat-resources.sh
ARG SDK_PLATFORM_ONLY=0
ARG NEAT_CORE_SOURCE_REF=
ARG NEAT_CORE_SOURCE_REASON=
ARG NEAT_APPS_SOURCE_REF=
RUN echo "Neat Core resolution attempt: ${NEAT_CORE_RESOLUTION_ATTEMPT}" && \
    if [ "${SDK_PLATFORM_ONLY}" = 1 ]; then \
      install-neat-resources.sh --skip "platform-only SDK does not bundle Core"; \
    else \
      apt-get update --allow-releaseinfo-change && \
      NEAT_CORE_SOURCE_REF="${NEAT_CORE_SOURCE_REF}" \
      NEAT_CORE_SOURCE_REASON="${NEAT_CORE_SOURCE_REASON}" \
      NEAT_APPS_SOURCE_REF="${NEAT_APPS_SOURCE_REF}" \
      install-neat-resources.sh && \
      rm -rf /var/lib/apt/lists/*; \
    fi

# Apply volatile build identity only after the stable SDK/toolchain/resource layers. Keeping these
# values at the tail lets closely related images reuse the large layers below them.
ARG SDK_GIT_BRANCH=unknown
ARG SDK_GIT_HASH=nogit
ARG SDK_RELEASE_REF=unknown-nogit
ENV SDK_GIT_BRANCH="${SDK_GIT_BRANCH}"
ENV SDK_RELEASE_REF="${SDK_RELEASE_REF}"
ENV SDK_IMAGE_BRANCH="${SDK_GIT_BRANCH}"
ENV SDK_IMAGE_TAG="${SDK_RELEASE_REF}"
ENV SDK_PROMPT_HOSTNAME="neat-sdk-${SDK_RELEASE_REF}"
LABEL org.opencontainers.image.source="https://github.com/sima-neat/sdk" \
      org.opencontainers.image.revision="${SDK_GIT_HASH}" \
      org.opencontainers.image.version="${SDK_RELEASE_REF}" \
      com.sima.sdk.platform.version="${BASE_SDK_VERSION}" \
      com.sima.sdk.code-ui="code-server-v1"

COPY scripts/write-sdk-release.sh /usr/local/bin/write-sdk-release.sh
RUN node /usr/local/bin/components-catalog.js check-release /usr/local/share/sima-sdk/components.json "${SDK_RELEASE_REF}" && \
    chmod 755 /usr/local/bin/write-sdk-release.sh && \
    BASE_SDK_VERSION="$(cat "${SDK_PLATFORM_VERSION_FILE}")" write-sdk-release.sh

# Expose required ports
EXPOSE 9900 9999 10000 9000-9079 9100-9179 8081 8554

ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
CMD ["/bin/bash", "-l"]
