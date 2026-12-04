# Neat Minimal

Neat Minimal은 Modalix 시스템 사용자 지정을 위한 작은 참조 이미지이면서 Neat Library를 바로 사용할 수 있는 개발 이미지입니다. Neat C++ 런타임, 시스템 Python PyNeat, sima-cli, Sentinel 모니터링을 미리 제공합니다.

## 포함된 구성 요소

WireGuard 커널 모듈(`wireguard.ko`)과 사용자 공간 패키지 `wireguard-tools`도 포함됩니다.

최소 eLxr 이미지는 Platform 3.0.1용이며 Neat/PyNeat 0.6.2, sima-cli 2.1.23, 고정 Sentinel, 시스템 pip를 포함합니다. [소스 레시피](../palette-image-builder/examples/neat-minimal/README.md)에 버전과 아티팩트 고정 정보가 있습니다. CI (continuous integration)는 서명된 SWU (software update package), 대응하는 공개 `ca.crt`, 패키지 매니페스트, SBOM (software bill of materials), 레시피, 체크섬, 다운로드 메타데이터를 `sdk/neat-minimal`로 게시합니다. 개인 서명 키는 폐기합니다.

## DevKit에서 다운로드

다운로드와 업데이트는 로컬 콘솔 또는 승인된 업데이트 에이전트를 통해 **DevKit에서** 실행합니다. 호스트나 SSH (Secure Shell)는 필요하지 않습니다. 호환 Modalix eLxr와 sima-cli가 있어야 합니다. 빈 보드나 호환되지 않는 보드는 플랫폼 초기 프로비저닝 절차를 사용하세요.

아래 명령은 `main`에서 게시된 검증에 성공한 최신 Neat Minimal 이미지를 다운로드합니다.

```bash
sima-cli neat download sdk/neat-minimal --install-dir neat-minimal
```

## DevKit에서 검증 및 설치

같은 게시 빌드의 SWU와 `ca.crt`를 사용하세요. 다운로드 디렉터리에서 체크섬을 확인하고 `downloaded-image.swu`를 정확한 파일명으로 바꿉니다. 첫 업데이트 명령은 미리 확인하고 다음 명령은 로컬로 적용한 뒤 성공하면 재부팅합니다.

```bash
cd neat-minimal
sha256sum -c SHA256SUMS
SWU=downloaded-image.swu
sudo sima-cli update "$SWU" --signing-cert ca.crt --dryrun
sudo sima-cli update "$SWU" --signing-cert ca.crt --reboot
```

재부팅 후 DevKit에서 로컬 슬롯 상태와 런타임을 확인합니다.

```bash
sudo sima-cli update --inspect
uname -r
sima-cli --version
python3 -c 'import pyneat; print(pyneat)'
systemctl is-active simaai-sentinel
```

## DevKit에서 컨테이너 실행

Docker Engine, CLI, containerd, runc가 사전 설치되어 있습니다. Docker와 containerd는 ext4 `/data` 파티션이 마운트된 후 시작됩니다. Docker는 `overlay2`를 사용하고 이미지, 컨테이너, 볼륨을 `/data/docker`에 저장합니다. containerd는 `/data/containerd`를 사용합니다. 컨테이너 스토리지는 데이터 파티션 공간을 사용하며 OverlayFS 루트 파일 시스템과 분리됩니다.

```bash
sudo docker info
sudo docker run --rm hello-world
```

테스트에는 레지스트리 연결이 필요합니다. ARM64 컨테이너 이미지를 사용하세요. Docker는 `sudo`로 실행합니다. 이미지는 `sima` 사용자에게 Docker 그룹 접근 권한을 부여하거나 데몬을 TCP로 노출하지 않습니다. CI는 패키지 바이너리, 구성, 서비스, 커널 기능을 확인합니다. 보드 부팅과 컨테이너 실행은 별도의 하드웨어 검증 단계입니다.

## 프로덕션 배포와 SSH

게시된 예제는 공용 `sima / edgeai` 콘솔/SSH 로그인이 있는 **개발 이미지**이며 공용 `root / root` 콘솔/SSH 로그인도 제공합니다. root SSH는 인증된 공개 키도 허용하므로 Kerrigan에서 보드를 등록하고 관리할 수 있습니다. 기존 쓰기 가능 오버레이가 기본값을 바꿀 수 있습니다. 이 자격 증명과 SSH 설정은 프로덕션 보안 프로필이 아닙니다.

프로덕션 장비에서는 장치가 인증된 업데이트를 가져오고 로컬에서 서명을 검증하는 방식을 권장합니다. 원격 셸이 필요하지 않으면 프로덕션 이미지의 SSH 서비스와 소켓 활성화를 비활성화하고 예제 SSH 정책 및 공용 암호를 제거하세요. 승인된 초기 설정·복구 경로는 유지합니다. 원격 관리가 필요하면 접근 정책을 명시적으로 설계하고 강화하세요.

프로덕션 업데이트 CA (certificate authority)는 배포 전에 독립적으로 프로비저닝하고 일반 업데이트에서 유지합니다. CI 예제는 빌드마다 CA가 바뀝니다. SWU와 함께 새 CA를 받는 것은 개발 편의 기능이며 독립적인 프로덕션 신뢰 루트가 아닙니다. 체크섬은 신뢰 CA를 통한 서명 검증을 대신하지 못합니다. 장치 내 업데이트는 인바운드 관리 접근 필요성을 줄이지만 그 자체로 보안을 보장하지 않습니다.

컨테이너 검사는 실제 부팅, 추론, 업데이트 검증을 대신하지 않습니다. 커스텀 빌드는 [Neat Minimal 레시피](../palette-image-builder/examples/neat-minimal/README.md)를 따르세요.

## 호스트에서 디스크 이미지 다운로드

최초 eMMC 플래시에는 호스트에서 `-t img`로 압축된 디스크 이미지를 다운로드합니다. 이 옵션은 `metadata-img.json`을 선택하며 기본 패키지는 계속 SWU를 다운로드합니다. 아래 명령은 Ubuntu 또는 macOS에서 디스크 이미지 리소스 세트를 검증합니다.

```bash
sima-cli neat download sdk/neat-minimal -t img \
  --install-dir neat-minimal-img
cd neat-minimal-img
shasum -a 256 -c SHA256SUMS-img
```

`.img.gz`는 압축된 상태로 유지합니다. 호환 SiMa TFTP 아카이브를 별도로 다운로드하고 [보드 최초 플래시](palette-image-builder-flashing.md)를 따르세요. 패키지 다운로드만으로 보드를 플래시하지는 않습니다.

## WireGuard를 포함한 사용자 지정 커널

Neat Minimal은 고정 Neat 입력과 함께 `CONFIG_WIREGUARD=m`인 Modalix 커널 및 `wireguard-tools`를 기본 포함합니다. [Neat Minimal 빌드 레시피](../palette-image-builder/examples/neat-minimal/README.md)에서 소스 준비, 커널 패키지 빌드, 서명된 이미지 조립을 따르세요. 커밋은 `kernel-source.json`에 기록됩니다. DevKit에서 `modinfo wireguard`, `sudo modprobe wireguard`, `wg --version`으로 확인합니다. 피어 키, 경로, 서비스는 별도 설정하며 터널은 자동 시작하지 않습니다.


커널 패키지에는 `wireguard.ko` 모듈이 포함됩니다.
