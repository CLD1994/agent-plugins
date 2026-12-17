from pathlib import Path
import wasmtime

base = Path(__file__).resolve().parent
tiny, bulk = base / "tiny", base / "bulk"
for path in (tiny, bulk):
    path.mkdir(exist_ok=True)
(tiny / "README.md").write_text("# Entry\n\n[One](one.md)\n")
(tiny / "one.md").write_text("# One\n")
(bulk / "README.md").write_text("# Index\n\n" + "".join(f"- [Page {i}](p{i}.md)\n" for i in range(119)))
for i in range(119):
    (bulk / f"p{i}.md").write_text(f"# Page {i}\n\n[Back](README.md)\n")
(base / "fixture.luau").write_text("return draft.count_due() + 41\n")
(base / "fixture.wasm").write_bytes(wasmtime.wat2wasm("""
(module (import "draft" "count_due" (func $due (result i32)))
(func (export "on_event") (result i32) call $due i32.const 41 i32.add))
"""))
(base / "cache.toml").write_text(f'[cache]\ndirectory = "{base / "compiled-cache"}"\n')
