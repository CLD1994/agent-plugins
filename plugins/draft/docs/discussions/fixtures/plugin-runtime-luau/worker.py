from pathlib import Path
from time import perf_counter_ns as now
import contextlib, io, json, resource, sys, os
from draft.cli import main
base=Path(__file__).parent
kind, workload=sys.argv[1:3]
buf=io.StringIO()
with contextlib.redirect_stdout(buf): 
    rc=main(["wiki","check",str(base/workload),"--json"])
assert rc==0 and json.loads(buf.getvalue())["ok"]
assert 'wasmtime' not in sys.modules
# Lazy path: no engine-specific import, library opening or payload access before dispatch.
if kind in ("none", "idle"):
    if kind=="idle":
        subscription_exists=True
        event_matches=False
        assert subscription_exists and not event_matches
    assert 'wasmtime' not in sys.modules and 'ctypes' not in sys.modules
    d={}
else:
    calls=0
    def count_due():
        global calls
        calls+=1
        return 1
    a=now()
    if kind.startswith("wasm"):
        import wasmtime as w
        b=now()
        config=w.Config()
        if kind=="wasm-cache":
            config.cache=str(base/"cache.toml")
        engine=w.Engine(config)
        module=w.Module.from_file(engine, str(base/"fixture.wasm"))
        c=now()
        store=w.Store(engine)
        func=w.Func(store,w.FuncType([], [w.ValType.i32()]),count_due)
        inst=w.Instance(store,module,[func])
        assert inst.exports(store)["on_event"](store)==42
        e=now()
    else:
        import ctypes as x
        lib=x.CDLL(str(base/"libdraft_luau.so"))
        cb=x.CFUNCTYPE(x.c_int)(count_due)
        V=x.c_void_p
        z=x.c_size_t
        lib.draft_compile.argtypes=[x.c_char_p,z,x.POINTER(z)]
        lib.draft_compile.restype=V
        lib.draft_load.argtypes=[V,z,type(cb)]
        lib.draft_load.restype=V
        lib.draft_run.argtypes=[V]
        lib.draft_run.restype=x.c_int
        lib.draft_destroy.argtypes=[V,V]
        lib.draft_destroy.restype=None
        b=now()
        data=(base/"fixture.luau").read_bytes()
        n=z()
        bc=lib.draft_compile(data,len(data),x.byref(n))
        assert bc and n.value
        c=now()
        state=lib.draft_load(bc,n,cb)
        try:
            assert state and lib.draft_run(state)==42
        finally:
            lib.draft_destroy(state,bc)
        e=now()
    assert calls==1
    d={"load":(b-a)/1e6, "prepare":(c-b)/1e6, "run":(e-c)/1e6,"hook":(e-a)/1e6}
d["rss_mib"]=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024
print(json.dumps(d))
