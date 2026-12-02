"""Morning briefing for the own and the Multi Strategies depot.

Collects the depot changes, rule findings, trailing stops, market picture,
sector leaders, trend candidates, upcoming events and headlines, archives the
report in briefing.db, adds an AI summary and sends one Pushover message with a
link to the Briefing page (details in :mod:`tradinglib.briefing`).

Usage:
    python morning_briefing.py /user:kurt              # daily report + push
    python morning_briefing.py /user:kurt /weekly      # weekly report + push
    python morning_briefing.py /user:kurt /dry         # build and archive, no push
    python morning_briefing.py /user:kurt /noai        # without AI summary
    python morning_briefing.py /user:kurt /nonews      # without headlines (no network)
    python morning_briefing.py /user:kurt /force       # again, although already sent

Unknown arguments abort the run: Git Bash rewrites "/dry" into a path, and an
ignored "dry" would mean a real push.
"""
import logging
import sys

from tradinglib import briefing


def main(argv=None) -> int:
    args = (argv or sys.argv)[1:]
    opts = {'username': 'admin', 'kind': 'daily', 'notify': True, 'ai': True,
            'force': False, 'news': True, 'today': None}
    for a in args:
        low = a.lower().lstrip('/-')
        if low.startswith('user:'):
            opts['username'] = a.split(':', 1)[1]
        elif low.startswith('date:'):
            opts['today'] = a.split(':', 1)[1]
        elif low == 'weekly':
            opts['kind'] = 'weekly'
        elif low == 'dry':
            opts['notify'] = False
        elif low == 'noai':
            opts['ai'] = False
        elif low == 'nonews':
            opts['news'] = False
        elif low == 'force':
            opts['force'] = True
        else:
            print(f'Unknown argument: {a}')
            return 2

    logging.basicConfig(level=logging.INFO,
                        format='%(asctime)s %(levelname)s %(name)s: %(message)s')
    rep = briefing.run(**opts)
    print(rep.get('push_text', ''))
    if rep.get('ai_text'):
        print('\n--- AI ---\n' + rep['ai_text'])
    errors = (rep.get('payload') or {}).get('errors') or {}
    if errors:
        print('\n--- errors ---')
        for k, v in errors.items():
            print(f'{k}: {v}')
    print(f"-> archived {rep.get('date')} {rep.get('kind')}, sent: {rep.get('sent')}")
    return 0


if __name__ == '__main__':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
    sys.exit(main())
