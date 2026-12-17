import json, os, random, subprocess, sys, math
from time import perf_counter_ns
from statistics import median
kinds=["none","idle","luau","wasm","wasm-cache"]
workloads=[("tiny",60),("bulk",40)]
result={}
def one(k,w):
    t=perf_counter_ns()
    p=subprocess.run([sys.executable,"worker.py",k,w],capture_output=True,check=True,timeout=10)
    elapsed=(perf_counter_ns()-t)/1e6
    return dict(json.loads(p.stdout), total=elapsed)
for w,n in workloads:
    for _ in range(3):
        for k in kinds: one(k,w)
    order=kinds*n
    random.Random(9571+n).shuffle(order)
    rows={k:[] for k in kinds}
    for k in order: rows[k].append(one(k,w))
    result[w]=rows
    for k,r in rows.items():
        print(w,k,len(r),{key: tuple(round(f,2) for f in (median(x[key] for x in r), sorted(x[key] for x in r)[math.ceil(.95*len(r))-1])) for key in r[0]},flush=True)
with open("results.json","w") as f: json.dump(result,f,indent=2)
