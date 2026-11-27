# SPDX-License-Identifier: MIT
SUMMARY = "Host/workstation ASoC DAPM live graph workbench (backend + prebuilt UI)"
HOMEPAGE = "https://github.com/mmeeranf-private/dapm-studio"
LICENSE = "MIT"
LIC_FILES_CHKSUM = "file://LICENSE;md5=2ba7998caaf1bb29c73418bd7eccd61a"

SRC_URI = "git://github.com/mmeeranf-private/dapm-studio.git;protocol=https;branch=main;tag=v${PV}"
SRCREV = "${AUTOREV}"
S = "${WORKDIR}/git/host/backend"

inherit setuptools3

# Note: install target collector asset even when frontend dist/ is built separately
do_compile:prepend() {
    mkdir -p ${S}/dapm_studio/_assets
    cp ${WORKDIR}/git/target/collector_sh/dapm_collect.sh ${S}/dapm_studio/_assets/dapm_collect.sh
    chmod 0755 ${S}/dapm_studio/_assets/dapm_collect.sh
}

RDEPENDS:${PN} = "python3-asyncio python3-json python3-netclient"
