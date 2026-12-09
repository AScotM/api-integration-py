# api-integration-py

Terminal REST API integration and diagnostics utility for Python 3.9+.

## Installation

On Enterprise Linux (RHEL, Rocky Linux, AlmaLinux and Oracle Linux) and Fedora, install the system Python 3 interpreter and pip:

```bash
sudo dnf install python3 python3-pip
```

Create an isolated virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
```

## Usage

```bash
python3 main.py get /posts --pretty
python3 main.py get /posts --pages 3 --page-size 10 --output posts.json
python3 main.py get /posts --repeat 10 --delay 0.2 --pretty
python3 main.py get /posts/1 --expect-status 200 --require-field id
python3 main.py post /posts --data '{"title":"test"}'
python3 main.py get /items --base-url https://api.example.com --pages 5 --strategy cursor --page-param cursor --items-path items --cursor-path next_cursor
python3 main.py get /posts --output posts.csv
python3 -m unittest -v
```

JSON is the default output; `--pretty` enables the lunar terminal dashboard. Exports support JSON, JSONL and CSV by extension. Authentication supports API_TOKEN, API_KEY and API_BASIC_PASSWORD environment variables. Use `--basic-user` for Basic Auth. Avoid putting credentials on the command line. TLS verification is mandatory; `--ca-bundle` selects a custom CA. Environment proxies and netrc are disabled by default; `--trust-env` opts in. Redirects are not followed. Retries on HTTP statuses are limited to read-only methods; Retry-After is reported but not automatically honored. Connection and read timeouts are separate, not a total deadline. The response byte limit applies per request, not across all pages. Query strings are redacted in diagnostic URLs; paths and payloads may still contain secrets. Export files are created with restrictive permissions. Page, offset and cursor pagination are supported; Link-header pagination is not implemented. Offset mode uses `--page-param` for the offset field. Exit codes: 0 success, 1 request or validation failure, 2 invalid CLI arguments.

## License

GPL-3.0-or-later.
