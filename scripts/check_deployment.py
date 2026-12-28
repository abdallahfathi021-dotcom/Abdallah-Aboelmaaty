"""Check that a running deployment serves the web app and the API together.

    python scripts/check_deployment.py http://localhost:8080

Only reads, so it is safe on a deployment in use. Needs nothing but Python.
"""

import json
import re
import sys
import urllib.error
import urllib.request


def get(url: str) -> tuple[int, dict[str, str], str]:
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            status, headers, body = response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        status, headers, body = error.code, error.headers, error.read()
    return status, {k.lower(): v for k, v in headers.items()}, body.decode()


def checks(base: str):
    """Yield ``(what is checked, passed)`` one by one."""
    status, headers, page = get(f"{base}/")
    yield "the web app is served", status == 200 and '<div id="root">' in page
    yield "browsers check the page for a new version", headers.get("cache-control") == "no-cache"

    status, _, deep = get(f"{base}/containers/ZZZU0000010")
    yield "a link to a page inside the web app works", status == 200 and deep == page

    script = re.search(r'src="(/assets/[^"]+\.js)"', page)
    status, headers, _ = get(f"{base}{script[1]}") if script else (0, {}, "")
    yield "the script is served", status == 200 and "javascript" in headers.get("content-type", "")
    yield "the script is cached", "immutable" in headers.get("cache-control", "")
    yield "a missing asset is a 404", get(f"{base}/assets/missing.js")[0] == 404

    status, _, body = get(f"{base}/api/health")
    yield "the API answers under /api", status == 200 and json.loads(body) == {"status": "ok"}
    status, headers, _ = get(f"{base}/api/no-such-path")
    yield (
        "an unknown API path is an API error, not the web app",
        status == 404 and headers["content-type"] == "application/json",
    )
    yield "the API docs find their schema", "/api/openapi.json" in get(f"{base}/api/docs")[2]
    yield "the API schema is served", get(f"{base}/api/openapi.json")[0] == 200
    yield "the API asks for a login", get(f"{base}/api/auth/me")[0] == 401

    status, _, body = get(f"{base}/api/stages")
    codes = [stage["code"] for stage in json.loads(body)] if status == 200 else []
    path = ["physical_inspection", "xray_queue", "xray_scan"]
    yield (
        "the database holds the stages, with inspection before X-ray",
        [code for code in codes if code in path] == path,
    )


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    failed = 0
    for what, passed in checks(sys.argv[1].rstrip("/")):
        print("ok  " if passed else "FAIL", what)
        failed += not passed
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
