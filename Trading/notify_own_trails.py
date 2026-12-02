"""Daily trailing-stop message for the own (Scalable) depot.

Recomputes the ATR trailing stops of all open positions in trades.db (same rule
as Own Transactions > Risk: high-water mark minus k x ATR) and sends one Pushover
summary per day (details in :mod:`tradinglib.own_trail_notifier`).

Usage:
    python notify_own_trails.py /user:kurt            # update + push (once per day)
    python notify_own_trails.py /user:kurt /mult:3    # other ATR multiple for this run
    python notify_own_trails.py /user:kurt /dry       # update + print, no push
    python notify_own_trails.py /user:kurt /force     # push again today
    python notify_own_trails.py /user:kurt /rebuild_hwm /dry
                                   # reset the high-water marks to the highest close
                                   # since the buy, then recompute (no push)

The ATR multiple comes from the user's setting (Risk tab, default 2.5) unless
/mult: is given.
"""
import logging
import sys

from tradinglib import own_trail_notifier as otn


def main(argv=None) -> int:
    args = (argv or sys.argv)[1:]
    username, mult, dry, force, rebuild = 'admin', None, False, False, False
    for a in args:
        low = a.lower().lstrip('/-')
        if low.startswith('user:'):
            username = a.split(':', 1)[1]
        elif low.startswith('mult:'):
            try:
                mult = float(a.split(':', 1)[1].replace(',', '.'))
            except ValueError:
                print(f'Invalid /mult: {a}')
                return 2
        elif low == 'dry':
            dry = True
        elif low == 'force':
            force = True
        elif low == 'rebuild_hwm':
            rebuild = True
        else:
            # Refuse rather than ignore: Git Bash rewrites "/dry" into a path, and an
            # ignored "dry" means a real push.
            print(f'Unknown argument: {a}')
            return 2

    logging.basicConfig(level=logging.INFO,
                        format='%(asctime)s %(levelname)s %(name)s: %(message)s')
    res = otn.run(username=username, atr_mult=mult, notify=not dry, force=force, rebuild=rebuild)
    for tk, (old, new) in sorted(res.get('rebuilt', {}).items()):
        print(f'high-water mark {tk}: {old if old is None else round(old, 4)} -> {round(new, 4)}')
    print(res['title'])
    print(res['text'])
    print(f"-> sent: {res['sent']}")
    return 0


if __name__ == '__main__':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
    sys.exit(main())
