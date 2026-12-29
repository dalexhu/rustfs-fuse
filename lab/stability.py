"""Replay distinct native W17 runs. Never pool observations across cells."""
import argparse
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from statistics import median

from sparse_cost import ROUTES, fuse, line, p95, parse, report


def require(condition, message):
    if not condition:
        raise ValueError(message)


def replay(root, runs, commit):
    require(__debug__, "run with Python assertions enabled")
    require(len(runs) == len(set(runs)) == 3, "expected three distinct workflow runs")
    seen = set()
    digests = set()
    rows = []
    for run in runs:
        batches = [parse(s) for s in (root / f"{run}.jsonl").read_text().splitlines()]
        with redirect_stdout(StringIO()) as out:
            misses = report(batches, "dsync", run, commit)
        require(out.getvalue() == (root / f"{run}.md").read_text(), "native table mismatch")
        start = len(rows)
        for b in batches:
            require(b["attempt"] == "1" and b["run"] not in seen, "reused environment or attempt")
            seen.add(b["run"])
            digests.add(b["digest"])
            groups = fuse(b, dsync=True)
            times = {k:p95([r["ns"] for r in v]) for k,v in groups.items()}
            edits = [r["edit_ns"] + r["install_ns"] for r in groups["dsync"]]
            ranked = sorted(groups["dsync"], key=lambda r:r["ns"])[28]
            base, wave, new = (times[k] for k in ("put","wave","dsync"))
            rows.append((run,b["route"],b["round"],base,wave,new,p95(edits),
                         ranked["ns"]-ranked["sync_ns"],ranked["sync_ns"]))
        require(sum(10*r[5] > 11*r[3] for r in rows[start:]) == misses, "inconsistent gate")
    require(len(digests) == 1, "client binaries differ across runs")
    return rows


def summary(rows):
    print("# W17 · Independent runs / 独立复测\n")
    line("Run","Route","Round","PUT p95 ms","Wave p95 ms","Dsync p95 ms","vs PUT %",
         "vs wave %","Edit journal p95 ms","Write at rank 29 ms","Sync at rank 29 ms","Gate")
    line(*["---"]*12)
    for run,route,n,base,wave,new,edit,write,sync in rows:
        line(run,route,n,base/1e6,wave/1e6,new/1e6,100*(new/base-1),100*(new/wave-1),
             edit/1e6,write/1e6,sync/1e6,"PASS" if 10*new <= 11*base else "FAIL")
    print()
    line("Route","Cells","Wave misses","Dsync misses","Best vs PUT %","Median vs PUT %","Worst vs PUT %")
    line(*["---"]*7)
    for route in (*ROUTES,"All"):
        group = [r for r in rows if route in (r[1],"All")]
        changes = [100*(r[5]/r[3]-1) for r in group]
        counts = [sum(10*r[i] > 11*r[3] for r in group) for i in (4,5)]
        line(route,len(group),*counts,min(changes),median(changes),max(changes))
    return counts[1]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root",type=Path)
    parser.add_argument("--runs",nargs=3,required=True)
    parser.add_argument("--commit",required=True)
    parser.add_argument("--report-only",action="store_true")
    args = parser.parse_args()
    if summary(replay(args.root,args.runs,args.commit)) and not args.report_only:
        raise SystemExit(2)
