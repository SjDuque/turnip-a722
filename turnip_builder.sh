#!/bin/bash
#
# Turnip builder exclusively for Qualcomm Adreno 722 (chip_id 0x43020100).
#
# Builds the Freedreno Turnip Vulkan driver from upstream Mesa and applies the
# A722-focused patches in patches/. Two supported targets:
#   android  Android/Bionic KGSL build, packed as an AdrenoTools zip (default).
#   linux    Native ARM64 (aarch64) Linux msm build (Wayland + X11 WSI), packed
#            as a clean .tar.zst ICD bundle.
#
# Usage:
#   BUILD_VERSION=26.3.1 bash turnip_builder.sh
#   BUILD_VERSION=26.3.1 BUILD_TARGET=linux bash turnip_builder.sh
#
# Settings (environment variables, BUILD_VERSION required):
#   BUILD_VERSION     Release version, e.g. 26.3.1 (used in archive name and meta.json)
#   BUILD_TARGET      android (default) or linux
#   MESA_REPO         Mesa git repository   (default: upstream GitLab)
#   MESA_REF          Branch, tag, "latest-release", or commit (default: main)
#   BUILD_VARIANTS    "all" (default: base + gmem), or space-separated list
#   PATCH_DIR         Patch folder          (default: ./patches)
#   OUT_DIR           Output folder         (default: ./out)
#   ANDROID_NDK_HOME  Use an existing NDK instead of downloading NDK_VERSION
#   NDK_VERSION       NDK to download       (default: android-ndk-r30)
#   PATCH_ONLY=1      Clone and apply patches, then stop (no NDK, no compile)

set -euo pipefail

green='\033[0;32m'
yellow='\033[0;33m'
red='\033[0;31m'
nocolor='\033[0m'

rootdir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
workdir="$rootdir/turnip_workdir"
srcdir="$workdir/mesa"

BUILD_VERSION="${BUILD_VERSION:-}"
MESA_REPO="${MESA_REPO:-https://gitlab.freedesktop.org/mesa/mesa}"
MESA_REF="${MESA_REF:-main}"
BUILD_VARIANTS="${BUILD_VARIANTS:-all}"
PATCH_DIR="${PATCH_DIR:-$rootdir/patches}"
OUT_DIR="${OUT_DIR:-$rootdir/out}"
NDK_VERSION="${NDK_VERSION:-android-ndk-r30}"
PATCH_ONLY="${PATCH_ONLY:-0}"
BUILD_TARGET="${BUILD_TARGET:-android}"

ANDROID_CPU_FLAGS="${ANDROID_CPU_FLAGS:-}"
ANDROID_LTO="${ANDROID_LTO:-false}"

sdkver="36"
cver="36"
platform_sdkver="36"

DRIVER_NAME="${DRIVER_NAME:-Turnip A722}"
DRIVER_DESCRIPTION="${DRIVER_DESCRIPTION:-Turnip Vulkan driver for Adreno 722}"
DRIVER_AUTHOR="${DRIVER_AUTHOR:-SjDuque}"
ZIP_PREFIX="${ZIP_PREFIX:-Turnip-A722}"

info(){ echo -e "${green}$*${nocolor}"; }
warn(){
	echo -e "${yellow}WARNING: $*${nocolor}" >&2
	if [ -n "${GITHUB_ACTIONS:-}" ]; then echo "::warning::$*"; fi
}
die(){
	echo -e "${red}ERROR: $*${nocolor}" >&2
	if [ -n "${GITHUB_ACTIONS:-}" ]; then echo "::error::$*"; fi
	exit 1
}

run_all(){
	[ -n "$BUILD_VERSION" ] || die "BUILD_VERSION is not set (example: BUILD_VERSION=26.3.1 bash turnip_builder.sh)"

	case "$BUILD_TARGET" in
	android|linux) ;;
	*) die "BUILD_TARGET must be android or linux, not '$BUILD_TARGET'" ;;
	esac

	info "====== Turnip A722 $BUILD_VERSION ($BUILD_TARGET) ======"
	check_deps
	mkdir -p "$workdir"
	rm -rf "$OUT_DIR"
	mkdir -p "$OUT_DIR"

	if [ "$PATCH_ONLY" != "1" ] && [ "$BUILD_TARGET" = "android" ]; then
		prepare_ndk
	fi
	clone_mesa
	write_build_info

	local variant
	for variant in $(resolve_variants); do
		build_variant "$variant"
	done

	info "====== Done ======"
	ls -lh "$OUT_DIR"
}

check_deps(){
	local deps="git python3 patch"
	if [ "$PATCH_ONLY" != "1" ]; then
		deps="$deps meson ninja flex bison pkg-config"
		case "$BUILD_TARGET" in
		android)
			deps="$deps unzip curl zip"
			;;
		linux)
			deps="$deps cc c++ tar zstd"
			[ "$(uname -s)" = "Linux" ] || die "BUILD_TARGET=linux requires a Linux host"
			[ "$(uname -m)" = "aarch64" ] || die "BUILD_TARGET=linux requires a native aarch64 host (got $(uname -m))"
			;;
		esac
	fi

	echo "Checking dependencies ..."
	local missing=0 dep
	for dep in $deps; do
		if command -v "$dep" >/dev/null 2>&1; then
			echo -e "$green - $dep found $nocolor"
		else
			echo -e "$red - $dep not found $nocolor"
			missing=1
		fi
	done
	[ "$missing" = "0" ] || die "please install the missing dependencies"

	if [ "$PATCH_ONLY" != "1" ] && ! python3 -c "import mako" >/dev/null 2>&1; then
		echo "Installing python Mako ..."
		pip install mako >/dev/null || die "could not install python mako"
	fi
}

prepare_ndk(){
	local host_os="$(uname -s)"
	if [ -n "${ANDROID_NDK_HOME:-}" ]; then
		ndkroot="$ANDROID_NDK_HOME"
	elif [ "$host_os" = "Darwin" ] && [ -d "/opt/homebrew/share/android-commandlinetools/ndk" ]; then
		ndkroot="$(find /opt/homebrew/share/android-commandlinetools/ndk -mindepth 1 -maxdepth 1 -type d | sort -V | tail -n1)"
	else
		ndkroot="$workdir/$NDK_VERSION"
		if [ ! -d "$ndkroot" ]; then
			if [ "$host_os" = "Darwin" ]; then
				die "Android NDK not found; set ANDROID_NDK_HOME or install android-commandlinetools via Homebrew"
			fi
			echo "Downloading $NDK_VERSION ..."
			curl -fL --retry 3 -o "$workdir/$NDK_VERSION-linux.zip" \
				"https://dl.google.com/android/repository/$NDK_VERSION-linux.zip"
			echo "Extracting $NDK_VERSION ..."
			unzip -q "$workdir/$NDK_VERSION-linux.zip" -d "$workdir"
			rm -f "$workdir/$NDK_VERSION-linux.zip"
		fi
	fi

	local prebuilt="$ndkroot/toolchains/llvm/prebuilt"
	local candidate=""
	if [ "$host_os" = "Darwin" ]; then
		for tag in darwin-arm64 darwin-x86_64; do
			if [ -d "$prebuilt/$tag/bin" ]; then
				candidate="$prebuilt/$tag/bin"
				break
			fi
		done
	else
		for tag in linux-aarch64 linux-x86_64; do
			if [ -d "$prebuilt/$tag/bin" ]; then
				candidate="$prebuilt/$tag/bin"
				break
			fi
		done
	fi
	[ -n "$candidate" ] || die "NDK llvm prebuilt toolchain not found under $prebuilt"
	ndk="$candidate"

	cver="37"
	[ -f "$ndk/aarch64-linux-android${cver}-clang" ] || cver="36"
	[ -f "$ndk/aarch64-linux-android${cver}-clang" ] || cver="35"
	[ -f "$ndk/aarch64-linux-android${cver}-clang" ] || cver="34"
	[ -x "$ndk/aarch64-linux-android${cver}-clang" ] || die "NDK compiler not found in $ndk"
	sdkver="$cver"
	platform_sdkver="$cver"
	echo "NDK_VERSION=$(basename "$ndkroot"), compiler=android${cver}" > "$OUT_DIR/android-info.env"
}

clone_mesa(){
	if [ "${SKIP_CLONE:-0}" = "1" ] && [ -d "$srcdir/.git" ]; then
		info "Reusing existing Mesa checkout at $srcdir (SKIP_CLONE=1)"
	else
		if [ "$MESA_REF" = "latest-release" ]; then
			MESA_REF="$(git ls-remote --tags --refs "$MESA_REPO" 'refs/tags/mesa-*' \
				| awk '{print $2}' \
				| sed 's|^refs/tags/||' \
				| grep -E '^mesa-[0-9]+\.[0-9]+\.[0-9]+$' \
				| sort -V \
				| tail -n1)"
			[ -n "$MESA_REF" ] || die "could not resolve latest-release tag from $MESA_REPO"
			info "Resolved latest-release -> $MESA_REF"
		fi
		echo "Fetching Mesa $MESA_REF from $MESA_REPO ..."
		rm -rf "$srcdir"
		git init -q "$srcdir"
		git -C "$srcdir" remote add origin "$MESA_REPO"
		git -C "$srcdir" fetch -q --depth=1 origin "$MESA_REF"
		git -C "$srcdir" -c advice.detachedHead=false checkout -q FETCH_HEAD
	fi

	MESA_COMMIT="$(git -C "$srcdir" rev-parse HEAD)"
	MESA_COMMIT_DATE="$(git -C "$srcdir" log -1 --format=%cs HEAD)"
	MESA_VERSION="$(tr -d '[:space:]' < "$srcdir/VERSION")"

	local header="$srcdir/include/vulkan/vulkan_core.h" vk_patch vk_major_minor
	vk_patch="$(sed -n 's/^#define VK_HEADER_VERSION \([0-9][0-9]*\).*/\1/p' "$header")"
	vk_major_minor="$(sed -n 's/^#define VK_HEADER_VERSION_COMPLETE VK_MAKE_API_VERSION(0, \([0-9][0-9]*\), \([0-9][0-9]*\),.*/\1.\2/p' "$header")"
	VULKAN_VERSION="$vk_major_minor.$vk_patch"

	info "Mesa $MESA_VERSION, commit $MESA_COMMIT ($MESA_COMMIT_DATE), Vulkan $VULKAN_VERSION"
}

write_build_info(){
	cat <<EOF >"$OUT_DIR/build-info.env"
BUILD_VERSION=$BUILD_VERSION
MESA_REPO=$MESA_REPO
MESA_REF=$MESA_REF
MESA_COMMIT=$MESA_COMMIT
MESA_COMMIT_DATE=$MESA_COMMIT_DATE
MESA_VERSION=$MESA_VERSION
VULKAN_VERSION=$VULKAN_VERSION
EOF
}

resolve_variants(){
	if [ "$BUILD_VARIANTS" != "all" ]; then
		echo "$BUILD_VARIANTS"
		return
	fi
	echo "base"
	echo "gmem"
	local d
	if [ -d "$PATCH_DIR/variants" ]; then
		for d in "$PATCH_DIR"/variants/*/; do
			[ -d "$d" ] && basename "$d"
		done
	fi
	return 0
}

tree_state(){
	{
		git -C "$srcdir" diff HEAD --binary
		git -C "$srcdir" ls-files --others --exclude-standard
	} | {
		if command -v sha1sum >/dev/null 2>&1; then
			sha1sum
		else
			shasum -a 1
		fi
	}
}

apply_patch_dir(){
	local dir="$1" log="$2" f name before
	[ -d "$dir" ] || return 0

	local files=()
	while IFS= read -r f; do
		files+=("$f")
	done < <(find "$dir" -maxdepth 1 -type f \( -name '*.patch' -o -name '*.diff' -o -name '*.py' -o -name '*.sh' \) | LC_ALL=C sort)

	if [ "${#files[@]}" -eq 0 ]; then
		echo "No patches in ${dir#"$rootdir"/}"
		return 0
	fi

	for f in "${files[@]}"; do
		name="${f#"$PATCH_DIR"/}"
		if [ "${BUILD_VARIANT:-}" = "gmem" ] && [ "$(basename "$f")" = "tu-autotune-prefer-sysmem.py" ]; then
			echo "---- Skipping $name (BUILD_VARIANT=gmem)"
			printf '%s\tskipped\n' "$name" >> "$log"
			continue
		fi
		echo "---- Applying $name"
		before="$(tree_state)"
		case "$f" in
		*.patch|*.diff)
			if git -C "$srcdir" apply --check "$f" 2>/dev/null; then
				git -C "$srcdir" apply "$f"
			elif (cd "$srcdir" && patch -p1 -N --dry-run --silent < "$f" >/dev/null 2>&1); then
				echo "git apply refused $name, applying with patch (fuzz)"
				(cd "$srcdir" && patch -p1 -N < "$f")
			else
				(cd "$srcdir" && git apply --check -v "$f") || true
				die "$name does not apply to Mesa $MESA_COMMIT"
			fi
			;;
		*.py)
			(cd "$srcdir" && python3 "$f") || die "$name failed"
			;;
		*.sh)
			(cd "$srcdir" && bash "$f") || die "$name failed"
			;;
		esac

		if [ "$(tree_state)" = "$before" ]; then
			warn "$name made no changes (already upstream, or its anchor no longer matches)"
			printf '%s\tno-change\n' "$name" >> "$log"
		else
			printf '%s\tapplied\n' "$name" >> "$log"
		fi
	done
}

apply_android_ndk_fixes(){
	info "Applying Android/NDK fixes..."
	python3 - "$srcdir" <<'PY'
import pathlib, re, sys
root = pathlib.Path(sys.argv[1])

def sub_file(rel, old, new, regex=False):
    p = root / rel
    if not p.exists():
        return
    txt = p.read_text(encoding="utf-8")
    out = re.sub(old, new, txt) if regex else txt.replace(old, new)
    if out != txt:
        p.write_text(out, encoding="utf-8", newline="\n")

sub_file("include/android_stub/cutils/native_handle.h",
         "typedef const native_handle_t* buffer_handle_t;",
         "typedef void* buffer_handle_t;")
sub_file("src/util/u_gralloc/u_gralloc_fallback.c",
         ", hnd->handle",
         ", (void *)hnd->handle")
sub_file("src/vulkan/runtime/vk_android.c",
         r"([a-z_]+)->handle->",
         r"((const native_handle_t *)\1->handle)->",
         regex=True)
sub_file("src/vulkan/runtime/vk_android.c",
         "anb->handle->",
         "((const native_handle_t *)anb->handle)->")

meson_build = root / "meson.build"
if meson_build.exists():
    lines = meson_build.read_text(encoding="utf-8").splitlines(keepends=True)
    filtered = [ln for ln in lines if "-Werror=gnu-empty-initializer" not in ln]
    if len(filtered) != len(lines):
        meson_build.write_text("".join(filtered), encoding="utf-8", newline="\n")
PY
}

build_variant(){
	local variant="$1"
	local suffix="" label=""
	if [ "$variant" != "base" ]; then
		if [ "$variant" != "sysmem" ] && [ "$variant" != "gmem" ]; then
			[ -d "$PATCH_DIR/variants/$variant" ] || die "variant '$variant' has no folder patches/variants/$variant"
		fi
		suffix="-$variant"
		label=" ($variant)"
	fi

	info "==== Building $BUILD_VERSION$suffix ===="

	git -C "$srcdir" reset -q --hard HEAD
	git -C "$srcdir" clean -q -fdx

	local patchlog="$OUT_DIR/patches-$variant.txt"
	: > "$patchlog"

	export BUILD_VARIANT="$variant"
	apply_patch_dir "$PATCH_DIR" "$patchlog"
	if [ "$variant" != "base" ]; then
		apply_patch_dir "$PATCH_DIR/variants/$variant" "$patchlog"
	fi
	if [ "$BUILD_TARGET" = "linux" ]; then
		apply_patch_dir "$PATCH_DIR/linux" "$OUT_DIR/patches-linux-$variant.txt"
	fi

	git -C "$srcdir" diff --stat HEAD | tail -n 1

	if [ "$PATCH_ONLY" = "1" ]; then
		info "PATCH_ONLY=1, skipping compile for $variant"
		return 0
	fi

	if [ "$BUILD_TARGET" = "linux" ]; then
		compile_linux "$variant"
		package_linux_tarball "$variant" "$suffix"
	else
		apply_android_ndk_fixes
		compile_android "$variant"
		package_zip "$variant" "$suffix" "$label"
	fi
}

setup_android_toolchain(){
	local host_os host_arch pkg_cfg
	host_os="$(uname -s)"
	host_arch="$(uname -m)"
	pkg_cfg="$(command -v pkg-config)"

	local cc_prefix=""
	if command -v ccache >/dev/null 2>&1; then
		cc_prefix="'ccache', "
	fi

	cat <<EOF >"$workdir/android-aarch64.txt"
[binaries]
ar = '$ndk/llvm-ar'
c = [${cc_prefix}'$ndk/aarch64-linux-android${cver}-clang']
cpp = [${cc_prefix}'$ndk/aarch64-linux-android${cver}-clang++', '-fno-exceptions', '-fno-unwind-tables', '-fno-asynchronous-unwind-tables', '--start-no-unused-arguments', '-static-libstdc++', '--end-no-unused-arguments']
c_ld = 'lld'
cpp_ld = 'lld'
strip = '$ndk/llvm-strip'
pkg-config = ['env', 'PKG_CONFIG_LIBDIR=$ndk/pkg-config', '$pkg_cfg']

[built-in options]
c_args = ['-D__ANDROID__', '-Wno-error', '-Wno-error=gnu-empty-initializer', '-Wno-gnu-empty-initializer', '-Wno-deprecated-declarations', '-Wno-incompatible-pointer-types-discards-qualifiers', '-Wno-incompatible-pointer-types']
cpp_args = ['-D__ANDROID__', '-Wno-error', '-Wno-error=gnu-empty-initializer', '-Wno-gnu-empty-initializer', '-Wno-deprecated-declarations', '-Wno-incompatible-pointer-types-discards-qualifiers', '-Wno-incompatible-pointer-types']
EOF

	if [ -n "$ANDROID_CPU_FLAGS" ]; then
		local flags="" f
		for f in $ANDROID_CPU_FLAGS; do flags="$flags'$f', "; done
		cat <<EOF >>"$workdir/android-aarch64.txt"
# Append user CPU flags
EOF
		python3 - "$workdir/android-aarch64.txt" "$flags" <<'PY'
import pathlib, sys
p = pathlib.Path(sys.argv[1])
extra = [x.strip().strip("'") for x in sys.argv[2].split(",") if x.strip()]
txt = p.read_text(encoding="utf-8")
for key in ("c_args = [", "cpp_args = ["):
    idx = txt.index(key)
    end = txt.index("]", idx)
    add = "".join(f", '{x}'" for x in extra)
    txt = txt[:end] + add + txt[end:]
p.write_text(txt, encoding="utf-8", newline="\n")
PY
	fi

	cat <<EOF >>"$workdir/android-aarch64.txt"

[host_machine]
system = 'android'
cpu_family = 'aarch64'
cpu = 'armv8'
endian = 'little'
EOF

	lto_args=(-Db_lto=false)
	if [ "$ANDROID_LTO" = "thin" ] || [ "$ANDROID_LTO" = "full" ]; then
		lto_args=(-Db_lto=true -Db_lto_mode="$( [ "$ANDROID_LTO" = thin ] && echo thin || echo default )")
	fi
	echo "Host OS/arch: $host_os/$host_arch, CPU flags: ${ANDROID_CPU_FLAGS:-none}, LTO: $ANDROID_LTO"

	local build_sys="linux" build_fam="x86_64" build_cpu="x86_64"
	local host_cc="clang" host_cxx="clang++" host_ar="llvm-ar" host_strip="llvm-strip" host_ld="ld.lld"
	if [ "$host_os" = "Darwin" ]; then
		build_sys="darwin"
		host_cc="/usr/bin/clang"
		host_cxx="/usr/bin/clang++"
		host_ar="/usr/bin/ar"
		host_strip="/usr/bin/strip"
		host_ld="/usr/bin/ld"
	fi
	if [ "$host_arch" = "arm64" ] || [ "$host_arch" = "aarch64" ]; then
		build_fam="aarch64"
		build_cpu="$( [ "$host_os" = "Darwin" ] && echo arm64 || echo aarch64 )"
	fi

	cat <<EOF >"$workdir/native.txt"
[build_machine]
c = '$host_cc'
cpp = '$host_cxx'
ar = '$host_ar'
strip = '$host_strip'
system = '$build_sys'
cpu_family = '$build_fam'
cpu = '$build_cpu'
endian = 'little'
EOF
	if [ "$host_os" != "Darwin" ]; then
		cat <<EOF >>"$workdir/native.txt"
c_ld = '$host_ld'
cpp_ld = '$host_ld'
EOF
	fi
}

compile_android(){
	local variant="$1"
	builddir="$workdir/build-$variant"
	installdir="$workdir/install-$variant"
	rm -rf "$builddir" "$installdir"

	setup_android_toolchain

	echo "Configuring Android KGSL build ..."
	(cd "$srcdir" && meson setup "$builddir" \
		--cross-file "$workdir/android-aarch64.txt" \
		--native-file "$workdir/native.txt" \
		--prefix "$installdir" \
		-Dbuildtype=release \
		"${lto_args[@]}" \
		-Dstrip=true \
		-Dplatforms=android \
		-Dvideo-codecs= \
		-Dplatform-sdk-version="$platform_sdkver" \
		-Dandroid-stub=true \
		-Dgallium-drivers= \
		-Dvulkan-drivers=freedreno \
		-Dvulkan-beta=true \
		-Dfreedreno-kmds=kgsl \
		-Degl=disabled \
		-Dandroid-libbacktrace=disabled)

	echo "Compiling ..."
	ninja -C "$builddir" install

	[ -f "$installdir/lib/libvulkan_freedreno.so" ] || die "build failed, libvulkan_freedreno.so not found"
}

package_zip(){
	local variant="$1" suffix="$2" label="$3"
	local libdir="$installdir/lib"
	local zipname="$ZIP_PREFIX-$BUILD_VERSION$suffix.zip"
	local mesa_short="${MESA_VERSION%%-*}"

	cat <<EOF >"$libdir/meta.json"
{
  "schemaVersion": 1,
  "name": "$DRIVER_NAME $BUILD_VERSION$suffix",
  "description": "$DRIVER_DESCRIPTION$label",
  "author": "$DRIVER_AUTHOR",
  "packageVersion": "1",
  "vendor": "Mesa",
  "driverVersion": "Mesa $mesa_short Vulkan $VULKAN_VERSION",
  "minApi": 28,
  "libraryName": "libvulkan_freedreno.so"
}
EOF

	echo "Packing $zipname ..."
	(cd "$libdir" && zip -q -j "$OUT_DIR/$zipname" libvulkan_freedreno.so meta.json)
	[ -f "$OUT_DIR/$zipname" ] || die "failed to pack $zipname"
	cat "$libdir/meta.json"
	info "Created $OUT_DIR/$zipname"
}

compile_linux(){
	local variant="$1"
	builddir="$workdir/build-linux-$variant"
	installdir="$workdir/install-linux-$variant"
	rm -rf "$builddir" "$installdir"

	echo "Configuring native ARM64 Linux msm (Wayland + X11) build ..."
	(cd "$srcdir" && meson setup "$builddir" \
		--prefix "$installdir" \
		--libdir lib \
		-Dbuildtype=release \
		-Db_lto=false \
		-Dstrip=true \
		-Dplatforms=wayland,x11 \
		-Dgallium-drivers= \
		-Dvulkan-drivers=freedreno \
		-Dfreedreno-kmds=msm \
		-Dvulkan-beta=true \
		-Dshader-cache=enabled \
		-Dxmlconfig=disabled \
		-Dopengl=false \
		-Degl=disabled \
		-Dgbm=disabled \
		-Dglx=disabled \
		-Dllvm=disabled \
		-Dvideo-codecs=)

	echo "Compiling ..."
	ninja -C "$builddir" install

	[ -f "$installdir/lib/libvulkan_freedreno.so" ] || die "build failed, libvulkan_freedreno.so not found"
}

package_linux_tarball(){
	local variant="$1" suffix="$2"
	local lib="$installdir/lib/libvulkan_freedreno.so"
	local pkg="$workdir/pkg-linux-$variant"
	local name="$ZIP_PREFIX-$BUILD_VERSION$suffix-linux-aarch64.tar.zst"

	rm -rf "$pkg"
	mkdir -p "$pkg/usr/lib" "$pkg/usr/share/vulkan/icd.d"
	cp "$lib" "$pkg/usr/lib/"

	cat <<EOF >"$pkg/usr/share/vulkan/icd.d/freedreno_icd.aarch64.json"
{
    "ICD": {
        "api_version": "$VULKAN_VERSION",
        "library_arch": "64",
        "library_path": "/usr/lib/libvulkan_freedreno.so"
    },
    "file_format_version": "1.0.1"
}
EOF

	cat <<EOF >"$OUT_DIR/linux-info.env"
LINUX_BUILD_HOST=$(. /etc/os-release && echo "$PRETTY_NAME")
EOF

	echo "Packing $name ..."
	tar -C "$pkg" --zstd -cf "$OUT_DIR/$name" ./usr
	info "Created $OUT_DIR/$name"
}

run_all
