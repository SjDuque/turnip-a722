#!/usr/bin/env python3
"""Turnip: guard WSI-only extensions on TU_USE_WSI_PLATFORM and track process-wide memory budget.

1. Guard VK_EXT_headless_surface and VK_EXT_hdr_metadata under #ifdef TU_USE_WSI_PLATFORM
   so non-WSI / Android-stub builds do not advertise unsupported WSI extensions.
2. On Mesa 26.3.x (before upstream vk_memory_budget adoption), track process-wide
   tu_process_heap_used across tu_device allocations/frees for VK_EXT_memory_budget
   (heapUsage[0]), fixing multi-instance memory budget CTS checks.
"""
import pathlib
import sys

NAME = "tu-info-wsi-and-budget.py"
SUMMARY = "Turnip: guard WSI-only extensions on TU_USE_WSI_PLATFORM and track process-wide heapUsage"
TU_DEVICE = pathlib.Path("src/freedreno/vulkan/tu_device.cc")

WSI_REPLACEMENTS = [
    (
        "guard EXT_headless_surface",
        """#ifndef VK_USE_PLATFORM_WIN32_KHR
   .EXT_headless_surface                = true,
#endif""",
        """#ifdef TU_USE_WSI_PLATFORM
   .EXT_headless_surface                = true,
#endif""",
    ),
    (
        "guard EXT_hdr_metadata",
        """      .EXT_graphics_pipeline_library = true,
      .EXT_hdr_metadata = true,
      .EXT_host_image_copy = true,""",
        """      .EXT_graphics_pipeline_library = true,
#ifdef TU_USE_WSI_PLATFORM
      .EXT_hdr_metadata = true,
#endif
      .EXT_host_image_copy = true,""",
    ),
]

BUDGET_REPLACEMENTS = [
    (
        "declare tu_process_heap_used",
        """static inline VkDeviceSize
tu_get_budget_memory(struct tu_physical_device *physical_device, uint64_t heap_used)""",
        """static uint64_t tu_process_heap_used = 0;

static inline VkDeviceSize
tu_get_budget_memory(struct tu_physical_device *physical_device, uint64_t heap_used)""",
    ),
    (
        "read tu_process_heap_used in GetPhysicalDeviceMemoryProperties2",
        "memory_budget_props->heapUsage[0] = p_atomic_read(&physical_device->heap.used);",
        "memory_budget_props->heapUsage[0] = p_atomic_read(&tu_process_heap_used);",
    ),
    (
        "increment tu_process_heap_used in tu_add_to_heap",
        """   return VK_SUCCESS;
}

static VkResult
_tu_init_memory""",
        """   p_atomic_add(&tu_process_heap_used, bo->size);
   return VK_SUCCESS;
}

static VkResult
_tu_init_memory""",
    ),
    (
        "decrement tu_process_heap_used in _tu_destroy_memory",
        """   if (mem->bo) {
      p_atomic_add(&device->physical_device->heap.used, -mem->bo->size);
      tu_bo_finish(device, mem->bo);
   }""",
        """   if (mem->bo) {
      p_atomic_add(&device->physical_device->heap.used, -mem->bo->size);
      p_atomic_add(&tu_process_heap_used, -mem->bo->size);
      tu_bo_finish(device, mem->bo);
   }""",
    ),
]


def main():
    if not TU_DEVICE.exists():
        print(f"{NAME}: ERROR {TU_DEVICE} missing", file=sys.stderr)
        return 1

    s = TU_DEVICE.read_text(encoding="utf-8")
    applied = 0
    for label, old, new in WSI_REPLACEMENTS:
        if new in s:
            continue
        if old not in s:
            print(f"{NAME}: ERROR anchor missing for '{label}' in {TU_DEVICE}", file=sys.stderr)
            return 1
        s = s.replace(old, new, 1)
        applied += 1

    if "vk_memory_budget_used(" not in s:
        for label, old, new in BUDGET_REPLACEMENTS:
            if new in s:
                continue
            if old not in s:
                print(f"{NAME}: ERROR anchor missing for '{label}' in {TU_DEVICE}", file=sys.stderr)
                return 1
            s = s.replace(old, new, 1)
            applied += 1

    if applied == 0:
        print(f"{NAME}: already applied")
        return 0

    TU_DEVICE.write_text(s, encoding="utf-8", newline="\n")
    print(f"{NAME}: applied ({applied} hunks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
