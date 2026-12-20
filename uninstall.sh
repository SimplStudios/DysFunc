#!/bin/sh
# DysFunction Uninstaller (Linux & macOS, POSIX sh — works with `curl ... | sudo sh`)
#
# One-line uninstall:
#   curl -fsSL https://raw.githubusercontent.com/SimplStudios/DysFunc/main/uninstall.sh | sudo sh
#
# User-only uninstall:
#   curl -fsSL https://raw.githubusercontent.com/SimplStudios/DysFunc/main/uninstall.sh | sh -s -- --user

set -eu

case "$(uname -s)" in
  Linux|Darwin) ;;
  *)
    echo "uninstall.sh supports Linux and macOS."
    exit 1
    ;;
esac

MODE="system"
CUSTOM_PREFIX=""

while [ $# -gt 0 ]; do
  case "$1" in
    --user)
      MODE="user"
      shift
      ;;
    --prefix)
      if [ $# -lt 2 ]; then
        echo "Oops: --prefix needs a directory path."
        exit 1
      fi
      MODE="custom"
      CUSTOM_PREFIX="$2"
      shift 2
      ;;
    *)
      echo "Unknown option: $1"
      exit 1
      ;;
  esac
done

if [ "$MODE" = "custom" ]; then
  PREFIX="$CUSTOM_PREFIX"
elif [ "$MODE" = "user" ]; then
  PREFIX="${HOME}/.local"
else
  PREFIX="/usr/local"
fi

BIN_LINK="${PREFIX}/bin/dysfunc"
LIB_DIR="${PREFIX}/share/dysfunc"

if [ -L "$BIN_LINK" ] || [ -e "$BIN_LINK" ]; then
  rm -f "$BIN_LINK"
fi

# Remove /usr/bin/dysfunc ONLY if it is a symlink pointing to our LIB_DIR
if [ "$MODE" = "system" ] && [ -L /usr/bin/dysfunc ]; then
  target="$(readlink /usr/bin/dysfunc || true)"
  if [ "$target" = "${LIB_DIR}/dysfunc" ]; then
    rm -f /usr/bin/dysfunc
  fi
fi

if [ -d "$LIB_DIR" ]; then
  rm -rf "$LIB_DIR"
fi

echo ""
echo "  DysFunction has been uninstalled from ${PREFIX}."
echo "  Your files, drives, and reports were untouched."
echo "  Thanks for giving it a spin — have a wonderful day!"
echo ""
