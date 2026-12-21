#!/bin/sh
set -eu
[ "$(id -u)" -ne 0 ]
[ -z "${QTWEBENGINE_DISABLE_SANDBOX:-}" ]
case "${1:-}" in
  qt) python /opt/cedar/engine-trials/qt.py ;;
  playwright) python /opt/cedar/oci/driver.py ;;
  combined) python /opt/cedar/engine-trials/qt.py; python /opt/cedar/oci/driver.py ;;
  sbom) python /opt/cedar/oci/sbom.py ;;
  inventory) python --version; python -m pip list --format=json; dpkg-query -W -f='${Package}\t${Version}\n' ;;
  *) printf 'usage: check.sh qt|playwright|combined|inventory|sbom\n' >&2; exit 64 ;;
esac
