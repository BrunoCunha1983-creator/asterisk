ARG BUILD_FROM=debian:bookworm-slim

FROM ${BUILD_FROM} AS builder
ARG ASTERISK_VERSION=22.11.0
# Bound memory/CPU pressure on small HAOS VMs. Override at build time if needed.
ARG ASTERISK_BUILD_JOBS=2
ARG CHAN_DONGLE_REPO=https://github.com/wdoekes/asterisk-chan-dongle.git
ARG CHAN_DONGLE_REF=31eb619600d5ce93237cd440c72db0bc33d7adfe
ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential autoconf automake libtool pkg-config git ca-certificates wget patch bzip2 \
    libedit-dev libjansson-dev libxml2-dev libsqlite3-dev uuid-dev libssl-dev libncurses-dev \
    libcurl4-openssl-dev libsrtp2-dev libopus-dev libspeex-dev libspeexdsp-dev libgsm1-dev \
    libogg-dev libvorbis-dev libnewt-dev liburiparser-dev libxslt1-dev \
    && rm -rf /var/lib/apt/lists/*

ARG ASTERISK_SHA256=3bd5ee040509a3d3cd9b1ba9520c18e6ec0a7e7981ca68c457dcd36ba3c54d94
WORKDIR /src
RUN set -eu; \
    archive="asterisk-${ASTERISK_VERSION}.tar.gz"; \
    ok=0; \
    for url in \
      "https://downloads.asterisk.org/pub/telephony/asterisk/releases/${archive}" \
      "https://ftp3.us.freebsd.org/pub/pkgsrc/distfiles/asterisk-${ASTERISK_VERSION}/${archive}"; do \
      echo "Downloading ${url}"; \
      if wget --tries=3 --timeout=60 --no-verbose "$url" -O /tmp/asterisk.tar.gz && \
         echo "${ASTERISK_SHA256}  /tmp/asterisk.tar.gz" | sha256sum -c -; then \
        ok=1; break; \
      fi; \
      rm -f /tmp/asterisk.tar.gz; \
    done; \
    test "$ok" = 1 \
    && tar -xzf /tmp/asterisk.tar.gz \
    && mv asterisk-${ASTERISK_VERSION} asterisk \
    && rm /tmp/asterisk.tar.gz
WORKDIR /src/asterisk
RUN ./configure --with-pjproject-bundled --with-jansson-bundled \
    && make menuselect.makeopts \
    && menuselect/menuselect \
       --enable chan_pjsip \
       --enable res_pjsip \
       --enable res_pjsip_endpoint_identifier_ip \
       --enable res_http_websocket \
       --enable res_ari \
       --enable res_ari_channels \
       --enable res_ari_bridges \
       --enable res_ari_endpoints \
       --enable res_ari_recordings \
       --enable res_ari_playbacks \
       --enable app_audiosocket \
       --enable chan_audiosocket \
       --enable res_audiosocket \
       --enable app_queue \
       --enable app_confbridge \
       --enable app_voicemail \
       --enable app_mixmonitor \
       --enable app_chanspy \
       --enable app_page \
       --enable app_exec \
       --enable res_parking \
       --enable res_musiconhold \
       --enable cdr_csv \
       --enable cel_custom \
       --enable codec_alaw \
       --enable codec_ulaw \
       --enable codec_g722 \
       --enable codec_gsm \
       --enable codec_opus \
       --enable format_wav \
       --enable format_wav_gsm \
       --enable format_gsm \
       --enable CORE-SOUNDS-EN-WAV \
       --enable EXTRA-SOUNDS-EN-WAV \
       menuselect.makeopts

# Build PJPROJECT serially first, then the remaining Asterisk modules with
# bounded parallelism. NOISY_BUILD shows the real compiler failure.
RUN set -eu; \
    echo "Build resources:"; nproc; cat /proc/meminfo | head -n 5; df -h /src; \
    for p in /sys/fs/cgroup/memory.max /sys/fs/cgroup/memory.events; do \
      if [ -r "$p" ]; then echo "$p"; cat "$p"; fi; \
    done; \
    if ! make -j1 NOISY_BUILD=yes third-party; then \
      echo "PJPROJECT/third-party build failed; memory and filesystem status:"; \
      cat /proc/meminfo | head -n 5; df -h /src; \
      if [ -r /sys/fs/cgroup/memory.events ]; then cat /sys/fs/cgroup/memory.events; fi; \
      exit 1; \
    fi; \
    make -j"${ASTERISK_BUILD_JOBS}" NOISY_BUILD=yes \
    && make install DESTDIR=/stage

# FreePBX/Issabel's classic wake-up service uses the prompt named
# this-is-yr-wakeup-call. Prefer the Portuguese Disc-OS recording when the
# upstream archive is reachable; the image also generates its own deterministic
# PT-PT prompt later, so wake-up calls never depend on this download succeeding.
RUN set -eu; \
    mkdir -p /tmp/discosounds /stage/var/lib/asterisk/sounds/pt_BR; \
    archive=/tmp/Disc-OS-Sounds-1.0-pt_BR.tar.gz; \
    if wget -q --tries=3 --timeout=30 \
      "https://downloads.sourceforge.net/project/disc-os/Disc-OS%20Sounds/1.0-RELEASE/Disc-OS-Sounds-1.0-pt_BR.tar.gz" \
      -O "$archive" && tar -tzf "$archive" >/dev/null 2>&1; then \
        tar -xzf "$archive" -C /tmp/discosounds; \
        prompt="$(find /tmp/discosounds -type f \( -name 'this-is-yr-wakeup-call.wav' -o -name 'this-is-yr-wakeup-call.WAV' -o -name 'this-is-yr-wakeup-call.gsm' -o -name 'this-is-yr-wakeup-call.ulaw' -o -name 'this-is-yr-wakeup-call.alaw' \) | head -n 1)"; \
        if [ -n "$prompt" ]; then \
          ext="${prompt##*.}"; \
          cp "$prompt" "/stage/var/lib/asterisk/sounds/pt_BR/this-is-yr-wakeup-call.${ext}"; \
          echo "Disc-OS Portuguese wake-up prompt installed: ${ext}"; \
        else \
          echo "WARNING: Disc-OS archive did not contain this-is-yr-wakeup-call; using bundled fallback"; \
        fi; \
    else \
      echo "WARNING: Portuguese Disc-OS sounds unavailable; using bundled fallback"; \
    fi; \
    rm -rf "$archive" /tmp/discosounds

RUN git clone "$CHAN_DONGLE_REPO" /src/chan_dongle \
    && cd /src/chan_dongle \
    && git checkout "$CHAN_DONGLE_REF" \
    && ./bootstrap \
    && DESTDIR=/stage/usr/lib/asterisk/modules ./configure \
       --with-asterisk=/src/asterisk/include \
       --with-astversion="$ASTERISK_VERSION" \
    && make -j"${ASTERISK_BUILD_JOBS}" \
    && cp chan_dongle.so /stage/usr/lib/asterisk/modules/chan_dongle.so

FROM debian:bookworm-slim AS ava-build
ARG AVA_REF=52778d7748f3356f90a4a8d93b654b01f38c95b4
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates build-essential python3-dev python3-venv \
    && rm -rf /var/lib/apt/lists/*
RUN git init /opt/ava-source \
    && cd /opt/ava-source \
    && git remote add origin https://github.com/hkjarral/AVA-AI-Voice-Agent-for-Asterisk.git \
    && git fetch --depth 1 origin "$AVA_REF" \
    && git checkout --detach FETCH_HEAD \
    && test "$(git rev-parse HEAD)" = "$AVA_REF" \
    && python3 -m venv /opt/ava-venv \
    && /opt/ava-venv/bin/pip install --no-cache-dir -r requirements.txt \
    && /opt/ava-venv/bin/pip check

FROM debian:bookworm-slim
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates python3 python3-serial curl jq usbutils usb-modeswitch usb-modeswitch-data udev fail2ban nftables \
    espeak-ng sox tzdata libgomp1 libstdc++6 \
    libedit2 libxml2 libxslt1.1 libsqlite3-0 libuuid1 libssl3 libncurses6 libcurl4 libsrtp2-1 \
    libopus0 libspeex1 libspeexdsp1 libgsm1 libogg0 libvorbis0a libvorbisenc2 libvorbisfile3 \
    liburiparser1 libnewt0.52 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /stage/usr/ /usr/
COPY --from=builder /stage/var/lib/asterisk/ /var/lib/asterisk/
COPY --from=ava-build /opt/ava-venv /opt/ava-venv
COPY --from=ava-build /opt/ava-source/src /app/src
COPY --from=ava-build /opt/ava-source/main.py /app/main.py
COPY --from=ava-build /opt/ava-source/config /opt/ava-defaults
COPY --from=ava-build /opt/ava-source/LICENSE /usr/share/doc/asterisk-ha/AVA-LICENSE
RUN useradd --system --no-create-home --shell /usr/sbin/nologin bcava
COPY rootfs/ /

# Deterministic PT-PT wake-up prompt owned by this add-on. Asterisk's WAV reader
# expects telephony-friendly PCM, so resample eSpeak output to mono 8 kHz/16-bit.
RUN set -eu; \
    mkdir -p /var/lib/asterisk/sounds/ha; \
    espeak-ng -v pt-pt -s 145 -w /tmp/wakeup-ha-src.wav \
      "Bom dia. Esta e a sua chamada de despertar. Por favor, acorde."; \
    sox /tmp/wakeup-ha-src.wav -r 8000 -c 1 -b 16 /var/lib/asterisk/sounds/ha/wakeup-pt.wav; \
    rm -f /tmp/wakeup-ha-src.wav; \
    test -s /var/lib/asterisk/sounds/ha/wakeup-pt.wav

RUN set -eu; \
    chmod +x /usr/local/bin/asterisk-ha-start; \
    mkdir -p /config /share/asterisk-recordings /var/log/asterisk /var/log/asterisk/cdr-csv /var/log/asterisk/cdr-custom /var/log/asterisk/cel-custom /var/spool/asterisk /run/asterisk /run/fail2ban /data/fail2ban; \
    missing="$( { ldd /usr/sbin/asterisk; find /usr/lib/asterisk/modules -type f -name '*.so' -exec ldd {} \; ; } 2>/dev/null | grep 'not found' || true )"; \
    if [ -n "$missing" ]; then echo "Unresolved runtime libraries:"; echo "$missing"; exit 1; fi; \
    /usr/sbin/asterisk -V; \
    python3 -c 'import serial; print(serial.VERSION)'; \
    fail2ban-client -V; \
    python3 /opt/asterisk-ha/fail2ban_setup.py >/tmp/fail2ban-generated.json; \
    fail2ban-client -t; \
    rm -f /tmp/fail2ban-generated.json /data/fail2ban/fail2ban.sqlite3

EXPOSE 8099/tcp 5038/tcp 8088/tcp 5060/udp 5061/tcp 4569/udp
ENTRYPOINT ["/usr/local/bin/asterisk-ha-start"]
