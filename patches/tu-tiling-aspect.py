#!/usr/bin/env python3
"""Penalize avoidable extreme tile aspect ratios (> 2:1) in tu_tiling_config_update_tile_layout.

Pure bin-count minimization can select skinny strip tilings (such as 13x1
128x912 7.1:1 on 1600x900@8Bpp or 2x17 960x64 15:1 on 1920x1080@16Bpp) when
saving 1-2 tiles. Extreme aspect strips amplify triangle-tile perimeter
intersections during binning/replay and thrash 2D UCHE/TPL1 cache locality.

Penalize post-drop tile shapes exceeding 2:1 whenever a squarer split is
geometrically possible (tile_count > 1 along the narrower axis), while leaving
unavoidable 1-row/1-column framebuffer shapes unpenalized (except FDM, which
still requires <= 2:1 regardless).
"""
import pathlib
import sys

NAME = "tu-tiling-aspect.py"
UTIL_FILE = pathlib.Path("src/freedreno/vulkan/tu_util.cc")

OLD = """      /* When using FDM, we need approximately square tiles to maintain
       * proper density distribution across the framebuffer.
       * Way to wide or tall tiles would distort the density mapping, causing
       * areas intended for low density to receive higher density and vice
       * versa.
       */
      uint32_t fdm_penalty = 0;
      if (pass->has_fdm &&
          (tile_size.width > tile_size.height * 2 ||
           tile_size.height > tile_size.width * 2)) {
         fdm_penalty = 1000;
      }

      tile_count.width = DIV_ROUND_UP(fb->width, tile_size.width);
      tile_count.height = DIV_ROUND_UP(fb->height, tile_size.height);

      /* Drop the height of the tile down to split tiles more evenly across the
       * screen for a given tile count.
       */
      tile_size.height =
         align(DIV_ROUND_UP(fb->height, tile_count.height), tile_align_h);

      /* Pick the layout with the minimum number of bins (lowest CP overhead
       * and amount of cache flushing), but the most square tiles in the case
       * of a tie (likely highest cache locality).
       */
      uint32_t total_tiles = tile_count.width * tile_count.height + fdm_penalty;"""

NEW = """      tile_count.width = DIV_ROUND_UP(fb->width, tile_size.width);
      tile_count.height = DIV_ROUND_UP(fb->height, tile_size.height);

      /* Drop the height of the tile down to split tiles more evenly across the
       * screen for a given tile count.
       */
      tile_size.height =
         align(DIV_ROUND_UP(fb->height, tile_count.height), tile_align_h);

      /* Penalize avoidable extreme strip tilings (> 2:1) when multiple tiles
       * exist along the narrower dimension, and preserve the <= 2:1 FDM rule.
       */
      uint32_t aspect_penalty = 0;
      const bool too_wide = tile_size.width > tile_size.height * 2;
      const bool too_tall = tile_size.height > tile_size.width * 2;
      if ((pass->has_fdm && (too_wide || too_tall)) ||
          (too_wide && tile_count.height > 1) ||
          (too_tall && tile_count.width > 1)) {
         aspect_penalty = 1000;
      }

      /* Pick the layout with the minimum number of bins (lowest CP overhead
       * and amount of cache flushing), but the most square tiles in the case
       * of a tie (likely highest cache locality).
       */
      uint32_t total_tiles = tile_count.width * tile_count.height + aspect_penalty;"""


def main() -> int:
    if not UTIL_FILE.exists():
        print(f"{NAME}: ERROR {UTIL_FILE} missing", file=sys.stderr)
        return 1

    s = UTIL_FILE.read_text(encoding="utf-8")
    if NEW in s:
        print(f"{NAME}: already applied")
        return 0
    if OLD not in s:
        print(f"{NAME}: ERROR anchor missing in {UTIL_FILE}", file=sys.stderr)
        return 1

    UTIL_FILE.write_text(s.replace(OLD, NEW, 1), encoding="utf-8", newline="\n")
    print(f"{NAME}: applied")
    return 0


if __name__ == "__main__":
    sys.exit(main())
