# patches

Patches applied on top of upstream Mesa by `turnip_builder.sh` for Qualcomm Adreno 722 (`chip_id 0x43020100`).

## Application Order

Files directly in `patches/` are applied in lexicographical order to every build:

| Extension | Application Mechanism |
|---|---|
| `.patch`, `.diff` | `git apply`, falling back to `patch -p1` with fuzz |
| `.py` | `python3 <file>`, run from the Mesa source root |
| `.sh` | `bash <file>`, run from the Mesa source root |

Subfolders other than `variants/` and `linux/`, non-patch documentation files (`README.md`), and disabled files (`*.off`) are ignored.

- **Variant builds (`BUILD_VARIANTS`):** Built-in `base` (default sysmem autotune via `tu-autotune-prefer-sysmem.py`) and `gmem` (skips `tu-autotune-prefer-sysmem.py` so `BANDWIDTH` autotune applies). Additional variants can be placed under `patches/variants/<name>/`.
- **Linux-only patches (`patches/linux/`):** Applied only when `BUILD_TARGET=linux` (native `aarch64` `msm` Wayland/X11 builds).

All Python patch scripts are idempotent and exit non-zero if an upstream Mesa anchor changes.

## Checking Patches Without Compiling

```bash
PATCH_ONLY=1 BUILD_VERSION=test MESA_REF=latest-release bash turnip_builder.sh
PATCH_ONLY=1 BUILD_VERSION=test MESA_REF=main bash turnip_builder.sh
```
