"""Send an explicit JSON file or stdin payload to the catalog ingest API."""

import argparse
import json
import os
import sys

from league.transport import ingest_url, post_payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default=os.environ.get('INGEST_URL', ''))
    parser.add_argument('--secret', default=os.environ.get('INGEST_SECRET', ''))
    parser.add_argument('--data')
    parser.add_argument('--schedule', action='store_true')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    endpoint = '/api/ingest/schedule/' if args.schedule else '/api/ingest/'
    try:
        if args.data:
            with open(args.data, encoding='utf-8') as source:
                payload = json.load(source)
        else:
            payload = json.load(sys.stdin)
        url = ingest_url(args.url, endpoint)
        if args.dry_run:
            print(f'[dry-run] POST {url}; Authorization: [redacted]')
            print(json.dumps(payload, indent=2, allow_nan=False))
        else:
            print(json.dumps(post_payload(args.url, args.secret, payload, endpoint), indent=2))
    except (ValueError, OSError, RuntimeError) as exc:
        parser.exit(1, f'Error: {exc}\n')


if __name__ == '__main__':
    main()
