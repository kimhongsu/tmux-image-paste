#!/bin/sh
# The Arch Linux packages needed to build the UI and the pacman package.
set -e
sudo pacman -S --needed --noconfirm base-devel clang cmake alsa-lib fontconfig freetype2 openssl \
    wayland libx11 libxcb libxkbcommon libxkbcommon-x11 zstd pkgconf go rust python
