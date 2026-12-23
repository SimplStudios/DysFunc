#!/bin/sh
# DysFunction One-Line Installer (Linux & macOS, POSIX sh — works with both `sh` and `bash`)
# Made by SimplStudios — free, open-source file organizer (CLI command: dysfunc)
#
# Install from GitHub:
#   curl -fsSL https://raw.githubusercontent.com/SimplStudios/DysFunc/main/install.sh | sudo sh
#
# User-only install (no sudo):
#   curl -fsSL https://raw.githubusercontent.com/SimplStudios/DysFunc/main/install.sh | sh -s -- --user
#
# Local install (inside repo folder):
#   sudo sh install.sh
#   sh install.sh --user
#   sh install.sh --prefix /path/to/prefix

set -eu

REPO_OWNER="SimplStudios"
REPO_NAME="DysFunc"
REPO_BRANCH="${DYSFUNC_BRANCH:-main}"
ARCHIVE_URL="${DYSFUNC_ARCHIVE_URL:-https://github.com/${REPO_OWNER}/${REPO_NAME}/archive/refs/heads/${REPO_BRANCH}.tar.gz}"

# Supported POSIX OS check (Linux & macOS; Windows uses install.ps1)
OS_NAME="$(uname -s)"
case "$OS_NAME" in
  Linux|Darwin) ;;
  *)
    echo ""
    echo "Hey there! install.sh supports Linux and macOS."
    echo "On Windows, run install.ps1 in PowerShell instead!"
    echo "Detected OS: ${OS_NAME}"
    echo ""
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
    -h|--help)
      echo "DysFunction Installer by SimplStudios (Linux & macOS)"
      echo "CLI command: dysfunc"
      echo ""
      echo "One-line GitHub install:"
      echo "  curl -fsSL https://raw.githubusercontent.com/${REPO_OWNER}/${REPO_NAME}/${REPO_BRANCH}/install.sh | sudo sh"
      echo ""
      echo "Options:"
      echo "  (default)        Install system-wide (/usr/local — run with sudo)"
      echo "  --user           Install just for you (~/.local)"
      echo "  --prefix DIR     Install into a custom folder"
      exit 0
      ;;
    *)
      echo "Unknown option: $1 (try --help)"
      exit 1
      ;;
  esac
done

# Locate Python 3 (3.8+)
if ! command -v python3 >/dev/null 2>&1; then
  echo ""
  echo "DysFunction needs Python 3 (3.8 or newer), and I couldn't find it."
  echo "Install it with your package manager, for example:"
  echo "  Ubuntu/Debian: sudo apt install python3"
  echo "  Fedora:        sudo dnf install python3"
  echo "  Arch:          sudo pacman -S python"
  echo "  macOS:         brew install python3"
  exit 1
fi

PY_BIN="$(command -v python3)"
PY_OK="$("$PY_BIN" -c 'import sys; print(1 if sys.version_info >= (3, 8) else 0)')"
if [ "$PY_OK" != "1" ]; then
  PY_VER="$("$PY_BIN" -c 'import sys; print(".".join(map(str, sys.version_info[:3])))')"
  echo "DysFunction needs Python 3.8+, but found Python ${PY_VER}. Please upgrade Python 3."
  exit 1
fi

if [ "$MODE" = "custom" ]; then
  PREFIX="$CUSTOM_PREFIX"
elif [ "$MODE" = "user" ]; then
  PREFIX="${HOME}/.local"
else
  PREFIX="/usr/local"
fi

BIN_DIR="${PREFIX}/bin"
LIB_DIR="${PREFIX}/share/dysfunc"
BIN_LINK="${BIN_DIR}/dysfunc"

# Helper: find nearest existing parent directory to test write permissions
check_dir="$PREFIX"
while [ ! -e "$check_dir" ] && [ "$check_dir" != "/" ]; do
  check_dir="$(dirname "$check_dir")"
done

if [ ! -w "$check_dir" ] || { [ -e "$BIN_DIR" ] && [ ! -w "$BIN_DIR" ]; } || { [ -e "$LIB_DIR" ] && [ ! -w "$LIB_DIR" ]; }; then
  if [ "$MODE" = "system" ] && [ "$(id -u)" -ne 0 ]; then
    echo ""
    echo "Installing to ${PREFIX} needs root permissions."
    echo "Re-run with sudo:"
    echo "  curl -fsSL https://raw.githubusercontent.com/${REPO_OWNER}/${REPO_NAME}/${REPO_BRANCH}/install.sh | sudo sh"
    echo ""
    echo "Or install just for your user without sudo:"
    echo "  curl -fsSL https://raw.githubusercontent.com/${REPO_OWNER}/${REPO_NAME}/${REPO_BRANCH}/install.sh | sh -s -- --user"
    exit 1
  fi
fi

# Helper: read sudo's secure_path when readable (works when running via sudo)
get_sudo_secure_path() {
  line=""
  if [ -r /etc/sudoers ]; then
    line="$(grep -hE '^[[:space:]]*Defaults([^#]*[[:space:],])?secure_path[[:space:]]*=' /etc/sudoers /etc/sudoers.d/* 2>/dev/null | tail -n 1 || true)"
  fi
  if [ -n "$line" ]; then
    echo "$line" | sed -E 's/.*secure_path[[:space:]]*=[[:space:]]*"?([^"]*)"?.*/\1/'
  fi
}

# Temp directory cleanup (used when fetching directly from GitHub via curl/wget)
TMP_DIR=""
cleanup() {
  if [ -n "$TMP_DIR" ] && [ -d "$TMP_DIR" ]; then
    rm -rf "$TMP_DIR"
  fi
}
trap cleanup EXIT INT TERM

# Decide between local folder install vs remote GitHub download (curl | sh)
SOURCE_DIR=""
if [ -n "${0:-}" ] && [ -f "$0" ]; then
  CANDIDATE_DIR="$(CDPATH='' cd -- "$(dirname "$0")" 2>/dev/null && pwd || true)"
  if [ -n "$CANDIDATE_DIR" ] && [ -d "${CANDIDATE_DIR}/dysfunc_cli" ] && [ -f "${CANDIDATE_DIR}/dysfunc" ]; then
    SOURCE_DIR="$CANDIDATE_DIR"
  elif [ -n "$CANDIDATE_DIR" ] && [ -d "${CANDIDATE_DIR}/dysfunc/dysfunc_cli" ] && [ -f "${CANDIDATE_DIR}/dysfunc/dysfunc" ]; then
    SOURCE_DIR="${CANDIDATE_DIR}/dysfunc"
  fi
fi

# Two-line double-bordered DysFunction ASCII banner
cat <<'EOF'

  ____              _____                 _   _
 |  _ \ _   _ ___  |  ___|   _ _ __   ___| |_(_) ___  _ __
 | | | | | | / __| | |_ | | | | '_ \ / __| __| |/ _ \| '_ \
 | |_| | |_| \__ \ |  _|| |_| | | | | (__| |_| | (_) | | | |
 |____/ \__, |___/ |_|   \__,_|_| |_|\___|\__|_|\___/|_| |_|
        |___/

  ╔════════════════════════════════════════════════════════╗
  ║  Welcome to DysFunction  ·  v4.0.2                     ║
  ║  by SimplStudios  ·  Organize your digital life        ║
  ╚════════════════════════════════════════════════════════╝
EOF

if [ -z "$SOURCE_DIR" ]; then
  echo "  Downloading DysFunction from github.com/${REPO_OWNER}/${REPO_NAME} (${REPO_BRANCH})..."

  if ! command -v tar >/dev/null 2>&1; then
    echo "Oops: 'tar' is needed to unpack DysFunction. Install it with your package manager."
    exit 1
  fi

  TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/dysfunc-install.XXXXXX")"
  ARCHIVE_FILE="${TMP_DIR}/dysfunc.tar.gz"

  if command -v curl >/dev/null 2>&1; then
    if ! curl -fsSL "$ARCHIVE_URL" -o "$ARCHIVE_FILE"; then
      echo ""
      echo "Couldn't download DysFunc from:"
      echo "  ${ARCHIVE_URL}"
      echo "Check your internet connection and make sure the repo is public and pushed to '${REPO_BRANCH}'."
      exit 1
    fi
  elif command -v wget >/dev/null 2>&1; then
    if ! wget -qO "$ARCHIVE_FILE" "$ARCHIVE_URL"; then
      echo ""
      echo "Couldn't download DysFunc from:"
      echo "  ${ARCHIVE_URL}"
      echo "Check your internet connection and make sure the repo is public and pushed to '${REPO_BRANCH}'."
      exit 1
    fi
  else
    echo "Oops: neither 'curl' nor 'wget' was found. Install curl and try again."
    exit 1
  fi

  EXTRACT_DIR="${TMP_DIR}/extract"
  mkdir -p "$EXTRACT_DIR"
  if ! tar -xzf "$ARCHIVE_FILE" -C "$EXTRACT_DIR"; then
    echo "Oops: downloaded archive looks corrupted. Try running the command again."
    exit 1
  fi

  # Support repo files at top level OR nested inside a dysfunc/ subfolder
  for cand in "$EXTRACT_DIR"/* "$EXTRACT_DIR"/*/dysfunc; do
    if [ -d "${cand}/dysfunc_cli" ] && [ -f "${cand}/dysfunc" ]; then
      SOURCE_DIR="$cand"
      break
    fi
  done

  if [ -z "$SOURCE_DIR" ]; then
    echo ""
    echo "Oops: downloaded the repo, but couldn't find dysfunc_cli/ and dysfunc inside it."
    echo "Make sure you pushed the contents of the dysfunc/ folder to ${REPO_OWNER}/${REPO_NAME}."
    exit 1
  fi
fi

echo "  Installing DysFunction into ${LIB_DIR}..."
mkdir -p "$BIN_DIR" "$LIB_DIR"

# Replace any previous install cleanly (including legacy src/ layout)
rm -rf "${LIB_DIR}/src" "${LIB_DIR}/dysfunc_cli" "${LIB_DIR}/dysfunc" "${LIB_DIR}/docs"
cp -r "${SOURCE_DIR}/dysfunc_cli" "${LIB_DIR}/dysfunc_cli"
cp "${SOURCE_DIR}/dysfunc" "${LIB_DIR}/dysfunc"
if [ -d "${SOURCE_DIR}/docs" ]; then
  cp -r "${SOURCE_DIR}/docs" "${LIB_DIR}/docs"
fi
for extra_doc in README.md CHANGELOG.md PRIVACY_AND_DISCLAIMER.md; do
  if [ -f "${SOURCE_DIR}/${extra_doc}" ]; then
    cp "${SOURCE_DIR}/${extra_doc}" "${LIB_DIR}/${extra_doc}"
  fi
done

# Strip any cached bytecode copied from a local folder
find "${LIB_DIR}" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
find "${LIB_DIR}" -type f \( -name "*.pyc" -o -name "*.pyo" \) -delete 2>/dev/null || true

# Ensure world-readable permissions even if root runs with a strict umask (e.g. 077)
chmod -R a+rX "${LIB_DIR}"
chmod 755 "${LIB_DIR}/dysfunc"

# Primary symlink
ln -sf "${LIB_DIR}/dysfunc" "${BIN_LINK}"
echo "  Linked command: ${BIN_LINK}"

# Fix `sudo: dysfunc: command not found` on distros where sudo's secure_path omits /usr/local/bin
SUDO_CAN_FIND=0
SUDO_FALLBACK_LINK=""

if [ "$MODE" = "system" ]; then
  SECURE_PATH="$(get_sudo_secure_path)"
  if [ -n "$SECURE_PATH" ]; then
    case ":${SECURE_PATH}:" in
      *":${BIN_DIR}:"*)
        SUDO_CAN_FIND=1
        ;;
      *)
        echo "  Note: sudo's secure_path (${SECURE_PATH}) does not include ${BIN_DIR}."
        if [ -d /usr/bin ] && [ -w /usr/bin ]; then
          case ":${SECURE_PATH}:" in
            *":/usr/bin:"*)
              if [ ! -e /usr/bin/dysfunc ] || [ -L /usr/bin/dysfunc ]; then
                ln -sf "${LIB_DIR}/dysfunc" /usr/bin/dysfunc
                SUDO_FALLBACK_LINK="/usr/bin/dysfunc"
                SUDO_CAN_FIND=1
                echo "  Also linked: /usr/bin/dysfunc (so \`sudo dysfunc\` works directly)"
              else
                echo "  Skipped /usr/bin/dysfunc (a non-symlink file already exists there)."
              fi
              ;;
          esac
        fi
        ;;
    esac
  else
    if command -v sudo >/dev/null 2>&1; then
      if sudo -n sh -c 'command -v dysfunc' >/dev/null 2>&1; then
        SUDO_CAN_FIND=1
      fi
    fi
  fi
fi

# Verify the installed command actually runs
if ! "$BIN_LINK" --version >/dev/null 2>&1; then
  echo ""
  echo "  Uh oh: ${BIN_LINK} was created, but failed to execute."
  echo "  Check if ${LIB_DIR} is mounted with 'noexec', or test with:"
  echo "    ${PY_BIN} ${LIB_DIR}/dysfunc --version"
  exit 1
fi

INSTALLED_VER="$("$BIN_LINK" --version)"
echo "  Verified: ${INSTALLED_VER} runs cleanly!"
echo ""

if [ "$MODE" = "system" ]; then
  echo "  All done! Run it from anywhere:"
  echo "    dysfunc"
  if [ "$SUDO_CAN_FIND" = "1" ]; then
    echo "    sudo dysfunc           (great for USB / SD / MP3 player drives)"
  else
    echo "    sudo ${BIN_LINK}       (use full path if \`sudo dysfunc\` says command not found)"
  fi
  echo "    dysfunc --dry-run      (preview without changing anything)"
elif [ "$MODE" = "user" ]; then
  echo "  Installed for your user only (${BIN_LINK})."
  echo "  Run it with:"
  echo "    dysfunc"
  echo ""
  echo "  Heads up about \`sudo\`:"
  echo "    \`sudo dysfunc\` will say 'command not found' for --user installs because"
  echo "    sudo strips ~/.local/bin via secure_path. When you need root, run:"
  echo "      sudo ${BIN_LINK}"
  echo "    Or install system-wide with:"
  echo "      curl -fsSL https://raw.githubusercontent.com/${REPO_OWNER}/${REPO_NAME}/${REPO_BRANCH}/install.sh | sudo sh"
else
  echo "  Installed into ${BIN_LINK}."
  echo "  Run it directly with:"
  echo "    ${BIN_LINK}"
fi

# Friendly PATH reminder
case ":${PATH}:" in
  *":${BIN_DIR}:"*)
    echo ""
    echo "  If your current shell cached 'command not found', run: hash -r"
    ;;
  *)
    if [ -z "$SUDO_FALLBACK_LINK" ]; then
      echo ""
      echo "  Heads up: ${BIN_DIR} isn't in your PATH yet."
      echo "  Add this line to ~/.bashrc or ~/.zshrc, then open a new terminal:"
      echo "    export PATH=\"${BIN_DIR}:\$PATH\""
    fi
    ;;
esac

echo ""
echo "  You're all set — run \`dysfunc\` whenever you're ready."
echo ""
