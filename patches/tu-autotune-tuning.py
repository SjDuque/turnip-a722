#!/usr/bin/env python3
"""Tune tu_autotune bandwidth physics and fix profiled mode oscillation.

1. Refine the static BANDWIDTH cost model in bandwidth_algo::get_optimal_mode:
   - Model CCU/UCHE/UBWC cache absorption on SYSMEM draw-call bandwidth (60%
     external DRAM traffic instead of 100% uncached assumption).
   - Model GMEM binning-pass (BV) + multi-tile replay and per-tile setup
     overhead when tile_count > 1 (32 KiB per tile + 4 KiB per tile-draw),
     so heavy-draw-count / moderate-overdraw or LOADOP_LOAD / low-overdraw
     passes bypass 13-32-bin tiling while high-overdraw passes stay in GMEM.
2. Fix TU_AUTOTUNE_ALGO=profiled permanent GMEM<->SYSMEM oscillation:
   - Compute BV/BR interval union on concurrent binning instead of double-counting.
   - Make `locked` atomic so converged state can be queried safely without
     holding update locks.
   - Remove the 1 ms duration / 30% diff / 30s lock barriers that kept fast
     and moderate render passes oscillating indefinitely at 1%/99% probability.
   - Once converged (SLOW_MIN_PROBABILITY or SLOW_MAX_PROBABILITY for 2s over
     >= 10 samples), lock deterministically to 0% or 100% SYSMEM and skip
     further autotune timestamp queries for converged passes.
"""
import pathlib
import sys

NAME = "tu-autotune-tuning.py"
AUTOTUNE_FILE = pathlib.Path("src/freedreno/vulkan/tu_autotune.cc")

OLD_BW = """         /* Drawcalls access the memory in SYSMEM rendering (ignoring CCU). */
         sysmem_bandwidth += total_draw_call_bandwidth;

         /* Drawcalls access GMEM in GMEM rendering, but we do not want to ignore them completely.  The state changes
          * between tiles also have an overhead.  The magic numbers of 11 and 10 are randomly chosen.
          */
         gmem_bandwidth = (gmem_bandwidth * 11 + total_draw_call_bandwidth) / 10;"""

NEW_BW = """         /* Account for CCU/UCHE caching and UBWC compression reducing external DRAM draw traffic in SYSMEM. */
         constexpr uint64_t SYSMEM_DRAW_CACHE_PCT = 60;
         sysmem_bandwidth += (total_draw_call_bandwidth * SYSMEM_DRAW_CACHE_PCT) / 100;

         /* In GMEM rendering, draw calls hit on-chip SRAM, but multi-tile binning (BV vertex/VSC pass + BR
          * per-tile draw replay + per-tile GMEM setup/load/store) incurs real bandwidth/latency overhead
          * proportional to tile_count * drawcall_count.
          */
         constexpr uint64_t GMEM_DRAW_INTERNAL_DIV = 10;
         constexpr uint64_t PER_TILE_SETUP_BYTES = 32 * 1024;
         constexpr uint64_t PER_TILE_DRAW_BYTES = 4096;
         const uint32_t tile_count =
            cmd_state->tiling ? (cmd_state->tiling->vsc.tile_count.width * cmd_state->tiling->vsc.tile_count.height)
                              : 1U;
         gmem_bandwidth += total_draw_call_bandwidth / GMEM_DRAW_INTERNAL_DIV;
         if (tile_count > 1U) {
            gmem_bandwidth += static_cast<uint64_t>(tile_count) * PER_TILE_SETUP_BYTES +
                              static_cast<uint64_t>(tile_count) * rp_state->drawcall_count * PER_TILE_DRAW_BYTES;
         }"""

OLD_RP_DUR = """   uint64_t get_rp_duration()
   {
      assert(config.test(metric_flag::TS));
      rp_gpu_data &gpu = get_gpu_data();
      return (gpu.ts_end - gpu.ts_start) + (gpu.ts_binning_end - gpu.ts_binning_start);
   }"""

NEW_RP_DUR = """   uint64_t get_rp_duration()
   {
      assert(config.test(metric_flag::TS));
      rp_gpu_data &gpu = get_gpu_data();
      const uint64_t render_dur = gpu.ts_end - gpu.ts_start;
      const uint64_t bin_dur = gpu.ts_binning_end - gpu.ts_binning_start;
      if (bin_dur == 0)
         return render_dur;
      /* On A7xx concurrent binning, BV and BR overlap in time; compute the interval
       * union instead of double-counting overlapped ticks against SYSMEM.
       */
      if (gpu.ts_binning_start < gpu.ts_end && gpu.ts_start < gpu.ts_binning_end) {
         const uint64_t overlap_start = MAX2(gpu.ts_start, gpu.ts_binning_start);
         const uint64_t overlap_end = MIN2(gpu.ts_end, gpu.ts_binning_end);
         const uint64_t overlap = (overlap_end > overlap_start) ? (overlap_end - overlap_start) : 0;
         return render_dur + bin_dur - overlap;
      }
      return render_dur + bin_dur;
   }"""

OLD_LOCK_DECL = """      std::atomic<uint32_t> sysmem_probability = PROBABILITY_MID;
      bool should_reset = false; /* If true, will reset sysmem_probability before next update. */
      bool locked = false;       /* If true, the probability will no longer be updated. */"""

NEW_LOCK_DECL = """      std::atomic<uint32_t> sysmem_probability = PROBABILITY_MID;
      bool should_reset = false; /* If true, will reset sysmem_probability before next update. */
      std::atomic<bool> locked = false; /* If true, the probability will no longer be updated. */"""

OLD_LOCK_CHECK = """      void update(rp_history &history, bool immediate)
      {
         if (locked)
            return;"""

NEW_LOCK_CHECK = """      void update(rp_history &history, bool immediate)
      {
         if (locked.load(std::memory_order_relaxed))
            return;"""

OLD_IMM_LOCK = """            } else {
               sysmem_prob = gmem_ema.get() < sysmem_ema.get() ? 0 : PROBABILITY_MAX;
               locked = true;
            }"""

NEW_IMM_LOCK = """            } else {
               sysmem_prob = gmem_ema.get() < sysmem_ema.get() ? 0 : PROBABILITY_MAX;
               locked.store(true, std::memory_order_relaxed);
            }"""

OLD_CONVERGE = """               constexpr uint32_t MIN_LOCK_DURATION_COUNT = 15;
               constexpr uint64_t MIN_LOCK_THRESHOLD = GPU_TICKS_PER_US * 1'000; /* 1ms */
               constexpr uint32_t LOCK_PERCENT_DIFF = 30;
               constexpr uint64_t LOCK_TIME_WINDOW_NS = 30'000'000'000; /* 30s */

               uint64_t now = os_time_get_nano();
               bool current_sysmem_winning = avg_sysmem < avg_gmem;

               if (winning_since_ts == 0 || current_sysmem_winning != is_sysmem_winning) {
                  winning_since_ts = now;
                  is_sysmem_winning = current_sysmem_winning;
               }

               bool has_resolved = sysmem_prob == SLOW_MAX_PROBABILITY || sysmem_prob == SLOW_MIN_PROBABILITY;
               bool enough_samples =
                  sysmem_ema.count >= MIN_LOCK_DURATION_COUNT && gmem_ema.count >= MIN_LOCK_DURATION_COUNT;
               uint64_t min_avg = MIN2(avg_sysmem, avg_gmem);
               uint64_t max_avg = MAX2(avg_sysmem, avg_gmem);
               uint64_t percent_diff = (100 * (max_avg - min_avg)) / min_avg;

               if (has_resolved && enough_samples && max_avg >= MIN_LOCK_THRESHOLD &&
                   percent_diff >= LOCK_PERCENT_DIFF && (now - winning_since_ts) >= LOCK_TIME_WINDOW_NS) {
                  if (avg_gmem < avg_sysmem)
                     sysmem_prob = 0;
                  else
                     sysmem_prob = 100;
                  locked = true;
               }"""

NEW_CONVERGE = """               constexpr uint32_t MIN_LOCK_DURATION_COUNT = 10;
               constexpr uint64_t LOCK_TIME_WINDOW_NS = 2'000'000'000; /* 2s */

               uint64_t now = os_time_get_nano();
               bool current_sysmem_winning = avg_sysmem <= avg_gmem;

               if (winning_since_ts == 0 || current_sysmem_winning != is_sysmem_winning) {
                  winning_since_ts = now;
                  is_sysmem_winning = current_sysmem_winning;
               }

               bool has_resolved = sysmem_prob == SLOW_MAX_PROBABILITY || sysmem_prob == SLOW_MIN_PROBABILITY;
               bool enough_samples =
                  sysmem_ema.count >= MIN_LOCK_DURATION_COUNT && gmem_ema.count >= MIN_LOCK_DURATION_COUNT;

               if (has_resolved && enough_samples && (now - winning_since_ts) >= LOCK_TIME_WINDOW_NS) {
                  if (avg_gmem < avg_sysmem)
                     sysmem_prob = 0;
                  else
                     sysmem_prob = PROBABILITY_MAX;
                  locked.store(true, std::memory_order_relaxed);
               }"""

OLD_LOG = """                           ticks_to_us(sysmem_ema.get()), sysmem_ema.count, sysmem_prob, locked);
      }

    public:
      render_mode get_optimal_mode(rp_history &history)
      {
         uint32_t l_sysmem_probability = sysmem_probability.load(std::memory_order_relaxed);"""

NEW_LOG = """                           ticks_to_us(sysmem_ema.get()), sysmem_ema.count, sysmem_prob,
                           locked.load(std::memory_order_relaxed));
      }

    public:
      bool is_locked() const
      {
         return locked.load(std::memory_order_relaxed);
      }

      render_mode get_optimal_mode(rp_history &history)
      {
         uint32_t l_sysmem_probability = sysmem_probability.load(std::memory_order_relaxed);
         if (locked.load(std::memory_order_relaxed)) {
            return (l_sysmem_probability >= PROBABILITY_MID) ? render_mode::SYSMEM : render_mode::GMEM;
         }"""

OLD_EARLY_OPT = """   rp_history_handle history_handle = find_or_create_rp_history(key);
   rp_history &history = *history_handle;
   if (config.test(mod_flag::PREEMPT_OPTIMIZE)) {"""

NEW_EARLY_OPT = """   rp_history_handle history_handle = find_or_create_rp_history(key);
   rp_history &history = *history_handle;
   if (can_early_return &&
       (config.is_enabled(algorithm::PROFILED) || config.is_enabled(algorithm::PROFILED_IMM)) &&
       history.profiled.is_locked()) {
      return forced("Locked profiled decision", history.profiled.get_optimal_mode(history));
   }
   if (config.test(mod_flag::PREEMPT_OPTIMIZE)) {"""


def main() -> int:
    if not AUTOTUNE_FILE.exists():
        print(f"{NAME}: ERROR {AUTOTUNE_FILE} missing", file=sys.stderr)
        return 1

    s = AUTOTUNE_FILE.read_text(encoding="utf-8")
    edits = [
        ("bandwidth multiplier", OLD_BW, NEW_BW),
        ("concurrent binning duration union", OLD_RP_DUR, NEW_RP_DUR),
        ("atomic locked field", OLD_LOCK_DECL, NEW_LOCK_DECL),
        ("atomic locked check", OLD_LOCK_CHECK, NEW_LOCK_CHECK),
        ("immediate lock store", OLD_IMM_LOCK, NEW_IMM_LOCK),
        ("fast convergence lock", OLD_CONVERGE, NEW_CONVERGE),
        ("deterministic locked mode", OLD_LOG, NEW_LOG),
        ("skip TS queries when locked", OLD_EARLY_OPT, NEW_EARLY_OPT),
    ]

    applied = 0
    for label, old, new in edits:
        if new in s:
            continue
        if old not in s:
            print(f"{NAME}: ERROR anchor missing for '{label}' in {AUTOTUNE_FILE}", file=sys.stderr)
            return 1
        s = s.replace(old, new, 1)
        applied += 1

    if applied == 0:
        print(f"{NAME}: already applied")
        return 0

    AUTOTUNE_FILE.write_text(s, encoding="utf-8", newline="\n")
    print(f"{NAME}: applied ({applied} hunks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
