# turnip-a722

Automated upstream-tracking Mesa Turnip Vulkan driver for **Qualcomm Adreno 722** (`chip_id 0x43020100`), targeting **Android (`kgsl`)** and **native ARM64 Linux (`msm`, Wayland + X11)** with zero Windows, Winlator, Zink, or clock-forcing modifications.

## Releases

- **Stable (`mesa-X.Y.Z`):** Built automatically from the latest stable Mesa release tag (`26.3.x`).
- **Nightly (`mesa-nightly-YYYYMMDD`, pre-release):** Built from Mesa `main` (`27.0.0-devel`) whenever `src/freedreno`, `src/vulkan/runtime`, or `src/util/u_gralloc` changes.

Every release ships two AdrenoTools `.zip` packages for Android:

- **Default (`Turnip-A722-<version>.zip`):** `tu_autotune` defaults to `PREFER_SYSMEM`, with `num_ccu=2`, `tile_align_h=16`, `highest_bank_bit=15`, `cs_shared_mem_size=32 KiB`.
- **`-gmem` (`Turnip-A722-<version>-gmem.zip`):** enables `tu_autotune` GMEM/sysmem selection (`BANDWIDTH` default) with `num_ccu=2`, `tile_align_h=16`, `highest_bank_bit=15`, `cs_shared_mem_size=32 KiB`.

For native ARM64 (`aarch64`) Linux (`msm` KMD + Wayland/X11 WSI), pass `BUILD_TARGET=linux` on an `aarch64` Linux host to produce `Turnip-A722-<version>[suffix]-linux-aarch64.tar.zst`.

## Active Patch Stack

- `a722-device-info.py`: Dedicated `a722_raw_magic_regs` (`REG_A7XX_SP_HLSQ_DBG_ECO_CNTL = 0x00008000` preserved for `early_preamble` / `shps`), `[a7xx_base, a7xx_gen1]` (`enable_tp_ubwc_flag_hint=True`), and hardware geometry (`num_ccu=2`, `tile_align_h=16`, `highest_bank_bit=15`, `cs_shared_mem_size=32 KiB`).
- `android-ubwc-swapchain.py`: Request UBWC-compressed swapchain buffers (`0x10000000`) on Adreno.
- `gralloc-aimapper5.py`: Android 16 `IMapper5` stable-C SP-HAL gralloc backend.
- `ir3-no-alias-const.py`: Disallow `IR3_REG_CONST` sources in `alias.tex` (`has_valid_alias_flags`), fixing uniform-indexed descriptor array failures.
- `tu-a7xx-bin-preamble-br-only.py`: Emit `BIN_PREAMBLE` conditionally on BR thread only (skipping BV `BIN_PREAMBLE` and `CP_THREAD_CONTROL` transitions in `tu_init_hw` that corrupt GMEM tiles under preemption).
- `tu-autotune-prefer-sysmem.py`: Default `tu_autotune` to `PREFER_SYSMEM` (default variant only).
- `tu-autotune-tuning.py`: Tune `gmem_bandwidth` weighting and fix `TU_AUTOTUNE_ALGO=profiled` oscillation so passes converge and lock deterministically.
- `tu-fdm-store-bin-is-scaled.py`: Gate non-subsampled FDM fast store on `!bin_is_scaled` instead of `!bin_scale_en` for GPUs without hardware bin scaling.
- `tu-info-wsi-and-budget.py`: Guard WSI-only extensions on `TU_USE_WSI_PLATFORM` and track process-wide `tu_process_heap_used` for `VK_EXT_memory_budget`.
- `tu-mutable-ubwc-swapchain.py`: Protect `DRM_FORMAT_MOD_QCOM_COMPRESSED` swapchain images from `TILE6_LINEAR`.
- `tu-subpass-fence-cache-invalidate.py`: Unconditional `FD_CACHE_INVALIDATE` + `WFI` on subpass slice fence while preserving `FD_SUBPASS_FENCE`.
- `u_gralloc-ubwc-detection.patch`: Always use UBWC detection in `u_gralloc_fallback.c`.

All Python patches fail fast (exit non-zero) if upstream Mesa drifts and a required anchor no longer matches.

## Local Build & Patch Verification

```bash
# Check patches against stable & main (works on Linux and Apple Silicon macOS)
PATCH_ONLY=1 BUILD_VERSION=test MESA_REF=latest-release bash turnip_builder.sh
PATCH_ONLY=1 BUILD_VERSION=test MESA_REF=main bash turnip_builder.sh

# Build Android AdrenoTools driver zips
BUILD_VERSION=26.3.1 MESA_REF=latest-release bash turnip_builder.sh

# Build native ARM64 Linux (msm, Wayland + X11) driver tarball on an aarch64 Linux host
BUILD_VERSION=26.3.1 BUILD_TARGET=linux MESA_REF=latest-release bash turnip_builder.sh
```
