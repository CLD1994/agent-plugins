"""构建仅供隔离验收使用的包；固定测试密钥不代表真实发布者。"""

import argparse
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from wasmtime import wat2wasm

source = Path(__file__).parent
parser = argparse.ArgumentParser()
parser.add_argument("output", type=Path)
parser.add_argument("--wat", type=Path, default=source / "counter.wat")
parser.add_argument("--manifest", type=Path, default=source / "manifest.json")
args = parser.parse_args()
output = args.output
output.mkdir(parents=True, exist_ok=True)
manifest = args.manifest.read_bytes()
module = bytes(wat2wasm(args.wat.read_text(encoding="utf-8")))
key = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
(output / "manifest.json").write_bytes(manifest)
(output / "module.wasm").write_bytes(module)
(output / "signature.ed25519").write_bytes(
    key.sign(b"draft-plugin-v1\0" + manifest + b"\0" + module)
)
(output / "publisher.pub").write_bytes(key.public_key().public_bytes_raw())
