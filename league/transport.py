"""HTTP transport for explicitly requested catalog exports."""

import json
import urllib.error
import urllib.request
from urllib.parse import urlsplit


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def ingest_url(base_url, endpoint):
    try:
        parsed = urlsplit(base_url)
        parsed.port
    except ValueError as exc:
        raise ValueError('Invalid ingest URL.') from exc
    if (not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path not in ('', '/') or parsed.scheme not in ('https', 'http')):
        raise ValueError('Ingest URL must be an HTTP(S) site origin without credentials, path, query, or fragment.')
    if parsed.scheme != 'https' and parsed.hostname not in ('localhost', '127.0.0.1', '::1'):
        raise ValueError('Remote ingest requires HTTPS.')
    return base_url.rstrip('/') + endpoint


def post_payload(base_url, secret, payload, endpoint='/api/ingest/'):
    url = ingest_url(base_url, endpoint)
    if not secret or '\r' in secret or '\n' in secret:
        raise ValueError('A nonempty ingest secret is required.')
    req = urllib.request.Request(url, data=json.dumps(payload, allow_nan=False).encode('utf-8'), method='POST',
                                 headers={'Content-Type': 'application/json', 'Authorization': f'Bearer {secret}'})
    try:
        # Redirects are rejected so a token never follows an attacker-controlled
        # Location header to another origin.
        with urllib.request.build_opener(_NoRedirect()).open(req, timeout=60) as response:
            body = response.read(1024 * 1024 + 1)
            if len(body) > 1024 * 1024:
                raise RuntimeError('Ingest response exceeds 1 MB.')
            result = json.loads(body)
            if response.status != 200 or not isinstance(result, dict) or result.get('status') != 'ok':
                raise RuntimeError('Ingest server did not confirm a successful import.')
            if result.get('warnings'):
                raise RuntimeError('Ingest reported warnings: ' + '; '.join(map(str, result['warnings'])))
            return result
    except urllib.error.HTTPError as exc:
        # Do not echo arbitrary HTML or credentials returned by a proxy.
        raise RuntimeError(f'Ingest returned HTTP {exc.code}; no redirect was followed.') from exc
    except urllib.error.URLError as exc:
        raise RuntimeError('Could not reach ingest server.') from exc
    except (TimeoutError, OSError) as exc:
        raise RuntimeError('Ingest connection failed or timed out.') from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise RuntimeError('Ingest server returned invalid JSON.') from exc
