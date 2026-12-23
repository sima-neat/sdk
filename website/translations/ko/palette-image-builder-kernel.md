# 커널 패키지 빌드

`pib package`로 사용자 지정 Modalix 커널 Debian 패키지를 만듭니다. 컴파일은 컴파일러와 빌드 도구가 포함된 PIB (Palette Image Builder) 컨테이너 안에서 실행됩니다.

먼저 [사용자 지정 이미지 워크플로](palette-image-builder.md)에 따라 프로젝트 생성, 이미지 구성, 서명 설정, 보드 로그인 설정을 완료하세요. **이미지를 빌드하기 전에** 여기로 돌아와 호스트의 프로젝트 디렉터리에서 다음 명령을 실행하세요.

이 절차는 `minimal`과 `palette`를 지원하며, 선택적으로 자체 U-Boot와 ATF (Arm Trusted Firmware)도 사용할 수 있습니다([선택 사항: U-Boot 및 ATF](#optional-u-boot-and-atf) 참조). 자체 키를 사용하는 `securepalette` 이미지에는 둘 다 필요하며, 재키잉한 tRoot도 필요합니다. [사용자 부트 펌웨어](palette-image-builder-reference.md#your-own-boot-firmware)를 참조하세요.

## 1. 커널 소스 선택 및 커밋

다음 방법 중 하나를 선택합니다. 로컬 예제는 Platform 3.0.0/3.0.1 테스트에 사용한 커밋에서 시작합니다. 다른 릴리스는 호환 소스와 설정을 선택하세요.

### 로컬 변경

macOS에서는 대소문자를 구분하는 파일 시스템에서 편집하세요. 소스에 대소문자만 다른 경로가 있습니다. Neat Minimal의 bare 저장소 도우미도 사용할 수 있습니다. 로컬 저장소는 자체 객체를 완전히 포함해야 하며 필터·공유 클론과 Git worktree는 지원하지 않습니다. Git 설정에 자격 증명을 넣지 마세요.

```bash
git clone https://github.com/SiMa-ai/simaai-linux.git ../simaai-linux
KERNEL_BASE=d0e1422923f0ce920928c405ca6d5ec40d8fa23b
git -C ../simaai-linux switch -c my-kernel "$KERNEL_BASE"
```

필요한 설정이나 소스를 편집하고 해당 파일만 커밋합니다. 설정 변경은 `simaai_modalix_defconfig`에서 시작하세요. 예제는 이 파일을 스테이징하며 다른 변경도 명시적으로 추가합니다.

```bash
git -C ../simaai-linux add arch/arm64/configs/simaai_modalix_defconfig
git -C ../simaai-linux commit -m 'Customize the Modalix kernel configuration'
export PIB_KERNEL_SRC="$(cd ../simaai-linux && pwd)"
```

PIB는 커밋된 객체를 빌드하며 로컬 Git 디렉터리는 읽기 전용입니다. 패키지 이름 `linux-image-6.18.3-modalix`와 호환 UAPI (userspace application programming interface)/FIT (Flattened Image Tree) 패키징을 유지하세요. `CONFIG_WIREGUARD=m` 같은 설정 변경은 허용되지만 커널 릴리스나 이름을 바꾸면 빌드 후 중단됩니다.

### 공개 저장소 또는 포크

로컬 대신 공개 포크를 빌드하려면 URL과 브랜치 또는 전체 커밋을 선택합니다. 자격 증명이 없는 HTTPS URL을 사용하세요.

```bash
unset PIB_KERNEL_SRC
export PIB_KERNEL_URL='https://github.com/<you>/simaai-linux.git'
export PIB_KERNEL_REF='<branch-or-full-commit>'
```

별도 지정이 없으면 설정된 공개 커널 저장소와 `master`를 사용합니다. 브랜치는 실행마다 확인하므로 바뀔 수 있습니다. 반복 가능한 빌드에는 전체 커밋을 사용하고 PIB가 출력한 커밋을 기록하세요.

## 2. 패키지 빌드 및 확인

프로젝트마다 커널 FIT 서명 키를 한 번 만든 다음 선택한 소스로 빌드하세요.

```bash
pib keys fit
pib package -p linux
```

`custom-debs/`의 예상 파일:

| 패키지 | 용도 |
|---|---|
| `linux-image-6.18.3-modalix` | 커널, 트리 내 모듈, `boot/fitImage` 등 부팅 파일 |
| `linux-headers-6.18.3-modalix` | 이 커널용 모듈을 컴파일하는 헤더 |
| `linux-libc-dev` | 사용자 공간 커널 헤더 |

`palette` 프로젝트에서는 새 커널 헤더를 사용해 smifb 및 lttng 모듈 패키지도 다시 빌드합니다.

마지막 메시지를 검토하세요. FIT 누락이나 SiMa UAPI 차이는 조사할 호환성 문제입니다. 유효한 FIT 서명만으로 보드 부트로더 신뢰나 보안 부팅 강제가 설정되지는 않습니다.

## 선택 사항: U-Boot 및 ATF

모든 플레이버는 같은 커널, U-Boot, ATF로 부팅하며 tRoot만 다릅니다. 자체 키로 빌드한 U-Boot와 ATF를 배포하려면 ROT 키를 한 번 만든 다음, 커널과 별도 실행으로 ATF를 빌드하세요.

```bash
pib keys rot
pib package -p atf
```

`-p atf`는 먼저 커널의 FIT 키로 U-Boot를 빌드한 다음 ATF를 빌드합니다. ATF의 `fip.bin`에는 그 U-Boot가 들어 있으며 `keys/rot-key.pem`으로 서명됩니다. `custom-debs/`에 `u-boot-modalix`와 `atf-modalix`를 넣습니다. 두 패키지를 함께 유지하세요. `pib build`는 함께 빌드한 ATF가 없는 사용자 지정 U-Boot를 거부합니다. 보드가 이 키를 강제하게 하는 것은 `securepalette`뿐입니다. [U-Boot 및 ATF 빌드](palette-image-builder-reference.md#building-u-boot-and-atf)를 참조하세요.

## 3. 이미지에 커널 포함

패키지가 `custom-debs/`에 생성되었습니다. 사용자 지정 이미지 워크플로의 [빌드 및 확인](palette-image-builder.md#5-build-and-verify)으로 돌아가 패키지를 서명하고 이미지를 조립한 후 배포 단계를 따르세요. 패키지를 빌드하는 것만으로 DevKit이 업데이트되지는 않습니다.

`CONFIG_WIREGUARD=m`을 사용하는 전체 예제와 부팅 후 확인 절차는 [Neat Minimal](palette-image-builder-neat-minimal.md#custom-kernel-with-wireguard)을 참조하세요.

## 재빌드 및 복구

소스 커밋, 레시피, FIT 키가 바뀌면 재빌드합니다. 실패 원인을 해결한 후 클린 빌드를 강제하려면 같은 소스 설정으로 실행합니다.

```bash
pib package -p linux -t clean+
```

상태, 로그, ccache는 보통 Docker 볼륨 `pib-package-<uid>`에 있습니다. 프로젝트 분리는 `PIB_PACKAGE_VOLUME`에 전용 이름을 지정합니다. 단독 smifb/lttng 빌드는 프로젝트와 볼륨의 커널이 일치해야 하며 불일치하면 거부합니다. 먼저 프로젝트 커널을 다시 빌드하세요. 초기 다운로드와 캐시 없는 빌드의 시간·공간은 호스트, 설정, 이미지 종류에 따라 다릅니다.
