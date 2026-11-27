#!/usr/bin/env python3
"""Wrap BIN_PREAMBLE setup on BR thread only (skip BV BIN_PREAMBLE on A7XX).

Setting BIN_PREAMBLE_AMBLE_TYPE on BV (and triggering CP_THREAD_CONTROL
BV/BOTH transitions inside tu_init_hw) causes BV to execute bin_preamble_bv_entry
across GMEM skipsaverestore preemptions and thread syncs, corrupting active GMEM
tiles and geometry when preempted by Display/SurfaceFlinger compositing on Adreno 722.

Qualcomm's proprietary Vulkan driver wraps BIN_PREAMBLE in
CP_COND_REG_EXEC(THREAD_MODE=BR) and never emits BIN_PREAMBLE on BV.
"""
import sys

NAME = "tu-a7xx-bin-preamble-br-only.py"
CMD_BUF = "src/freedreno/vulkan/tu_cmd_buffer.cc"

OLD = """\
   tu_cs_emit_pkt7(cs, CP_SET_AMBLE, 3);
   tu_cs_emit_qw(cs, cmd->device->bin_preamble_entry.bo->iova +
                     cmd->device->bin_preamble_entry.offset);
   tu_cs_emit(cs, CP_SET_AMBLE_2_DWORDS(cmd->device->bin_preamble_entry.size /
                                        sizeof(uint32_t)) |
                  CP_SET_AMBLE_2_TYPE(BIN_PREAMBLE_AMBLE_TYPE));

   if (CHIP >= A7XX) {
      tu7_thread_control(cs, CP_SET_THREAD_BV);

      tu_cs_emit_pkt7(cs, CP_SET_AMBLE, 3);
      tu_cs_emit_qw(cs, cmd->device->bin_preamble_bv_entry.bo->iova +
                        cmd->device->bin_preamble_bv_entry.offset);
      tu_cs_emit(cs, CP_SET_AMBLE_2_DWORDS(cmd->device->bin_preamble_bv_entry.size /
                                           sizeof(uint32_t)) |
                     CP_SET_AMBLE_2_TYPE(BIN_PREAMBLE_AMBLE_TYPE));

      tu7_thread_control(cs, CP_SET_THREAD_BOTH);

      tu7_set_pred_mask(cs, (1u << TU_PREDICATE_VTX_STATS_RUNNING) |
                            (1u << TU_PREDICATE_VTX_STATS_NOT_RUNNING),
                            (1u << TU_PREDICATE_VTX_STATS_NOT_RUNNING));
   }"""

NEW = """\
   tu_cond_exec_start(cs, CP_COND_REG_EXEC_0_MODE(THREAD_MODE) | CP_COND_REG_EXEC_0_BR);
   tu_cs_emit_pkt7(cs, CP_SET_AMBLE, 3);
   tu_cs_emit_qw(cs, cmd->device->bin_preamble_entry.bo->iova +
                     cmd->device->bin_preamble_entry.offset);
   tu_cs_emit(cs, CP_SET_AMBLE_2_DWORDS(cmd->device->bin_preamble_entry.size /
                                        sizeof(uint32_t)) |
                  CP_SET_AMBLE_2_TYPE(BIN_PREAMBLE_AMBLE_TYPE));
   tu_cond_exec_end(cs);

   if (CHIP >= A7XX) {
      tu7_set_pred_mask(cs, (1u << TU_PREDICATE_VTX_STATS_RUNNING) |
                            (1u << TU_PREDICATE_VTX_STATS_NOT_RUNNING),
                            (1u << TU_PREDICATE_VTX_STATS_NOT_RUNNING));
   }"""


def main():
    try:
        s = open(CMD_BUF, encoding="utf-8").read()
    except OSError as e:
        print(f"{NAME}: ERROR cannot read {CMD_BUF}: {e}", file=sys.stderr)
        return 1

    if NEW in s:
        print(f"{NAME}: already applied")
        return 0

    if s.count(OLD) != 1:
        print(f"{NAME}: ERROR anchor matched {s.count(OLD)}x in {CMD_BUF}", file=sys.stderr)
        return 1

    s = s.replace(OLD, NEW, 1)
    with open(CMD_BUF, "w", encoding="utf-8", newline="\n") as f:
        f.write(s)

    print(f"{NAME}: applied (BR-only BIN_PREAMBLE in tu_init_hw)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
