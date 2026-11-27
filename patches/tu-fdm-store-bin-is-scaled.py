#!/usr/bin/env python3
"""Turnip: use bin_is_scaled instead of bin_scale_en for FDM fast-store check.

On GPUs without hardware bin scaling (has_hw_bin_scaling == false, such as A722),
bin_scale_en remains false even when software viewport FDM scaling is active
(bin_is_scaled == true). Checking !bin_scale_en wrongly selects the unscaled
tu_emit_blit fast-store path instead of store_cp_blit (fdm_apply_store_coords),
leaving the uninitialized portion of GMEM tiles unscaled/corrupted.
"""
import pathlib
import sys

NAME = "tu-fdm-store-bin-is-scaled.py"
SUMMARY = "Turnip FDM: gate non-subsampled fast store on !bin_is_scaled instead of !bin_scale_en"
CMD_BUF = pathlib.Path("src/freedreno/vulkan/tu_cmd_buffer.cc")

OLD = "bool non_subsampled_use_fast_store = !fdm_offsets && !bin_scale_en;"
NEW = "bool non_subsampled_use_fast_store = !fdm_offsets && !bin_is_scaled;"


def main():
    if not CMD_BUF.exists():
        print(f"{NAME}: ERROR {CMD_BUF} missing", file=sys.stderr)
        return 1

    s = CMD_BUF.read_text(encoding="utf-8")
    if NEW in s:
        print(f"{NAME}: already applied")
        return 0
    if OLD not in s:
        print(f"{NAME}: ERROR anchor absent in {CMD_BUF}", file=sys.stderr)
        return 1

    CMD_BUF.write_text(s.replace(OLD, NEW, 1), encoding="utf-8", newline="\n")
    print(f"{NAME}: applied (!bin_is_scaled)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
