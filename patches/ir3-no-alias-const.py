#!/usr/bin/env python3
"""ir3: disallow IR3_REG_CONST sources in alias.tex safely.

On Adreno 722 (a7xx_gen1), alias.tex reading from constant registers (c...)
for texel-buffer / texture instructions (e.g. uniform-indexed descriptor arrays
sourced from push constants) produces corrupted reads. Excluding IR3_REG_CONST in
has_valid_alias_flags() keeps alias.tex active for GPR and immediate sources
while avoiding broken constant-register aliases.

Also guard the unexpanded fallback in alias_srcs() with src->wrmask <= 1 so
multi-component registers from rejected collects are never marked with
IR3_REG_FIRST_ALIAS (which assumes 1 scalar register per srcs[] entry), and mark
all bits of their wrmask as occupied in alloc_aliases().
"""
import pathlib
import sys

NAME = "ir3-no-alias-const.py"
SUMMARY = "ir3: disallow constant-register sources in alias.tex"
IR3_ALIAS = pathlib.Path("src/freedreno/ir3/ir3_alias.c")

REPLACEMENTS = [
    (
        "exclude IR3_REG_CONST in has_valid_alias_flags",
        "return !(src->flags & (IR3_REG_SHARED | IR3_REG_RELATIV | IR3_REG_ARRAY));",
        "return !(src->flags & (IR3_REG_SHARED | IR3_REG_RELATIV | IR3_REG_ARRAY | IR3_REG_CONST));",
    ),
    (
        "guard unexpanded alias_srcs fallback on scalar wrmask",
        "if (can_alias && num_aliases + 1 <= MAX_ALIASES) {",
        "if (can_alias && src->wrmask <= 1 && num_aliases + 1 <= MAX_ALIASES) {",
    ),
    (
        "mark full wrmask of non-aliased GPRs in alloc_aliases",
        """         reg_bitset *alloc_regs = (src->flags & IR3_REG_HALF)
                                     ? &state->half_alloc
                                     : &state->full_alloc;
         BITSET_SET(*alloc_regs, src->num);""",
        """         reg_bitset *alloc_regs = (src->flags & IR3_REG_HALF)
                                     ? &state->half_alloc
                                     : &state->full_alloc;
         unsigned ncomp = util_last_bit(src->wrmask);
         for (unsigned c = 0; c < ncomp; c++) {
            if (src->wrmask & (1u << c))
               BITSET_SET(*alloc_regs, src->num + c);
         }""",
    ),
]


def main():
    if not IR3_ALIAS.exists():
        print(f"{NAME}: ERROR {IR3_ALIAS} missing", file=sys.stderr)
        return 1

    s = IR3_ALIAS.read_text(encoding="utf-8")
    applied = 0
    for label, old, new in REPLACEMENTS:
        if new in s:
            continue
        if old not in s:
            print(f"{NAME}: ERROR anchor missing for '{label}' in {IR3_ALIAS}", file=sys.stderr)
            return 1
        s = s.replace(old, new, 1)
        applied += 1

    if applied == 0:
        print(f"{NAME}: already applied")
        return 0

    IR3_ALIAS.write_text(s, encoding="utf-8", newline="\n")
    print(f"{NAME}: applied ({applied} hunks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
