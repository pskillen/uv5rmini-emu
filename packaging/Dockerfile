FROM ubuntu:24.04@sha256:541f4bc68ba6724c7bbf055e3f8e9fd1be134f690a5521a22e7904249ed82f09 AS base
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3
FROM base AS builder
RUN DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends gcc libc6-dev xz-utils
FROM base AS runtime
RUN DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-gdkpixbuf-2.0 xvfb xauth xdotool fonts-dejavu-core desktop-file-utils nodejs
