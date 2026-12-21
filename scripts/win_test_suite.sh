#!/usr/bin/env bash
# Windows platform-independent standard-library test suite driver.
#
# The suite is a manifest of self-contained AnLang programs under
# tests/win_suite/. Each program runs on the interpreter and as a native
# executable and must print the golden output in <name>.expected (or
# <name>.expected.windows for target-specific contracts such as ENOSYS).
#
# Host usage:
#   scripts/win_test_suite.sh list
#   scripts/win_test_suite.sh linux [--anlangc build/anlangc] [--only a,b]
#   scripts/win_test_suite.sh build-windows [--out build-win/win_suite]
#   scripts/win_test_suite.sh stage SHARE_DIR
#   scripts/win_test_suite.sh emit-cmd RUN_CMD [--out-file name]
#   scripts/win_test_suite.sh vm-commands SHARE_DIR
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
MANIFEST="$ROOT/tests/win_suite/manifest.txt"

die() {
  echo "win_test_suite: $*" >&2
  exit 1
}

usage() {
  cat <<'EOF'
usage: scripts/win_test_suite.sh <command> [options]

commands:
  list                         print the manifest (name, category, modes)
  linux                        check and run every test on host interpreter + native
  build-windows                cross-build every test to a Windows PE executable
  stage DIR                    stage Windows compiler, runtime, lib/std, tests, exes
  emit-cmd FILE                emit the CRLF Windows batch script for the guest
  vm-commands DIR              print host/guest commands to run in the win10 VM

options:
  --anlangc PATH               host anlangc for `linux` (default build/anlangc)
  --only a,b                   restrict to the listed test names
  --out DIR                    output directory for `build-windows`
  --exe-dir DIR                executable directory for `stage`
  --win-anlangc PATH           anlangc.exe for `stage` (default build-win/anlangc.exe)
  --runtime PATH               libanlangrt.a for `stage` (default build-win/libanlangrt.a)
  --staging-name NAME          guest staging/share directory name (default win_suite)
  --out-file NAME              guest output report filename (default win_suite_out.txt)
  -h, --help                   show this help

The manifest lives at tests/win_suite/manifest.txt.
EOF
}

manifest_rows() {
  local line name category modes
  [ -f "$MANIFEST" ] || die "manifest not found: $MANIFEST"
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in ''|\#*) continue ;; esac
    IFS=' ' read -r name category modes _ <<< "$line"
    [ -n "${name:-}" ] && [ -n "${category:-}" ] && [ -n "${modes:-}" ] ||
      die "malformed manifest line: $line"
    printf '%s\t%s\t%s\n' "$name" "$category" "$modes"
  done < "$MANIFEST"
}

selected_rows() {
  local only=$1 name category modes
  while IFS=$'\t' read -r name category modes; do
    if [ -n "$only" ]; then
      case ",$only," in
        *",$name,"*) ;;
        *) continue ;;
      esac
    fi
    printf '%s\t%s\t%s\n' "$name" "$category" "$modes"
  done < <(manifest_rows)
}

trim_last_zero_line() {
  local in=$1 out=$2
  if [ "$(tail -n 1 "$in")" = "0" ]; then
    sed '$d' "$in" > "$out"
  else
    cp "$in" "$out"
  fi
}

check_output() {
  local label=$1 got=$2 want=$3
  if cmp -s "$got" "$want"; then
    return 0
  fi
  die "$label output mismatch (got $got, expected $want)"
}

cmd=${1:-}
if [ -z "$cmd" ]; then
  usage >&2
  exit 2
fi
if [ "$cmd" = "-h" ] || [ "$cmd" = "--help" ]; then
  usage
  exit 0
fi
shift

anlangc=${ANLANG:-"$ROOT/build/anlangc"}
only=""
out=""
exe_dir="$ROOT/build-win/win_suite"
win_anlangc=${ANLANG_WIN_ANLANG:-"$ROOT/build-win/anlangc.exe"}
runtime=${ANLANG_WIN_RUNTIME:-"$ROOT/build-win/libanlangrt.a"}
staging_name="win_suite"
out_file="win_suite_out.txt"
positional=()

while [ $# -gt 0 ]; do
  case "$1" in
    --anlangc)
      [ $# -ge 2 ] || die "--anlangc requires a path"
      anlangc=$2
      shift 2
      ;;
    --only)
      [ $# -ge 2 ] || die "--only requires a comma-separated list"
      only=$2
      shift 2
      ;;
    --out)
      [ $# -ge 2 ] || die "--out requires a directory"
      out=$2
      shift 2
      ;;
    --exe-dir)
      [ $# -ge 2 ] || die "--exe-dir requires a directory"
      exe_dir=$2
      shift 2
      ;;
    --win-anlangc)
      [ $# -ge 2 ] || die "--win-anlangc requires a path"
      win_anlangc=$2
      shift 2
      ;;
    --runtime)
      [ $# -ge 2 ] || die "--runtime requires a path"
      runtime=$2
      shift 2
      ;;
    --staging-name)
      [ $# -ge 2 ] || die "--staging-name requires a name"
      staging_name=$2
      shift 2
      ;;
    --out-file)
      [ $# -ge 2 ] || die "--out-file requires a name"
      out_file=$2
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
      positional+=("$1")
      shift
      ;;
  esac
done

case "$cmd" in
  list)
    [ ${#positional[@]} -eq 0 ] || die "list takes no positional arguments"
    selected_rows "$only" | while IFS=$'\t' read -r name category modes; do
      printf '%s\t%s\t%s\n' "$name" "$category" "$modes"
    done
    ;;

  linux)
    [ ${#positional[@]} -eq 0 ] || die "linux takes no positional arguments"
    [ -x "$anlangc" ] || die "anlangc not found or not executable: $anlangc (run make)"
    tmp=$(mktemp -d "${TMPDIR:-/tmp}/anl-win-suite.XXXXXX")
    trap 'rm -rf "$tmp"' EXIT
    count=0
    while IFS=$'\t' read -r name category modes; do
      src="$ROOT/tests/win_suite/$name.anl"
      expected="$ROOT/tests/win_suite/$name.expected"
      [ -f "$src" ] || die "missing test source: $src"
      [ -f "$expected" ] || die "missing expected output: $expected"
      (cd "$ROOT" && "$anlangc" check "$src") >"$tmp/$name.check.out" 2>"$tmp/$name.check.err" ||
        die "$name: check failed ($(cat "$tmp/$name.check.err"))"
      [ -s "$tmp/$name.check.err" ] && die "$name: check wrote stderr"
      ran=""
      case ",$modes," in
        *",interpreter,"*)
          set +e
          (cd "$ROOT" && "$anlangc" run "$src") >"$tmp/$name.interp.out" 2>"$tmp/$name.interp.err"
          rc=$?
          set -e
          [ "$rc" -eq 0 ] || die "$name: interpreter exit $rc"
          [ -s "$tmp/$name.interp.err" ] && die "$name: interpreter wrote stderr: $(cat "$tmp/$name.interp.err")"
          trim_last_zero_line "$tmp/$name.interp.out" "$tmp/$name.interp.norm"
          check_output "$name interpreter" "$tmp/$name.interp.norm" "$expected"
          ran="${ran:+$ran,}interpreter"
          ;;
      esac
      case ",$modes," in
        *",native,"*)
          exe="$tmp/$name.bin"
          (cd "$ROOT" && "$anlangc" build "$src" -o "$exe") >"$tmp/$name.build.out" 2>"$tmp/$name.build.err" ||
            die "$name: native build failed: $(cat "$tmp/$name.build.err")"
          [ -s "$tmp/$name.build.err" ] && die "$name: build wrote stderr"
          set +e
          (cd "$ROOT" && "$exe") >"$tmp/$name.native.out" 2>"$tmp/$name.native.err"
          rc=$?
          set -e
          [ "$rc" -eq 0 ] || die "$name: native exit $rc"
          [ -s "$tmp/$name.native.err" ] && die "$name: native wrote stderr: $(cat "$tmp/$name.native.err")"
          check_output "$name native" "$tmp/$name.native.out" "$expected"
          ran="${ran:+$ran,}native"
          ;;
      esac
      [ -n "$ran" ] || die "$name: no modes selected in manifest"
      echo "ok: $name [$category] ($ran)"
      count=$((count + 1))
    done < <(selected_rows "$only")
    [ "$count" -gt 0 ] || die "no tests selected"
    echo "win suite linux ok: $count tests"
    ;;

  build-windows)
    [ ${#positional[@]} -eq 0 ] || die "build-windows takes no positional arguments"
    [ -x "$anlangc" ] || die "anlangc not found or not executable: $anlangc (run make)"
    clang=${ANLANG_CLANG:-$(command -v clang || true)}
    mingw=${ANLANG_MINGW_GCC:-$(command -v x86_64-w64-mingw32-gcc || command -v x86_64-w64-mingw32-gcc-16-posix || true)}
    [ -n "$clang" ] || die "clang not found; set ANLANG_CLANG"
    [ -n "$mingw" ] || die "MinGW gcc not found; set ANLANG_MINGW_GCC"
    [ -f "$runtime" ] || die "Windows runtime archive missing: $runtime (run make -f Makefile.win ...)"
    outdir=${out:-"$ROOT/build-win/win_suite"}
    mkdir -p "$outdir"
    count=0
    while IFS=$'\t' read -r name category modes; do
      src="$ROOT/tests/win_suite/$name.anl"
      [ -f "$src" ] || die "missing test source: $src"
      exe="$outdir/$name.exe"
      rm -f "$exe" "$exe.anlcache"
      (cd "$ROOT" && ANLANG_CLANG="$clang" ANLANG_MINGW_GCC="$mingw" \
        ANLANG_RUNTIME_ARCHIVE="$runtime" \
        "$anlangc" --target windows build "$src" -o "$exe") >"$outdir/$name.build.log" 2>&1 ||
        die "$name: Windows cross build failed: $(cat "$outdir/$name.build.log")"
      [ -f "$exe" ] || die "$name: missing output executable $exe"
      magic=$(head -c 2 "$exe" || true)
      [ "$magic" = "MZ" ] || die "$name: output is not a PE executable: $exe"
      echo "built: $name.exe"
      count=$((count + 1))
    done < <(selected_rows "$only")
    [ "$count" -gt 0 ] || die "no tests selected"
    echo "win suite windows build ok: $count executables ($outdir)"
    ;;

  stage)
    [ ${#positional[@]} -eq 1 ] || die "stage requires a directory"
    stagedir=${positional[0]}
    [ -f "$win_anlangc" ] || die "missing Windows compiler: $win_anlangc (run make -f Makefile.win ...)"
    [ -f "$runtime" ] || die "missing Windows runtime archive: $runtime"
    [ -d "$ROOT/lib/std" ] || die "missing standard library: $ROOT/lib/std"
    [ -d "$exe_dir" ] || die "missing Windows executables directory: $exe_dir (run build-windows first)"
    mkdir -p "$stagedir/lib" "$stagedir/tests/win_suite" "$stagedir/exe"
    rm -rf "$stagedir/lib/std" "$stagedir/lib/vendor"
    cp -Lr "$ROOT/lib/std" "$stagedir/lib/std"
    if [ -d "$ROOT/lib/vendor" ]; then
      cp -Lr "$ROOT/lib/vendor" "$stagedir/lib/vendor"
    fi
    rm -f "$stagedir/tests/win_suite/"*.anl "$stagedir/tests/win_suite/"*.expected* \
      "$stagedir/tests/win_suite/manifest.txt"
    cp "$ROOT"/tests/win_suite/*.anl "$ROOT"/tests/win_suite/*.expected* \
      "$ROOT/tests/win_suite/manifest.txt" "$stagedir/tests/win_suite/"
    cp "$win_anlangc" "$stagedir/anlangc.exe"
    cp "$runtime" "$stagedir/libanlangrt.a"
    rm -f "$stagedir/exe/"*.exe
    copied=0
    while IFS=$'\t' read -r name category modes; do
      exe="$exe_dir/$name.exe"
      [ -f "$exe" ] || die "missing built executable: $exe (run build-windows)"
      cp "$exe" "$stagedir/exe/$name.exe"
      copied=$((copied + 1))
    done < <(selected_rows "$only")
    echo "staged $copied tests in $stagedir"
    ;;

  emit-cmd)
    [ ${#positional[@]} -eq 1 ] || die "emit-cmd requires an output file"
    run_cmd=${positional[0]}
    mkdir -p "$(dirname "$run_cmd")"
    : > "$run_cmd"
    emit_line() {
      printf '%s\r\n' "$*" >> "$run_cmd"
    }
    emit_line '@echo off'
    emit_line 'setlocal'
    emit_line "set OUT=\\\\host.lan\\Data\\${out_file}"
    emit_line "robocopy \\\\host.lan\\Data\\${staging_name} C:\\${staging_name} /MIR /NFL /NDL /NJH /NJS /NP >nul"
    emit_line 'if errorlevel 8 ('
    emit_line '  echo ROBOCOPY_FAILED > "%OUT%"'
    emit_line '  exit /b 1'
    emit_line ')'
    emit_line "cd /d C:\\${staging_name}"
    emit_line 'echo == WIN_SUITE_START == > "%OUT%"'
    emit_line 'ver >> "%OUT%" 2>&1'
    emit_line 'echo == VERSION == >> "%OUT%"'
    emit_line 'anlangc.exe --version >> "%OUT%" 2>&1'
    emit_line 'echo VERSION_RC=%errorlevel% >> "%OUT%"'
    while IFS=$'\t' read -r name category modes; do
      emit_line "echo == ${name} INTERP == >> \"%OUT%\""
      emit_line "anlangc.exe run tests\\win_suite\\${name}.anl >> \"%OUT%\" 2>&1"
      emit_line "echo ${name}_INTERP_RC=%errorlevel% >> \"%OUT%\""
      emit_line "echo == ${name} NATIVE == >> \"%OUT%\""
      emit_line "exe\\${name}.exe >> \"%OUT%\" 2>&1"
      emit_line "echo ${name}_NATIVE_RC=%errorlevel% >> \"%OUT%\""
    done < <(selected_rows "$only")
    emit_line 'echo == WIN_SUITE_DONE == >> "%OUT%"'
    emit_line 'exit /b 0'
    echo "wrote guest batch: $run_cmd"
    ;;

  vm-commands)
    [ ${#positional[@]} -eq 1 ] || die "vm-commands requires the host share directory"
    sharedir=${positional[0]}
    cat <<EOF
# 1. Cross-build the suite executables and stage the share on this Linux host:
scripts/win_test_suite.sh build-windows
scripts/win_test_suite.sh stage "$sharedir/$staging_name"
# 2. Install the guest run script (CRLF) and trigger the guest agent loop:
[ -f "$sharedir/run.cmd" ] && cp "$sharedir/run.cmd" "$sharedir/run.cmd.bak_win_suite"
scripts/win_test_suite.sh emit-cmd "$sharedir/run.cmd"
touch "$sharedir/run.now"
# 3. Wait for the guest report:
#    guest output: \\\\host.lan\\Data\\${out_file}
#    host output:  $sharedir/${out_file}
#    guest log:    $sharedir/run.out (ends with ===END rc=... ===)
EOF
    ;;

  *)
    usage >&2
    die "unknown command: $cmd"
    ;;
esac
