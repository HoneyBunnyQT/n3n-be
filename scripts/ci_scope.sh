#!/bin/sh
#
# Copyright (C) Honey Bunny QT
# SPDX-License-Identifier: AGPL-3.0-only
#
# What of tests.yml a run needs: its jobs on macOS and Windows runners and
# those that make packages take most of the workflow's time - and macOS
# minutes count ten times, Windows' twice - while most pushes change
# nothing they would find.  So on a push they run only where its files
# say so; every night that brought commits (nightly.yml), on a pull
# request and by hand, all of them run.
#
#   ci_scope.sh EVENT [BEFORE AFTER]
#
# EVENT is github.event_name, BEFORE and AFTER the commits a push went
# from and to.  Prints, for $GITHUB_OUTPUT:
#
#   macos=true|false     the macOS jobs
#   windows=true|false   the Windows jobs
#   packages=true|false  the packages (Debian, RPM, OpenWrt)
#   cross=JSON           the matrix of the cross builds: all of them, or
#                        only those for Windows, which no other job of a
#                        push compiles (quick.yml runs ARM and MIPS)

event="$1"
before="$2"
after="$3"

# Unfortunately, the ubuntu mingw package names dont follow the same
# naming convention as every other cross-compiler.
mingw='{"arch":"i686-w64-mingw32","package_suffix":"mingw-w64-i686"},
{"arch":"x86_64-w64-mingw32","package_suffix":"mingw-w64-x86-64"}'
# The mips ones are assumed to produce working code, not confirmed; they
# are compiled dynamically against normal libc, so will not work on
# openwrt.
others='{"arch":"arm-linux-gnueabi"},{"arch":"aarch64-linux-gnu"},
{"arch":"mips-linux-gnu"},{"arch":"mipsel-linux-gnu"}'

all() {
    echo "macos=true"
    echo "windows=true"
    echo "packages=true"
    echo "cross=[$(echo "$others,$mingw" | tr -d '\n')]"
    exit 0
}

[ "$event" = push ] || all
# a new branch, or a commit that is not there (a forced push): all
case "$before" in
    ""|0000000000000000000000000000000000000000) all ;;
esac
files=$(git diff --name-only "$before" "$after" 2>/dev/null) || all
[ -n "$files" ] || all

changed() {
    echo "$files" | grep -Eq "$1" && echo true || echo false
}

# what every system builds with, and these workflows themselves
build='^(configure\.ac|autogen\.sh|config\.mak\.in|VERSION)$|(^|/)Makefile$'
build="$build|^scripts/(version|ci_[a-z]*)\.sh\$"
build="$build|^\.github/workflows/(tests|openwrt|nightly)\.yml\$"
[ "$(changed "$build")" = true ] && all

macos='^src/tuntap_osx\.c$|^tests/macos/|^packages/macos/'
windows='^src/win32/|^apps/n3n-(service|be-tray)|^tests/windows/'
windows="$windows|^packages/windows/|^scripts/check_xp_imports\.sh\$"
packages='^packages/|^debian/|^nm/'

echo "macos=$(changed "$macos")"
echo "windows=$(changed "$windows")"
echo "packages=$(changed "$packages")"
echo "cross=[$(echo "$mingw" | tr -d '\n')]"
