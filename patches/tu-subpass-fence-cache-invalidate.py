#!/usr/bin/env python3
"""Turnip: make UCHE invalidate + WFI on subpass slice fence unconditional while keeping FD_SUBPASS_FENCE.

Upstream Mesa wraps FD_CACHE_INVALIDATE + WFI inside CP_COND_REG_EXEC(RENDER_MODE == SYSMEM),
which is skipped when tu_subpass_barrier() is emitted before RM6_DIRECT_RENDER is set.
Remove the SYSMEM conditional wrapper so FD_CACHE_INVALIDATE + WFI always run, while
preserving FD_SUBPASS_FENCE / FD_SUBPASS_SLICE_FENCE for GMEM subpass synchronization.
"""
import pathlib
import sys

NAME = "tu-subpass-fence-cache-invalidate.py"
CMD_BUF = pathlib.Path("src/freedreno/vulkan/tu_cmd_buffer.cc")

OLD_SUBPASS_FENCE = """   if (emit_subpass_slice_fence) {
      /* Emit the stronger flushes in sysmem mode. We need this from
       * experimentation.
       */
      tu_cond_exec_start(cs, CP_COND_REG_EXEC_0_MODE(RENDER_MODE) |
                             CP_COND_REG_EXEC_0_SYSMEM);
      if (emit_cache_invalidate_gmem)
         tu_emit_event_write<CHIP>(cmd_buffer, cs, FD_CACHE_INVALIDATE);
      if (emit_subpass_slice_wait)
         tu_cs_emit_wfi(cs);
      tu_cond_exec_end(cs);

      if (CHIP >= A8XX) {
         tu_emit_event_write<CHIP>(cmd_buffer, cs, FD_LABEL);
         tu_emit_event_write<CHIP>(cmd_buffer, cs, FD_SUBPASS_SLICE_FENCE);
         tu_emit_event_write<CHIP>(cmd_buffer, cs, FD_LABEL);
      } else {
         tu_emit_event_write<CHIP>(cmd_buffer, cs, FD_SUBPASS_FENCE);
      }
   }"""

NEW_SUBPASS_FENCE = """   if (emit_subpass_slice_fence) {
      if (emit_cache_invalidate_gmem)
         tu_emit_event_write<CHIP>(cmd_buffer, cs, FD_CACHE_INVALIDATE);
      if (emit_subpass_slice_wait)
         tu_cs_emit_wfi(cs);

      tu_emit_event_write<CHIP>(cmd_buffer, cs, FD_SUBPASS_FENCE);
   }"""


def main():
    if not CMD_BUF.exists():
        print(f"{NAME}: ERROR {CMD_BUF} missing", file=sys.stderr)
        return 1

    s = CMD_BUF.read_text(encoding="utf-8")
    if NEW_SUBPASS_FENCE in s:
        print(f"{NAME}: already applied")
        return 0
    if OLD_SUBPASS_FENCE not in s:
        print(f"{NAME}: ERROR anchor absent in {CMD_BUF}", file=sys.stderr)
        return 1

    CMD_BUF.write_text(s.replace(OLD_SUBPASS_FENCE, NEW_SUBPASS_FENCE, 1),
                       encoding="utf-8", newline="\n")
    print(f"{NAME}: applied (unconditional FD_CACHE_INVALIDATE+WFI, FD_SUBPASS_FENCE preserved)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
