
#!/usr/bin/env python3

import argparse
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


DEFAULT_URL = "https://jsonplaceholder.typicode.com"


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
    ):
        parsed = urlparse(base_url)

        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("Base URL must be an HTTP or HTTPS URL")

        self.base_url = base_url.rstrip("/") + "/"
        self.timeout = timeout
        self.session = requests.Session()

        retry_policy = Retry(
            total=retries,
            connect=retries,
            read=0,
            status=retries,
            backoff_factor=0.5,
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=frozenset(["GET", "HEAD", "OPTIONS"]),
            respect_retry_after_header=True,
        )

        adapter = HTTPAdapter(max_retries=retry_policy)

        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)

        self.session.headers.update({
            "Accept": "application/json",
            "User-Agent": "api-integration/2.0",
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

        if parsed.netloc != urlparse(self.base_url).netloc:
            raise ValueError("Endpoint must use the configured API host")

        return target

    def request(self, method, endpoint, data=None, params=None):
        url = self.build_url(endpoint)
        started = time.monotonic()

        try:
            response = self.session.request(
                method=method.upper(),
                url=url,
                json=data,
                params=params,
                timeout=self.timeout,
                allow_redirects=False,
            )

            result = {
                "method": method.upper(),
                "url": response.url,
                "status_code": response.status_code,
                "success": response.ok,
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

            if not response.ok:
                result["error"] = self.describe_error(response)

            return result

        except requests.exceptions.Timeout:
            error = "Request timed out"
        except requests.exceptions.ConnectionError as exc:
            error = f"Connection failed: {exc}"
        except requests.exceptions.RequestException as exc:
            error = f"Request failed: {exc}"

        return {
            "method": method.upper(),
            "url": url,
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
    ):
        collected = []
        history = []
        base_params = dict(params or {})

        for page in range(1, pages + 1):
            page_params = dict(base_params)
            page_params[page_param] = page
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

            payload = result["data"]

            if not isinstance(payload, list):
                return {
                    "success": False,
                    "error": "Paginated endpoint did not return a JSON array",
                    "pages_completed": page - 1,
                    "history": history,
                    "data": collected,
                }

            collected.extend(payload)

            if len(payload) < page_size:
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

    if not name:
        raise argparse.ArgumentTypeError(
            "Header name cannot be empty"
        )

    if any(character in name for character in "\r\n"):
        raise argparse.ArgumentTypeError(
            "Invalid header name"
        )

    if any(character in content for character in "\r\n"):
        raise argparse.ArgumentTypeError(
            "Invalid header value"
        )

    return name, content.strip()


def save_result(path, result):
    destination = Path(path).expanduser()
    destination.parent.mkdir(parents=True, exist_ok=True)

    temporary = destination.with_name(
        destination.name + ".tmp"
    )

    try:
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(
                result,
                handle,
                indent=2,
                ensure_ascii=False,
            )
            handle.write("\n")

        os.replace(temporary, destination)

    finally:
        if temporary.exists():
            temporary.unlink()


def build_parser():
    parser = argparse.ArgumentParser(
        description="Python REST API integration client"
    )

    parser.add_argument(
        "method",
        choices=["get", "post", "put", "patch", "delete"],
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

    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()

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

    client = APIClient(
        base_url=args.base_url,
        timeout=args.timeout,
        retries=args.retries,
        token=args.token,
        api_key=args.api_key,
        api_key_header=args.api_key_header,
        headers=dict(args.header),
    )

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
            )
        else:
            result = client.request(
                method=args.method,
                endpoint=args.endpoint,
                data=args.data,
                params=args.params,
            )

        if args.output:
            save_result(args.output, result)

        if args.compact:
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
