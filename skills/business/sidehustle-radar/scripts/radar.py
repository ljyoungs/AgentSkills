"""User-facing Skill client; no administrator credentials are read here."""
import argparse
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import httpx

LOCAL_API_HOSTS = ('localhost', '127.0.0.1', '::1')


def api_base(value):
    url = urlsplit(value)
    local = url.hostname in LOCAL_API_HOSTS
    if not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError('Invalid API base URL')
    if url.scheme != 'https' and not (local and url.scheme == 'http'):
        raise ValueError('Use HTTPS except for a local development server')
    return value.rstrip('/')


def api_client(base, **options):
    """Connect directly to loopback; retain proxy/CA settings for remote APIs."""
    base = api_base(base)
    return httpx.Client(base_url=base,
                        trust_env=urlsplit(base).hostname not in LOCAL_API_HOSTS,
                        **options)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    query = sub.add_parser('list')
    query.add_argument('--q', default='')
    query.add_argument('--category')
    query.add_argument('--kind', choices=['project', 'case', 'signal'])
    query.add_argument('--library', choices=['resources','news'])
    query.add_argument('--has-tutorial', action='store_true', default=None)
    query.add_argument('--evidence', choices=['reviewed', 'customer_reported', 'test_only',
                       'no_sales_reported', 'platform_payout', 'crowdfunding', 'not_established'])
    query.add_argument('--sort', choices=['latest', 'score'], default='latest')
    query.add_argument('--limit', type=int, default=20)
    query.add_argument('--offset', type=int, default=0)
    for cmd in ('detail', 'content', 'resources', 'comments', 'feedback', 'download'):
        sp = sub.add_parser(cmd)
        sp.add_argument('id', type=int)
        if cmd == 'feedback':
            sp.add_argument('--rating', type=int, choices=range(1, 6), required=True)
            sp.add_argument('--comment', default='')
            sp.add_argument('--experience', choices=['read', 'tutorial', 'tried'], default='read')
        elif cmd == 'download':
            sp.add_argument('index', type=int)
            sp.add_argument('--output', type=Path, required=True)
    sub.add_parser('membership')
    sub.add_parser('categories')
    a = p.parse_args()
    token = os.environ.get('RADAR_USER_TOKEN')
    headers = {'Authorization': 'Bearer ' + token} if token else {}
    base = api_base(os.environ.get('RADAR_API_URL', 'http://127.0.0.1:8000'))
    try:
        with api_client(base, headers=headers, timeout=30, follow_redirects=False) as client:
            cmd = a.command
            if cmd == 'list':
                params = {k: getattr(a, k) for k in ('q', 'category', 'kind', 'sort', 'limit', 'offset', 'has_tutorial', 'evidence', 'library') if getattr(a, k) is not None}
                r = client.get('/intelligence', params=params)
            elif cmd in ('membership', 'categories'):
                r = client.get('/' + cmd)
            else:
                path = f'/intelligence/{a.id}'
                if cmd == 'download':
                    with client.stream('GET', path + f'/resources/{a.index}/download') as response:
                        response.raise_for_status()
                        # Exclusive creation; never overwrite a user file or execute it.
                        with a.output.open('xb') as out:
                            try:
                                size = 0
                                for chunk in response.iter_bytes():
                                    size += len(chunk)
                                    if size > 100 * 1024 * 1024:
                                        raise ValueError('Client download limit exceeded')
                                    out.write(chunk)
                            except Exception:
                                out.close()
                                a.output.unlink(missing_ok=True)
                                raise
                    print(json.dumps({'downloaded': str(a.output), 'bytes': size}, ensure_ascii=False))
                    return 0
                if cmd == 'feedback':
                    r = client.put(path + '/feedback', json={'rating': a.rating, 'comment': a.comment, 'experience': a.experience})
                else:
                    suffix = {'detail': '', 'content': '/content', 'resources': '/resources', 'comments': '/feedback'}[cmd]
                    r = client.get(path + suffix)
            if r.is_error or r.is_redirect:
                print(json.dumps({'status': r.status_code, 'detail': 'Membership required' if r.status_code == 403 else 'Request failed'}, ensure_ascii=False))
                return 1
            print(json.dumps(r.json(), ensure_ascii=False, indent=2))
            return 0
    except (httpx.HTTPError, ValueError, OSError) as exc:
        print(json.dumps({'error': type(exc).__name__}, ensure_ascii=False))
        return 1

if __name__ == '__main__':
    raise SystemExit(main())
