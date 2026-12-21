#!/usr/bin/env bash
# Build or verify the reproducible Windows distribution package.
#
# Usage:
#   scripts/win_package.sh [--skip-build] [--out DIR] [--cc PATH] [--ar PATH]
#                          [--jobs N] [--anlangc PATH] [--runtime PATH]
#                          [--version V]
#   scripts/win_package.sh verify --zip PATH [--manifest PATH]
#                                 [--sha256 PATH] [--version V]
#
# With --skip-build, the compiler/runtime are used as already built under
# build-win/ (or via --anlangc/--runtime). Otherwise Makefile.win is run with
# the MinGW-w64 toolchain first. Outputs go to dist/windows by default.
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)

die() {
  echo "win_package: $*" >&2
  exit 1
}

usage() {
  cat <<'EOF'
usage: scripts/win_package.sh [build] [options]
       scripts/win_package.sh verify --zip PATH [options]

build options:
  --skip-build        do not run Makefile.win first
  --out DIR           package output directory (default dist/windows)
  --cc PATH           MinGW-w64 gcc (default $ANLANG_WIN_CC, $CC, or on PATH)
  --ar PATH           MinGW-w64 ar (default $ANLANG_WIN_AR, $AR, or on PATH)
  --jobs N            parallel make jobs (default detected)
  --anlangc PATH      anlangc.exe (default build-win/anlangc.exe)
  --runtime PATH      libanlangrt.a (default build-win/libanlangrt.a)
  --version V         require this version

verify options:
  --zip PATH          package zip to verify
  --manifest PATH     external manifest (default sibling .manifest.json)
  --sha256 PATH       sha256 sidecar (default sibling .zip.sha256)
  --version V         require this version
  -h, --help          show this help

Examples:
  scripts/win_package.sh
  scripts/win_package.sh --skip-build --out dist/windows
  scripts/win_package.sh verify --zip dist/windows/anlangc-0.1.0-windows-x86_64.zip
EOF
}

cmd=build
case "${1:-}" in
  "" )
    ;;
  build|verify)
    cmd=$1
    shift
    ;;
  -h|--help)
    usage
    exit 0
    ;;
  -*)
    ;;
  *)
    die "unknown command: $1"
    ;;
esac

if [ "$cmd" = "verify" ]; then
  exec python3 "$ROOT/scripts/win_package.py" verify "$@"
fi

skip_build=0
out="$ROOT/dist/windows"
cc=${ANLANG_WIN_CC:-${CC:-}}
ar=${ANLANG_WIN_AR:-${AR:-}}
jobs=""
anlangc=""
runtime=""
version=""

while [ $# -gt 0 ]; do
  case "$1" in
    --skip-build)
      skip_build=1
      shift
      ;;
    --out)
      [ $# -ge 2 ] || die "--out requires a directory"
      out=$2
      shift 2
      ;;
    --cc)
      [ $# -ge 2 ] || die "--cc requires a path"
      cc=$2
      shift 2
      ;;
    --ar)
      [ $# -ge 2 ] || die "--ar requires a path"
      ar=$2
      shift 2
      ;;
    --jobs)
      [ $# -ge 2 ] || die "--jobs requires a number"
      case "$2" in
        ''|*[!0-9]*) die "--jobs requires a positive integer" ;;
      esac
      [ "$2" -gt 0 ] || die "--jobs requires a positive integer"
      jobs=$2
      shift 2
      ;;
    --anlangc)
      [ $# -ge 2 ] || die "--anlangc requires a path"
      anlangc=$2
      shift 2
      ;;
    --runtime)
      [ $# -ge 2 ] || die "--runtime requires a path"
      runtime=$2
      shift 2
      ;;
    --version)
      [ $# -ge 2 ] || die "--version requires a value"
      version=$2
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    -*)
      die "unknown argument: $1"
      ;;
    *)
      die "unexpected argument: $1"
      ;;
  esac
done

if [ -z "$jobs" ]; then
  jobs=$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 4)
fi

if [ "$skip_build" -eq 0 ]; then
  if [ -z "$cc" ]; then
    for cand in x86_64-w64-mingw32-gcc x86_64-w64-mingw32-gcc-16-posix; do
      tool=$(command -v "$cand" || true)
      if [ -n "$tool" ]; then cc=$tool; break; fi
    done
    [ -n "$cc" ] || die "MinGW-w64 gcc not found; set --cc or ANLANG_WIN_CC"
  fi
  if [ -z "$ar" ]; then
    for cand in x86_64-w64-mingw32-ar; do
      tool=$(command -v "$cand" || true)
      if [ -n "$tool" ]; then ar=$tool; break; fi
    done
    [ -n "$ar" ] || die "MinGW-w64 ar not found; set --ar or ANLANG_WIN_AR"
  fi
  make -f "$ROOT/Makefile.win" -C "$ROOT" -j"$jobs" CC="$cc" AR="$ar"
fi

[ -n "$anlangc" ] || anlangc="$ROOT/build-win/anlangc.exe"
[ -n "$runtime" ] || runtime="$ROOT/build-win/libanlangrt.a"
[ -f "$anlangc" ] || die "compiler executable missing: $anlangc (build first or use --anlangc)"
[ -f "$runtime" ] || die "runtime archive missing: $runtime (build first or use --runtime)"

args=(build --out "$out" --anlangc "$anlangc" --runtime "$runtime")
if [ -n "$version" ]; then
  args+=(--version "$version")
fi
exec python3 "$ROOT/scripts/win_package.py" "${args[@]}"
