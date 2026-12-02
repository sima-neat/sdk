#!/bin/sh
# builddeb.sh SOURCE OBJTREE KERNELRELEASE: the kernel stand-in's packages, made as the kernel's
# scripts/package/builddeb makes them where pib package depends on it:
#   - version <upstream>-<n>, n one above OBJTREE/.version, which the kernel recipe's
#     populate_build.sh seeds from BUILD on a fresh tree (so a build from scratch is BUILD)
#     and which counts on in a rebuild of the same tree;
#   - arm64, owned by root, maintained by $DEBFULLNAME <$DEBEMAIL> (sbp/setup.sh exports them);
#   - left next to OBJTREE, where sbp collects them.
# linux-headers carries include/pib-fixture.h, which names the source commit: the smifb
# stand-in compiles it in. With a file BREAK in the source the build fails, on purpose.
set -eu
src=$1 obj=$2 release=$3
if [ -e "$src/BREAK" ]; then
    echo "kernel stand-in: BREAK is in the source, failing on purpose" >&2
    exit 1
fi
n=$(( $(cat "$obj/.version" 2>/dev/null || echo 0) + 1 ))
echo "$n" > "$obj/.version"
version="${release%%-*}-$n"
commit=$(git -C "$src" rev-parse HEAD)
staging="$obj/staging"
rm -rf "$staging"

# deb PACKAGE: staging/PACKAGE, its files in place, as ../PACKAGE_VERSION_arm64.deb
deb() {
    mkdir -p "$staging/$1/DEBIAN"
    cat > "$staging/$1/DEBIAN/control" <<EOF
Package: $1
Version: $version
Architecture: arm64
Maintainer: ${DEBFULLNAME:-unknown} <${DEBEMAIL:-unknown@localhost}>
Section: kernel
Priority: optional
Description: kernel stand-in for CI's real-sbp build of pib package
 Built from commit $commit.
EOF
    dpkg-deb --root-owner-group -Zgzip -b "$staging/$1" "$obj/../${1}_${version}_arm64.deb" > /dev/null
}

mkdir -p "$staging/linux-image-$release/boot"
echo "kernel stand-in $commit" > "$staging/linux-image-$release/boot/vmlinuz-$release"
deb "linux-image-$release"

headers="$staging/linux-headers-$release/usr/src/linux-headers-$release/include"
mkdir -p "$headers"
printf '#define PIB_FIXTURE_KERNEL "%s"\n' "$commit" > "$headers/pib-fixture.h"
deb "linux-headers-$release"

mkdir -p "$staging/linux-libc-dev/usr/include/linux"
printf '/* kernel stand-in %s */\n' "$commit" > "$staging/linux-libc-dev/usr/include/linux/pib-fixture.h"
deb linux-libc-dev
