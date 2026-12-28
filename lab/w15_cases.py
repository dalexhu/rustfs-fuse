"""W15 baseline matrix. All offsets and payloads are deterministic."""
MIB = 1 << 20
LIMIT = 64 * MIB
PART = 8 * MIB
DIGEST = "40553eee5ee6553790188f636d6a855a06344048f177201b2652e9527615f8e0"
GROUPS = {
    "random": ("byte", "block", "twosync"),
    "replace": ("empty", "short", "rewrite"),
    "spread": ("scatter", "boundary", "shrink"),
    "other": ("noop", "create", "append", "grow", "vim", "sed"),
}


def cases(group):
    for op in GROUPS[group]:
        for size in (4096, MIB, LIMIT):
            if op in ("append", "grow") and size == LIMIT:
                continue
            if op == "boundary" and size <= PART:
                continue
            if op in ("sed", "vim") and size != 4096:
                continue
            yield op, size


def edits(op, size, rep):
    pos = (42 + rep * 7919) % size
    if op in ("byte", "twosync"):
        return [(pos, 1)]
    if op == "block":
        return [(pos % (size - 4095), 4096)]
    if op == "scatter":
        return [(i * size // 4 + pos % (size // 4), 1) for i in range(4)]
    if op == "boundary":
        return [(PART - 2048, 4096)]
    if op in ("create", "rewrite"):
        return [(0, size)]
    if op == "short":
        return [(0, 4096)]
    if op == "append":
        return [(size, 1)]
    return []
