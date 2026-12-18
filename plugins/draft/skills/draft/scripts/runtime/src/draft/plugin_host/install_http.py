"""有界读取已校验 HTTP 来源；由父进程约束整个请求的时间和输出。"""

from __future__ import annotations

import sys
import urllib.request
from http.client import HTTPException
from typing import cast


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(  # pyright: ignore[reportIncompatibleMethodOverride]
        self,
        req: urllib.request.Request,
        fp: object,
        code: int,
        msg: str,
        headers: object,
        newurl: str,
    ) -> None:
        return None


def main() -> int:
    url = sys.argv[1]
    limit = int(sys.argv[2])
    try:
        with urllib.request.build_opener(_NoRedirect()).open(url, timeout=30) as response:
            while limit > 0:
                part = cast(bytes, response.read(min(limit, 65536)))
                if not part:
                    return 0
                sys.stdout.buffer.write(part)
                limit -= len(part)
    except (OSError, ValueError, HTTPException):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
