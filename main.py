#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later

import argparse
import json
import os
import sys
import time
import tempfile
import math
import statistics
import csv
import re
from urllib.parse import urlsplit, urlunsplit
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.text import Text
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


DEFAULT_URL = "https://jsonplaceholder.typicode.com"



SAFE_HEADERS = {"content-type", "content-length", "date", "server", "cache-control", "retry-after", "etag", "x-ratelimit-limit", "x-ratelimit-remaining"}


def origin(url):
    parsed = urlsplit(url)
    return parsed.scheme.lower(), parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)


def safe_url(url):
    parsed = urlsplit(url)
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "REDACTED" if parsed.query else "", ""))


def field(value, path):
    for key in path.split("."):
        if isinstance(value, dict):
            value = value.get(key)
        elif isinstance(value, list) and key.isdecimal() and int(key) < len(value):
            value = value[int(key)]
        else:
            return None
    return value


def csv_safe(value):
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def benchmark(samples):
    times = sorted(row["elapsed_seconds"] * 1000 for row in samples)
    return {"success": all(row["success"] for row in samples),
            "data": samples[-1].get("data"),
            "samples": [{k: v for k, v in row.items() if k != "data"} for row in samples],
            "benchmark": {"count": len(times), "minimum_ms": min(times),
                          "median_ms": statistics.median(times),
                          "p95_ms": times[math.ceil(.95 * len(times)) - 1],
                          "maximum_ms": max(times)}}


def dashboard(result):
    console = Console()
    table = Table(show_header=False, expand=True, border_style="grey50")
    table.add_column("Metric", style="bright_blue")
    table.add_column("Value", style="grey85")
    for key in ("method", "url", "status_code", "elapsed_seconds", "payload_bytes", "pages_completed", "items_collected", "error"):
        if key in result:
            table.add_row(key.replace("_", " ").title(), Text(str(result[key])))
    for key, value in result.get("benchmark", {}).items():
        table.add_row(key.replace("_", " ").title(), Text(str(round(value, 3))))
    console.print(Panel(table, title="API INTEGRATION / PYTHON 3.0", subtitle="LUNAR TRANSPORT OBSERVATORY", border_style="bright_blue"))
    console.print(Text("SUCCESS" if result["success"] else "FAILED", style="green" if result["success"] else "red"))
    if result.get("data") is not None:
        preview = json.dumps(result["data"], ensure_ascii=False, indent=2)
        console.print(Panel(Text(preview[:4000] + ("\n[preview truncated]" if len(preview) > 4000 else "")), title="Payload preview", border_style="grey50"))


class APIClient:
    def __init__(
        self,
        base_url,
        timeout=10,
        retries=3,
        token=None,
        api_key=None,
        api_key_header="X-API-Key",
        headers=None,
        connect_timeout=5,
        max_bytes=8 * 1024 * 1024,
        ca_bundle=None,
        basic_user=None,
        basic_password=None,
        trust_env=False,
    ):
        parsed = urlparse(base_url)

        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("Base URL must be an HTTP or HTTPS URL")

        self.base_url = base_url.rstrip("/") + "/"
        self.timeout = (connect_timeout, timeout)
        self.max_bytes = max_bytes
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("Base URL cannot contain credentials, query or fragment")
        self.session = requests.Session()
        self.session.trust_env = trust_env
        self.session.verify = ca_bundle or True
        if basic_user is not None:
            self.session.auth = (basic_user, basic_password or "")

        retry_policy = Retry(
            total=retries,
            connect=retries,
            read=0,
            status=retries,
            backoff_factor=0.5,
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=frozenset(["GET", "HEAD", "OPTIONS"]),
            respect_retry_after_header=False,
            raise_on_status=False,
            redirect=0,
        )

        adapter = HTTPAdapter(max_retries=retry_policy)

        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)

        self.session.headers.update({
            "Accept": "application/json",
            "User-Agent": "api-integration-py/3.0",
        })

        if headers:
            self.session.headers.update(headers)

        if token:
            self.session.headers["Authorization"] = f"Bearer {token}"

        if api_key:
            self.session.headers[api_key_header] = api_key

    def build_url(self, endpoint):
        if endpoint.startswith(("http://", "https://")):
            target = endpoint
        else:
            target = urljoin(self.base_url, endpoint.lstrip("/"))

        parsed = urlparse(target)

        if parsed.scheme not in ("http", "https"):
            raise ValueError("Unsupported URL scheme")

        if parsed.username or parsed.password or parsed.fragment:
            raise ValueError("Endpoint credentials and fragments are forbidden")
        if origin(target) != origin(self.base_url):
            raise ValueError("Endpoint must use the configured API host")

        if parsed.scheme != "https" and (self.session.auth or any(k.lower() not in {"accept", "user-agent", "accept-encoding", "connection"} for k in self.session.headers)):
            raise ValueError("Authentication or custom headers require HTTPS")
        return target

    def request(self, method, endpoint, data=None, params=None):
        url = self.build_url(endpoint)
        started = time.monotonic()

        try:
            with self.session.request(
                method=method.upper(),
                url=url,
                json=data,
                params=params,
                timeout=self.timeout,
                allow_redirects=False,
                stream=True,
            ) as response:
                chunks = bytearray()
                for chunk in response.iter_content(chunk_size=65536):
                    if len(chunks) + len(chunk) > self.max_bytes:
                        raise ValueError("Response exceeds configured byte limit")
                    chunks.extend(chunk)
                response._content = bytes(chunks)
                response._content_consumed = True

            result = {
                "method": method.upper(),
                "url": safe_url(response.url),
                "status_code": response.status_code,
                "success": 200 <= response.status_code < 300,
                "elapsed_seconds": round(
                    time.monotonic() - started, 4
                ),
                "content_type": response.headers.get(
                    "Content-Type", ""
                ),
                "rate_limit": {
                    "limit": response.headers.get("X-RateLimit-Limit"),
                    "remaining": response.headers.get(
                        "X-RateLimit-Remaining"
                    ),
                    "reset": response.headers.get("X-RateLimit-Reset"),
                    "retry_after": response.headers.get("Retry-After"),
                },
                "data": None,
            }

            if response.content:
                try:
                    result["data"] = response.json()
                except ValueError:
                    result["data"] = response.text

            result["payload_bytes"] = len(chunks)
            result["headers"] = {k: v for k, v in response.headers.items() if k.lower() in SAFE_HEADERS}
            if not result["success"]:
                result["error"] = self.describe_error(response)

            return result

        except ValueError as exc:
            error = str(exc)
        except requests.exceptions.Timeout:
            error = "Request timed out"
        except requests.exceptions.ConnectionError as exc:
            error = "Connection failed"
        except requests.exceptions.RequestException as exc:
            error = "Request failed: " + type(exc).__name__

        return {
            "method": method.upper(),
            "url": safe_url(url),
            "success": False,
            "elapsed_seconds": round(
                time.monotonic() - started, 4
            ),
            "error": error,
            "data": None,
        }

    @staticmethod
    def describe_error(response):
        descriptions = {
            400: "Bad request",
            401: "Authentication required or invalid credentials",
            403: "Access forbidden",
            404: "Resource not found",
            405: "HTTP method not allowed",
            409: "Resource conflict",
            422: "Request validation failed",
            429: "API rate limit exceeded",
            500: "Internal server error",
            502: "Bad gateway",
            503: "Service unavailable",
            504: "Gateway timeout",
        }

        return descriptions.get(
            response.status_code,
            f"HTTP error {response.status_code}",
        )

    def paginate(
        self,
        endpoint,
        params=None,
        pages=1,
        page_size=10,
        page_param="_page",
        size_param="_limit",
        delay=0,
        strategy="page",
        items_path=None,
        cursor_path="next_cursor",
    ):
        collected = []
        history = []
        base_params = dict(params or {})

        cursor = None
        seen = set()
        for page in range(1, pages + 1):
            page_params = dict(base_params)
            if strategy == "page":
                page_params[page_param] = page
            elif strategy == "offset":
                page_params[page_param] = (page - 1) * page_size
            elif cursor is not None:
                page_params[page_param] = cursor
            page_params[size_param] = page_size

            result = self.request(
                "GET",
                endpoint,
                params=page_params,
            )

            history.append({
                "page": page,
                "status_code": result.get("status_code"),
                "success": result["success"],
                "elapsed_seconds": result["elapsed_seconds"],
            })

            if not result["success"]:
                return {
                    "success": False,
                    "pages_requested": pages,
                    "pages_completed": page - 1,
                    "items_collected": len(collected),
                    "history": history,
                    "data": collected,
                    "error": result.get("error"),
                }

            payload = field(result["data"], items_path) if items_path else result["data"]

            if not isinstance(payload, list):
                return {
                    "success": False,
                    "error": "Paginated endpoint did not return a JSON array",
                    "pages_completed": page - 1,
                    "history": history,
                    "data": collected,
                }

            collected.extend(payload)

            if strategy == "cursor":
                cursor = field(result["data"], cursor_path)
                if cursor is None or cursor == "":
                    break
                if not isinstance(cursor, (str, int)) or cursor in seen:
                    return {"success": False, "error": "Invalid or repeated cursor", "data": collected, "history": history}
                seen.add(cursor)
            elif len(payload) < page_size:
                break

            if delay > 0 and page < pages:
                time.sleep(delay)

        return {
            "success": True,
            "pages_requested": pages,
            "pages_completed": len(history),
            "items_collected": len(collected),
            "history": history,
            "data": collected,
        }

    def close(self):
        self.session.close()


def parse_json(value):
    try:
        return json.loads(value)
    except json.JSONDecodeError as exc:
        raise argparse.ArgumentTypeError(
            f"Invalid JSON: {exc}"
        ) from exc


def parse_header(value):
    if ":" not in value:
        raise argparse.ArgumentTypeError(
            "Header must use NAME:VALUE format"
        )

    name, content = value.split(":", 1)
    name = name.strip()

    if not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", name):
        raise argparse.ArgumentTypeError(
            "Header name cannot be empty"
        )

    if any(character in name for character in "\r\n"):
        raise argparse.ArgumentTypeError(
            "Invalid header name"
        )

    if any(ord(character) < 32 and character != "\t" or ord(character) == 127 for character in content):
        raise argparse.ArgumentTypeError(
            "Invalid header value"
        )

    return name, content.strip()


def save_result(path, result):
    destination = Path(path).expanduser()
    destination.parent.mkdir(parents=True, exist_ok=True)

    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=destination.parent, delete=False) as handle:
            temporary = Path(handle.name)
            if destination.suffix == ".jsonl":
                rows = result.get("data")
                for row in rows if isinstance(rows, list) else [result]:
                    handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            elif destination.suffix == ".csv":
                rows = result.get("data")
                if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                    raise ValueError("CSV requires an array of objects")
                keys = sorted({key for row in rows for key in row})
                writer = csv.DictWriter(handle, fieldnames=keys)
                writer.writeheader()
                for row in rows:
                    writer.writerow({k: csv_safe(v) for k, v in row.items()})
            else:
                json.dump(result, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def build_parser():
    parser = argparse.ArgumentParser(
        description="Python REST API integration client"
    )

    parser.add_argument(
        "method",
        choices=["get", "post", "put", "patch", "delete", "head", "options"],
    )

    parser.add_argument(
        "endpoint",
    )

    parser.add_argument(
        "--base-url",
        default=DEFAULT_URL,
    )

    parser.add_argument(
        "--data",
        type=parse_json,
    )

    parser.add_argument(
        "--params",
        type=parse_json,
    )

    parser.add_argument(
        "--token",
        default=os.environ.get("API_TOKEN"),
    )

    parser.add_argument(
        "--api-key",
        default=os.environ.get("API_KEY"),
    )

    parser.add_argument(
        "--api-key-header",
        default="X-API-Key",
    )

    parser.add_argument(
        "--header",
        action="append",
        type=parse_header,
        default=[],
    )

    parser.add_argument(
        "--timeout",
        type=float,
        default=10,
    )

    parser.add_argument(
        "--retries",
        type=int,
        default=3,
    )

    parser.add_argument(
        "--pages",
        type=int,
        default=1,
    )

    parser.add_argument(
        "--page-size",
        type=int,
        default=10,
    )

    parser.add_argument(
        "--page-param",
        default="_page",
    )

    parser.add_argument(
        "--size-param",
        default="_limit",
    )

    parser.add_argument(
        "--delay",
        type=float,
        default=0,
    )

    parser.add_argument(
        "--output",
    )

    parser.add_argument(
        "--compact",
        action="store_true",
    )

    parser.add_argument("--pretty", action="store_true", help="Lunar terminal dashboard")
    parser.add_argument("--connect-timeout", type=float, default=5)
    parser.add_argument("--max-bytes", type=int, default=8 * 1024 * 1024)
    parser.add_argument("--ca-bundle")
    parser.add_argument("--trust-env", action="store_true", help="Enable environment proxies and netrc")
    parser.add_argument("--basic-user")
    parser.add_argument("--strategy", choices=["page", "offset", "cursor"], default="page")
    parser.add_argument("--items-path")
    parser.add_argument("--cursor-path", default="next_cursor")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--expect-status", type=int, action="append")
    parser.add_argument("--require-field", action="append", default=[])
    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()

    if not all(math.isfinite(v) for v in (args.timeout, args.connect_timeout, args.delay)):
        parser.error("Timeouts and delay must be finite")
    if args.connect_timeout <= 0 or args.max_bytes <= 0 or args.repeat < 1:
        parser.error("Connection timeout, byte limit and repeat must be positive")
    if args.repeat > 1 and (args.method not in ("get", "head", "options") or args.pages > 1):
        parser.error("Benchmarking requires a single read-only request")
    if args.pretty and args.compact:
        parser.error("Choose pretty or compact output")
    if args.timeout <= 0:
        parser.error("--timeout must be positive")

    if args.retries < 0:
        parser.error("--retries cannot be negative")

    if args.pages < 1:
        parser.error("--pages must be at least 1")

    if args.page_size < 1:
        parser.error("--page-size must be at least 1")

    if args.delay < 0:
        parser.error("--delay cannot be negative")

    if args.params is not None and not isinstance(args.params, dict):
        parser.error("--params must be a JSON object")

    if args.method in ("post", "put", "patch"):
        if not isinstance(args.data, (dict, list)):
            parser.error(
                "--data must contain a JSON object or array"
            )

    if args.pages > 1 and args.method != "get":
        parser.error("Pagination is only supported for GET")

    try:
        client = APIClient(
        base_url=args.base_url,
        timeout=args.timeout,
        retries=args.retries,
        token=args.token,
        api_key=args.api_key,
        api_key_header=args.api_key_header,
        headers=dict(args.header),
        connect_timeout=args.connect_timeout,
        max_bytes=args.max_bytes,
        ca_bundle=args.ca_bundle,
        basic_user=args.basic_user,
        basic_password=os.environ.get("API_BASIC_PASSWORD"),
        trust_env=args.trust_env,
        )
    except (ValueError, OSError) as exc:
        parser.error(str(exc))

    try:
        if args.pages > 1:
            result = client.paginate(
                endpoint=args.endpoint,
                params=args.params,
                pages=args.pages,
                page_size=args.page_size,
                page_param=args.page_param,
                size_param=args.size_param,
                delay=args.delay,
                strategy=args.strategy,
                items_path=args.items_path,
                cursor_path=args.cursor_path,
            )
        else:
            result = client.request(
                method=args.method,
                endpoint=args.endpoint,
                data=args.data,
                params=args.params,
            )

        if args.repeat > 1:
            samples = [result]
            for _ in range(args.repeat - 1):
                if args.delay:
                    time.sleep(args.delay)
                samples.append(client.request(args.method, args.endpoint, args.data, args.params))
            result = benchmark(samples)
        checks = result.get("samples", [result])
        if args.expect_status:
            statuses = result.get("history", checks)
            if any(row.get("status_code") not in args.expect_status for row in statuses):
                result["success"] = False
                result["error"] = "Unexpected HTTP status"
        for path in args.require_field:
            if field(result.get("data"), path) is None:
                result["success"] = False
                result["error"] = "Missing or null required field: " + path
        if args.output:
            save_result(args.output, result)

        if args.pretty:
            dashboard(result)
        elif args.compact:
            print(json.dumps(
                result,
                separators=(",", ":"),
                ensure_ascii=False,
            ))
        else:
            print(json.dumps(
                result,
                indent=2,
                ensure_ascii=False,
            ))

        return 0 if result["success"] else 1

    except (ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
