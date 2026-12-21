# syntax=docker/dockerfile:1
ARG BASE_IMAGE
FROM ${BASE_IMAGE} AS common
ARG TARGETARCH
RUN test "$TARGETARCH" = amd64 \
 && groupadd --gid 10001 browser \
 && useradd --uid 10001 --gid 10001 --create-home --shell /bin/bash browser \
 && mkdir -p /opt/cedar/browser-smoke /opt/cedar/engine-trials /opt/cedar/oci /opt/pw \
 && chown -R browser:browser /opt/pw
WORKDIR /opt/cedar
COPY browser-smoke/fixture.html browser-smoke/fixture.html
COPY engine-trials/qt.py engine-trials/qt.py
COPY browser-runtime/oci/driver.py oci/driver.py
COPY browser-runtime/oci/check.sh oci/check.sh
COPY browser-runtime/oci/sbom.py oci/sbom.py
RUN echo '29a38df816a1ec53e1cb9bafe57cb254f03c7507979b5550fee00f8c09457d34  browser-smoke/fixture.html' | sha256sum --check \
 && chmod 0755 oci/check.sh
ENV PYTHONUNBUFFERED=1 PLAYWRIGHT_BROWSERS_PATH=/opt/pw HOME=/home/browser
# No browser sandbox bypass. The venue must support normal sandboxed execution.
FROM common AS qt-deps
RUN apt-get update -qq \
 && apt-get install -y --no-install-recommends libegl1 libgl1 libgles2 libopengl0 libxkbcommon0 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 libxcb-shape0 libxcb-xinerama0 libxcb-randr0 libxcb-render-util0 libxcb-image0 libxcb-xkb1 libasound2 libnss3 libxcomposite1 libxdamage1 libxrandr2 libxtst6 libdbus-1-3 libfontconfig1 libfreetype6 fonts-dejavu-core libglib2.0-0 libatomic1 libdrm2 libgbm1 libxshmfence1 libxcb-dri3-0 libxkbfile1 libxi6 libxfixes3 libxrender1 libx11-xcb1 libnspr4 \
 && rm -rf /var/lib/apt/lists/* \
 && python -m pip install --no-cache-dir --only-binary=:all: PySide6==6.9.3 \
 && python -c "from PySide6.QtWebEngineCore import QWebEnginePage; from PySide6.QtWidgets import QApplication" \
 && ldd /usr/local/lib/python3.12/site-packages/PySide6/Qt/libexec/QtWebEngineProcess >/tmp/qt-linkage.txt \
 && cat /tmp/qt-linkage.txt \
 && ! grep -F "not found" /tmp/qt-linkage.txt \
 && rm /tmp/qt-linkage.txt
FROM qt-deps AS qt
USER browser
ENTRYPOINT ["/opt/cedar/oci/check.sh"]
CMD ["qt"]
FROM common AS pw-deps
RUN python -m pip install --no-cache-dir --only-binary=:all: playwright==1.62.0 \
 && python -m playwright install --with-deps chromium --only-shell \
 && rm -rf /var/lib/apt/lists/* \
 && chmod -R a+rX /opt/pw
FROM pw-deps AS playwright
USER browser
ENTRYPOINT ["/opt/cedar/oci/check.sh"]
CMD ["playwright"]
FROM qt-deps AS combined
RUN python -m pip install --no-cache-dir --only-binary=:all: playwright==1.62.0 \
 && python -m playwright install --with-deps chromium --only-shell \
 && rm -rf /var/lib/apt/lists/* \
 && chmod -R a+rX /opt/pw
USER browser
ENTRYPOINT ["/opt/cedar/oci/check.sh"]
CMD ["combined"]
