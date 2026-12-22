"""AnyVideo without the window: the same download code, run from the command line.

    .venv\\Scripts\\python.exe cli.py download URL [URL ...] --out FOLDER [--quality "720p (HD)"]
    .venv\\Scripts\\python.exe cli.py search "AI tools shorts" [--limit 20] [--period week]

Every run prints one line of JSON at the end (everything else goes to stderr), so another program can read it.
The window app (desktop_app.py) is not changed by this file.
"""

import argparse
import contextlib
import json
import os
import sys
import urllib.parse

import yt_dlp

from desktop_app import UniversalDownloader

MEDIA = ('.mp4', '.mkv', '.webm', '.mov', '.m4a', '.mp3', '.wav')

# YouTube's own search filters: videos only, sorted by view count, uploaded within the period.
PERIODS = {'today': 'CAMSBAgCEAE=', 'week': 'CAMSBAgDEAE=', 'month': 'CAMSBAgEEAE=', 'any': 'CAMSAhAB'}


def download(urls, out, quality):
    downloader = UniversalDownloader()
    results = []
    for url in urls:
        res = downloader.download_content(url, target_dir=out, quality=quality,
                                          playback_mode='Windows Media Player (H.264 + AAC)')
        folder = res.get('destination_folder')
        res['url'] = url
        res['files'] = [os.path.join(root, name) for root, _, names in os.walk(folder or '') for name in sorted(names)
                        if folder and name.lower().endswith(MEDIA)]
        if res.get('status') == 'success' and not res['files']:
            res['status'], res['message'] = 'error', 'Nothing was saved (private, blocked or needs a sign-in).'
        results.append(res)
    return results


def search(query, limit, period):
    url = 'https://www.youtube.com/results?' + urllib.parse.urlencode(
        {'search_query': query, 'sp': PERIODS[period]})
    opts = {'quiet': True, 'no_warnings': True, 'extract_flat': True, 'playlistend': limit, 'cachedir': False,
            'socket_timeout': 60}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False) or {}
    return [{'url': e.get('url'), 'title': e.get('title'), 'channel': e.get('channel') or e.get('uploader'),
             'views': e.get('view_count'), 'seconds': e.get('duration')}
            for e in info.get('entries') or [] if e and e.get('url')]


def main(argv=None):
    parser = argparse.ArgumentParser(prog='anyvideo', description='AnyVideo from the command line.')
    sub = parser.add_subparsers(dest='cmd', required=True)
    d = sub.add_parser('download', help='Download one or more links')
    d.add_argument('urls', nargs='+')
    d.add_argument('--out', required=True, help='Folder to save into')
    d.add_argument('--quality', default='720p (HD)', choices=list(UniversalDownloader._QUALITY_LIMITS))
    s = sub.add_parser('search', help='Find the most-viewed YouTube videos for some words')
    s.add_argument('query')
    s.add_argument('--limit', type=int, default=20)
    s.add_argument('--period', choices=list(PERIODS), default='week')
    args = parser.parse_args(argv)

    out = sys.stdout
    try:
        with contextlib.redirect_stdout(sys.stderr):
            found = download(args.urls, args.out, args.quality) if args.cmd == 'download' \
                else search(args.query, args.limit, args.period)
        ok = args.cmd == 'search' or all(r.get('status') == 'success' for r in found)
        print(json.dumps({'ok': ok, 'results': found}), file=out)
    except Exception as exc:  # noqa: BLE001 - always answer in JSON
        print(json.dumps({'ok': False, 'error': str(exc)[:500], 'results': []}), file=out)
        ok = False
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
