"""仅在授权调度后导入 Wasmtime；只链接明确声明的宿主函数。"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict
from pathlib import Path

import wasmtime

from draft.errors import DraftError
from draft.plugin_host.compile_cache import compilation_config
from draft.plugin_host.contracts import FUEL, MAX_BYTES, MEMORY_BYTES, Capability
from draft.plugin_host.host import HostSession
from draft.plugin_host.paths import permits_read


def run_module(host: HostSession) -> None:
    try:
        with compilation_config(host) as cache:
            _run_module(host, cache)
    except wasmtime.WasmtimeError as error:
        raise DraftError("plugin.abi_invalid") from error


def _run_module(host: HostSession, cache: Path | None = None) -> None:
    config = wasmtime.Config()
    if cache is not None:
        with suppress(wasmtime.WasmtimeError):
            config.cache = str(cache)
    config.consume_fuel = True
    config.epoch_interruption = True
    config.wasm_threads = False
    config.wasm_multi_memory = False
    failure: DraftError | None = None
    entry_active = False
    with wasmtime.Engine(config) as engine, wasmtime.Store(engine) as store:
        store.set_fuel(FUEL)
        store.set_limits(
            memory_size=MEMORY_BYTES, table_elements=10000, instances=1, tables=1, memories=1
        )
        store.set_epoch_deadline(1)
        with (
            wasmtime.Module(engine, host.plugin.module) as module,
            wasmtime.Linker(engine) as linker,
        ):
            entry_type = next(
                (export.type for export in module.exports if export.name == "run"), None
            )
            if (
                not isinstance(entry_type, wasmtime.FuncType)
                or entry_type.params
                or [str(item) for item in entry_type.results] != ["i32"]
            ):
                raise DraftError("plugin.abi_invalid")

            def memory(caller: wasmtime.Caller) -> wasmtime.Memory:
                value = caller.get("memory")
                if not isinstance(value, wasmtime.Memory):
                    raise DraftError("plugin.abi_invalid")
                return value

            def bounds(caller: wasmtime.Caller, ptr: int, size: int) -> wasmtime.Memory:
                mem = memory(caller)
                if ptr < 0 or size < 0 or size > MAX_BYTES or ptr + size > mem.data_len(caller):
                    raise DraftError("plugin.memory_invalid")
                return mem

            def read(caller: wasmtime.Caller, ptr: int, size: int) -> bytes:
                return bytes(bounds(caller, ptr, size).read(caller, ptr, ptr + size))

            def text(caller: wasmtime.Caller, ptr: int, size: int) -> str:
                try:
                    return read(caller, ptr, size).decode("utf-8")
                except UnicodeDecodeError as error:
                    raise DraftError("plugin.abi_invalid") from error

            def write(caller: wasmtime.Caller, ptr: int, capacity: int, body: bytes) -> int:
                mem = bounds(caller, ptr, capacity)
                if len(body) > capacity:
                    raise DraftError("plugin.buffer_too_small")
                mem.write(caller, body, ptr)
                return len(body)

            def argument(
                caller: wasmtime.Caller, ptr: int, size: int, dest: int, capacity: int
            ) -> int:
                name = text(caller, ptr, size)
                if name not in host.request.arguments:
                    raise DraftError("plugin.arguments_invalid")
                return write(caller, dest, capacity, host.request.arguments[name].encode("utf-8"))

            def context(caller: wasmtime.Caller, ptr: int, capacity: int) -> int:
                if host.request.notices:
                    current = host.authorize(Capability.READ)
                    if any(
                        not permits_read(current.reads, Path(notice["path"]))
                        for notice in host.request.notices
                    ):
                        raise DraftError("plugin.permission_denied")
                body = json.dumps(
                    {
                        "command": host.request.command,
                        "invocation_id": host.request.invocation_id,
                        "notices": host.request.notices,
                        **(
                            {"query_scope": host.query_scope}
                            if host.query_scope is not None
                            else {}
                        ),
                    },
                    ensure_ascii=False,
                ).encode("utf-8")
                return write(caller, ptr, capacity, body)

            def setting(
                caller: wasmtime.Caller, ptr: int, size: int, dest: int, capacity: int
            ) -> int:
                body = host.read_setting(text(caller, ptr, size))
                return write(caller, dest, capacity, body)

            def pages(
                caller: wasmtime.Caller, ptr: int, size: int, exclude: int, length: int
            ) -> int:
                return host.query_pages(text(caller, ptr, size), text(caller, exclude, length))

            def page_count(_caller: wasmtime.Caller, handle: int) -> int:
                return len(host.query(handle))

            def page_read(
                caller: wasmtime.Caller, handle: int, index: int, ptr: int, capacity: int
            ) -> int:
                return write(caller, ptr, capacity, host.read_page(handle, index))

            def page_path(
                caller: wasmtime.Caller, handle: int, index: int, ptr: int, capacity: int
            ) -> int:
                path = host.page_path(handle, index)
                return write(caller, ptr, capacity, path.as_posix().encode("utf-8"))

            def page_links(
                caller: wasmtime.Caller, ptr: int, size: int, dest: int, capacity: int
            ) -> int:
                return write(caller, dest, capacity, host.read_page_links(text(caller, ptr, size)))

            def publish(
                caller: wasmtime.Caller, ptr: int, size: int, body: int, length: int
            ) -> int:
                content = read(caller, body, length)
                try:
                    content.decode("utf-8")
                except UnicodeDecodeError as error:
                    raise DraftError("plugin.abi_invalid") from error
                return host.publish(text(caller, ptr, size), content)

            def metadata_read(
                caller: wasmtime.Caller, ptr: int, size: int, mode: int, dest: int, capacity: int
            ) -> int:
                if mode not in (0, 1):
                    raise DraftError("plugin.abi_invalid")
                body = host.read_metadata(text(caller, ptr, size), whole_page=mode == 1)
                return write(caller, dest, capacity, body)

            def metadata_update(caller: wasmtime.Caller, ptr: int, size: int) -> int:
                return host.update_metadata(read(caller, ptr, size))

            def bind(name: str, arity: int, action: Callable[..., int]) -> None:
                def guarded(caller: wasmtime.Caller, *args: int) -> int:
                    nonlocal failure
                    try:
                        if not entry_active:
                            raise DraftError("plugin.abi_invalid")
                        host.check_budget()
                        return action(caller, *args)
                    except DraftError as error:
                        failure = error
                        raise wasmtime.Trap(error.code) from error
                    except OSError as error:
                        failure = DraftError("plugin.host_io_failed")
                        raise wasmtime.Trap(failure.code) from error

                linker.define_func(
                    host.plugin.runtime.abi,
                    name,
                    wasmtime.FuncType([wasmtime.ValType.i32()] * arity, [wasmtime.ValType.i32()]),
                    guarded,
                    access_caller=True,
                )

            def capability_query(
                caller: wasmtime.Caller, ptr: int, size: int, dest: int, capacity: int
            ) -> int:
                bounds(caller, dest, capacity)
                if capacity == 0:
                    raise DraftError("plugin.buffer_too_small")
                return write(caller, dest, capacity, host.query_capability(read(caller, ptr, size)))

            def capability_result(caller: wasmtime.Caller, ptr: int, size: int) -> int:
                return host.save_query_output(read(caller, ptr, size))

            def handoff(caller: wasmtime.Caller, ptr: int, size: int, out: int, limit: int) -> int:
                from draft.plugin_host.handoff import request_handoff

                bounds(caller, out, limit)
                if limit < 512:
                    raise DraftError("plugin.buffer_too_small")
                receipt = request_handoff(host, text(caller, ptr, size))
                return write(caller, out, limit, json.dumps(asdict(receipt)).encode())

            def inspect_trash(
                caller: wasmtime.Caller, ptr: int, size: int, out: int, limit: int
            ) -> int:
                from draft.plugin_host.handoff import allowed_item

                trash_id = text(caller, ptr, size)
                path = allowed_item(host, trash_id)
                return write(
                    caller,
                    out,
                    limit,
                    json.dumps({"trash_id": trash_id, "path": path.as_posix()}).encode(),
                )

            def trash_candidates(
                caller: wasmtime.Caller, maximum: int, out: int, limit: int
            ) -> int:
                from draft.plugin_host.handoff import list_handoff_candidates

                body = json.dumps(
                    list_handoff_candidates(host, maximum),
                    ensure_ascii=False,
                    separators=(",", ":"),
                ).encode()
                return write(caller, out, limit, body)

            bind("trash_candidates", 3, trash_candidates)
            bind("trash_handoff", 4, handoff)
            bind("trash_inspect", 4, inspect_trash)
            bind("argument", 4, argument)
            bind("context", 2, context)
            bind("capability_query", 4, capability_query)

            def publish_notice(
                caller: wasmtime.Caller, kind: int, kind_len: int, path: int, path_len: int
            ) -> int:
                from draft.plugin_host.domain_notices import emit_notice

                return emit_notice(host, text(caller, kind, kind_len), text(caller, path, path_len))

            bind("capability_result", 2, capability_result)
            bind("emit_notice", 4, publish_notice)
            bind("setting", 4, setting)
            bind("pages", 4, pages)
            bind("page_count", 1, page_count)
            bind("page_path", 4, page_path)
            bind("page_read", 4, page_read)
            bind("page_links", 4, page_links)
            bind("publish", 4, publish)
            if host.metadata_mode:
                bind("metadata_read", 5, metadata_read)
                bind("metadata_update", 2, metadata_update)
            host.check_budget()
            timer = threading.Timer(
                max(0, host.deadline - time.monotonic()), engine.increment_epoch
            )
            timer.daemon = True
            timer.start()
            try:
                instance = linker.instantiate(store, module)
                entry = instance.exports(store).get("run")
                if not isinstance(entry, wasmtime.Func):
                    raise DraftError("plugin.abi_invalid")
                entry_active = True
                if entry(store) != 0:
                    raise DraftError("plugin.guest_failed")
                host.check_budget()
            except wasmtime.Trap as error:
                if failure is not None:
                    raise failure from error
                if error.trap_code == wasmtime.TrapCode.OUT_OF_FUEL:
                    raise DraftError("plugin.fuel_exhausted") from error
                if error.trap_code == wasmtime.TrapCode.INTERRUPT:
                    raise DraftError("plugin.timeout") from error
                raise DraftError("plugin.trapped") from error
            except wasmtime.WasmtimeError as error:
                raise DraftError("plugin.abi_invalid") from error
            finally:
                entry_active = False
                timer.cancel()
                timer.join()
