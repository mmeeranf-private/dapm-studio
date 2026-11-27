# SPDX-License-Identifier: MIT
SUMMARY = "Lightweight C DAPM & ALSA control state daemon for embedded Linux"
DESCRIPTION = "Target-side NDJSON daemon reading ASoC debugfs trees, /proc/asound streams, and raw ALSA control ioctls over stdio."
HOMEPAGE = "https://github.com/mmeeranf-private/dapm-studio"
LICENSE = "MIT"
LIC_FILES_CHKSUM = "file://../../LICENSE;md5=2ba7998caaf1bb29c73418bd7eccd61a"

SRC_URI = "git://github.com/mmeeranf-private/dapm-studio.git;protocol=https;branch=main;tag=v${PV}"
SRCREV = "${AUTOREV}"
S = "${WORKDIR}/git/target/dapmd"

EXTRA_OEMAKE = "'CC=${CC}' 'CFLAGS=${CFLAGS}' 'LDFLAGS=${LDFLAGS}' 'PREFIX=${prefix}'"

do_compile() {
    oe_runmake
}

do_install() {
    oe_runmake install DESTDIR=${D}
}
