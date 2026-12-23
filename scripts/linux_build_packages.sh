#!/bin/sh
# The Debian and Ubuntu packages needed to build the UI.
set -e
sudo apt-get update -q
sudo apt-get install -yq --no-install-recommends clang cmake libasound2-dev libfontconfig-dev \
    libfreetype-dev libssl-dev libwayland-dev libx11-xcb-dev libxcb1-dev libxkbcommon-dev \
    libxkbcommon-x11-dev libzstd-dev pkg-config
