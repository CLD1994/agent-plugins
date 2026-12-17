"""构建仅供隔离验收使用的包；固定测试密钥不代表真实发布者。"""

import sys
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from wasmtime import wat2wasm

source = Path(__file__).parent
output = Path(sys.argv[1])
output.mkdir(parents=True, exist_ok=True)
manifest = (source / "manifest.json").read_bytes()
module = bytes(wat2wasm((source / "counter.wat").read_text(encoding="utf-8")))
key = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
(output / "manifest.json").write_bytes(manifest)
(output / "module.wasm").write_bytes(module)
(output / "signature.ed25519").write_bytes(
    key.sign(b"draft-plugin-v1\0" + manifest + b"\0" + module)
)
(output / "publisher.pub").write_bytes(key.public_key().public_bytes_raw())
