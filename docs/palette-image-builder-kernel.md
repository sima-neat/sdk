# Build Kernel Packages

Build custom Modalix kernel Debian packages with `pib package`. Compilation runs inside the PIB (Palette Image Builder) container using its bundled compiler and build tools.

First follow [Custom Image Workflow](palette-image-builder.md) through project creation, image configuration, signing setup, and board login. Return here **before building the image**, and run these commands from that project directory on your computer.

This flow supports `minimal` and `palette`, optionally with your own U-Boot and ATF (Arm Trusted Firmware): see [Optional: U-Boot and ATF](#optional-u-boot-and-atf). A `securepalette` image on your own keys needs both, plus a re-keyed tRoot: see [Your own boot firmware](palette-image-builder-reference.md#your-own-boot-firmware).

## 1. Choose and commit the kernel source

Choose one source method. The local-source example below starts from the upstream commit used in our Platform 3.0.0/3.0.1 tests. For a different platform release, select its compatible source and configuration.

### Local changes

On macOS, edit kernel checkouts on a case-sensitive filesystem: the source contains case-only filename collisions. Alternatively, use Neat Minimal’s bare-repository helper. A local repository must contain its own complete objects; filtered/shared clones and Git worktrees are not supported. Its Git configuration must not contain credentials.

```bash
git clone https://github.com/SiMa-ai/simaai-linux.git ../simaai-linux
KERNEL_BASE=d0e1422923f0ce920928c405ca6d5ec40d8fa23b
git -C ../simaai-linux switch -c my-kernel "$KERNEL_BASE"
```

Edit the configuration or source you need, then commit those specific files. For configuration changes, start with `simaai_modalix_defconfig`. The example stages that file; stage any other intended source changes explicitly.

```bash
git -C ../simaai-linux add arch/arm64/configs/simaai_modalix_defconfig
git -C ../simaai-linux commit -m 'Customize the Modalix kernel configuration'
export PIB_KERNEL_SRC="$(cd ../simaai-linux && pwd)"
```

PIB builds committed objects, not uncommitted working-tree edits. It mounts the local Git directory read-only. Keep the kernel package name `linux-image-6.18.3-modalix` and the release-compatible UAPI (userspace application programming interface) and FIT (Flattened Image Tree) packaging. Configuration changes such as `CONFIG_WIREGUARD=m` are allowed; changing the kernel release/name causes PIB to stop after the build.

### Public repository or fork

To build a public fork instead of a local repository, select its URL and branch or full commit. Use a plain HTTPS URL without credentials:

```bash
unset PIB_KERNEL_SRC
export PIB_KERNEL_URL='https://github.com/<you>/simaai-linux.git'
export PIB_KERNEL_REF='<branch-or-full-commit>'
```

Without source overrides, PIB uses its configured public kernel repository and `master`. A branch is resolved again on each run and can move. Prefer a full commit for repeatable builds, and retain the resolved commit printed by PIB with your build records.

## 2. Build and check the packages

Create the kernel FIT signing key once per project, then build using your selected source:

```bash
pib keys fit
pib package -p linux
```

Expected files in `custom-debs/`:

| Package | Purpose |
|---|---|
| `linux-image-6.18.3-modalix` | Kernel, its in-tree modules, and boot files including `boot/fitImage` |
| `linux-headers-6.18.3-modalix` | Headers for compiling modules against this kernel |
| `linux-libc-dev` | Userspace kernel headers |

For `palette` projects, PIB also rebuilds the smifb and lttng module packages against the new kernel headers.

Review the final messages before continuing. A missing FIT or different SiMa UAPI headers is a compatibility issue to investigate, not evidence that the image is ready to boot. A valid FIT signature also does not configure the board’s bootloader trust or establish secure-boot enforcement.

## Optional: U-Boot and ATF

Every flavor boots the same kernel, U-Boot and ATF; only the tRoot differs. To ship U-Boot and ATF built with your own keys, create the ROT key once, then build ATF in a separate run from the kernel:

```bash
pib keys rot
pib package -p atf
```

`-p atf` first builds U-Boot with the kernel's FIT key, then builds ATF, whose `fip.bin` carries that U-Boot and is signed with `keys/rot-key.pem`. It puts `u-boot-modalix` and `atf-modalix` in `custom-debs/`. Keep the two together: `pib build` refuses a custom U-Boot without the ATF built with it. Only `securepalette` makes the board enforce these keys. See [Building U-Boot and ATF](palette-image-builder-reference.md#building-u-boot-and-atf).

## 3. Include the kernel in your image

The packages are now in `custom-debs/`. Continue with [Build and verify](palette-image-builder.md#5-build-and-verify) in Custom Image Workflow to sign them and assemble the image, then follow its deployment steps. Building packages alone does not update a DevKit.

For a complete example with `CONFIG_WIREGUARD=m` and checks to run after boot, see [Neat Minimal](palette-image-builder-neat-minimal.md#custom-kernel-with-wireguard).

## Rebuilds and recovery

PIB rebuilds when the source commit, recipe, or FIT key changes. To force a clean kernel rebuild after fixing a failure, keep the same source settings and run:

```bash
pib package -p linux -t clean+
```

Build state, logs, and ccache live in the Docker package volume, normally `pib-package-<uid>`. Set `PIB_PACKAGE_VOLUME` to a dedicated name when keeping projects separate. Standalone `-p smifb` or `-p lttng` builds require the project’s kernel to match the one in that volume; a mismatch is refused. Rebuild the project’s kernel first. Initial downloads and uncached builds need substantial time and space; requirements depend on the host, configuration, and image flavor.
