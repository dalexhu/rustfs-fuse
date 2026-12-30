"""Read back the pinned ARM64 rebuild without replacing the original experiment."""
import argparse
from pathlib import Path
from statistics import median

from arm_replay import CASES, header, line, p95, replay

ROOT = Path("docs/arm-confirm")
MODES = ("w16", "volume", "extended", "w17", "cross")


def confirm(mode, pack=False):
    client = "w17" if mode in ("w17","cross") else "w16"
    pins = {}
    manifest = "CROSS.sha256" if mode=="cross" else "SHA256SUMS"
    for entry in (ROOT / manifest).read_text().splitlines():
        sha, name = entry.split()
        assert name not in pins
        pins[name] = sha
    assert set(pins) == ({"base","w17"} if mode=="cross" else {"base","w16","w17"})
    return replay(mode, pack, archive=ROOT / f"{mode}.jsonl.gz",
                  expected=(pins["base"], pins[client]))


def paired_cost(batches, cross=False):
    """Compare like offsets within a round. Keep tails separate from pair medians."""
    print("### Paired edits / 同偏移配对编辑\n")
    header("Round", "Mode vs bulk", "Fsync wins /30", "Fsync Δ ms",
           "Total wins /30", "Total Δ ms", "CPU Δ %", "RX+TX Δ %")
    for batch in batches:
        rows = {(r["variant"],r["rep"]): r for r in batch["samples"] if r["rep"]>=3}
        for method in (("parallel","read16","wide") if cross else ("wide","whole")):
            pairs = [(rows["bulk",i],rows[method,i]) for i in range(3,33)]
            def delta(k):
                diffs = [trial[k]-base[k] for base,trial in pairs]
                return sum(x<0 for x in diffs),median(diffs)/1e6
            def cost(*keys):
                def metric(row):
                    return sum(n[k] for n in row["nodes"] for k in keys)
                return 100*(median(metric(t) for _,t in pairs)/median(metric(b) for b,_ in pairs)-1)
            line(batch["kind"],method,*delta("sync_ns"),*delta("ns"),cost("cpu_us"),cost("rx","tx"))


def contrasts(batches):
    """Hold one factor fixed, matching both the offset and the round."""
    print("### Single-factor contrasts / 单变量对照\n")
    header("Round", "From", "To", "Open p95 Δ %", "Sync p95 Δ %",
           "Total p95 Δ %", "CPU Δ %", "RX+TX Δ %")
    for batch in batches:
        groups = {}
        for row in batch["samples"]:
            if row["rep"] >= 3:
                groups.setdefault(row["variant"], []).append(row)
        for old, new in (("bulk","parallel"), ("read16","wide"),
                         ("bulk","read16"), ("parallel","wide")):
            def change(metric):
                return 100*(metric(groups[new])/metric(groups[old])-1)

            def tail(key):
                return change(lambda rows: p95([r[key] for r in rows]))

            def cost(*keys):
                return change(lambda rows: median(
                    sum(n[k] for n in row["nodes"] for k in keys) for row in rows))

            line(batch["kind"], old, new, tail("open_ns"), tail("sync_ns"),
                 tail("ns"), cost("cpu_us"), cost("rx","tx"))


def journal_cost(batches):
    print("### Linked vs buffered / 日志与目录同步对照\n")
    header("Route","Op","Size","First p95 Δ %","Directory p95 Δ %","Total wins /30")
    for batch in batches:
        if batch["kind"]=="safety":
            continue
        for op,size,_ in CASES[batch["route"]]:
            rows = {(r["variant"],r["rep"]):r for r in batch["samples"]
                    if r["rep"]>=3 and (r["op"],r["size"])==(op,size)}
            def change(fn):
                def tail(mode):
                    return p95([fn(rows[mode,i]) for i in range(3,33)])
                return 100*(tail("w16")/tail("buffered")-1)
            wins = sum(rows["w16",i]["ns"]["total"]<rows["buffered",i]["ns"]["total"]
                       for i in range(3,33))
            line(batch["route"],op,size,
                 change(lambda r:r["first"][0] if op=="byte" else r["opening"]["temp"]),
                 change(lambda r:r["dirs"][0]),wins)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--pack", choices=MODES)
    args = parser.parse_args()
    if args.pack:
        confirm(args.pack, True)
    else:
        runs = set()
        for mode in MODES:
            if runs:
                print()
            print(f"## {mode}\n")
            batches = confirm(mode)
            print()
            if mode in ("w17","cross"):
                paired_cost(batches,mode=="cross")
            elif mode!="extended":
                journal_cost(batches)
            for batch in batches:
                assert batch["run"] not in runs, "lab reused across trials"
                runs.add(batch["run"])
            if mode=="cross":
                print()
                contrasts(batches)
