import sys
from typing import Dict, Any


def print_help():
    """Print usage information for the CLI scripts to stdout."""
    print("Please run using parameters:\n"
          "  true - true = all index members but 5 days back only,\n"
          "  init - init = all index members full year,\n"
          "  /all - all = all tickers but does not send Pushover notifications,\n"
          "  /year:[YYYY] - get data for a specific year (max 6 years back),\n"
          "  /index:^SPX[,^DJI,...] - scan only the given index/indices (comma-separated, case-insensitive),\n"
          "  /tickers:A,B,C - only these ticker symbols (comma-separated, no quotes needed),\n"
          "  /group:NAME1,NAME2 - only tickers of the given groups from the indices table\n"
          "                       (e.g. /group:CRYPTO or /group:METALS,COMMODITIES),\n"
          "  /add_current - adds the last close price,\n"
          "  /inverse - select tickers not related to an index,\n"
          "  /silent - suppress notifications,\n"
          "  /worker:N - number of workers to use,\n"
          "  /parallel - asset_perf2: run next to another asset_perf2 on a different DB\n"
          "              (default: wait; a run on the SAME DB is always skipped),\n"
          "  /batch:N - get_asset_data: tickers per Yahoo request (default 50, 1 = one request per ticker),\n"
          "  /backfill:ind1,ind2 - fill missing indicator columns from local OHLCV (fast, no yfinance),\n"
          "                        known indicators: heikin,markov,macd,rsi,ewo,adx,dema,hor,sup,relvol,atc,fps\n"
          "  /force            - combined with /backfill: re-compute all tickers even if already filled\n"
          "                      (use when column was added with DEFAULT 0 and all values are 0),\n"
          "  /fill - fill only the days missing from the simulation instead of recomputing\n"
          "          the whole year like init: the stretch before an asset was added, plus\n"
          "          any day a nightly run skipped. Respects /index:, /group:, /all, /year:,\n"
          "  /dry  - combined with /fill: only report what is missing, write nothing,\n"
          "  /vacuum[:GLOB] - compact databases (SQLite VACUUM, reclaims space left by deletes).\n"
          "                   Without a value it takes the same DB the run would use (/year:, /all).\n"
          "                   /vacuum:asset_simulation_* takes every simulation DB, /vacuum:* every DB.\n"
          "                   Needs exclusive access — stop Streamlit and the scheduler first,\n"
          "                   and keep free disk space of about the file size,\n"
          "  /log:LEVEL - enable console logging at LEVEL (DEBUG, INFO, ...),\n"
          "  /logfile:PATH - also write logs to PATH")


def parse_args(argv=None) -> Dict[str, Any]:
    """Parse the script's simple /pref:xxx CLI style into a dict.

    Returns a dict with keys matching the variables used by asset_perf2.
    """
    if argv is None:
        argv = sys.argv

    result = {
        'simulate': True,
        'init': False,
        'all': False,
        'year': '',
        'inverse': False,
        'index_name': '',
        'index_only': False,
        'select': False,
        'index_member': False,
        'group': None,      # list[str] when set (group names from the indices table)
    'selection': None,
        'silent': False,
        'add_current': False,
        'memory': False,
        'worker': 0,
        'batch': 0,         # get_asset_data: tickers per provider request (0 = default)
        # enable console logging by default for scripts
        'log_to_console': True,
        'log_level': 'INFO',
        'log_file': None,
        # fast modes (no yfinance)
        'backfill': None,   # list[str] when set
        'force': False,     # skip already-filled check in backfill
        'parallel': False,  # asset_perf2: do not wait for another run on a different DB
        'fill': False,            # asset_perf2: nur fehlende Tage ergaenzen statt /init
        'dry': False,             # nur berichten, nichts schreiben
        'vacuum': False,          # asset_perf2: VACUUM statt Simulationslauf
        'vacuum_pattern': None,   # optionaler Glob, sonst die aufgeloeste Sim-DB
        'repair': False,    # get_asset_info: nur Ticker ohne Namen nachziehen
        'apply': False,     # sync_index_members: schreiben statt Trockenlauf
        'nocheck': False,   # sync_index_members: neue Symbole nicht validieren
        'tickers': None,    # repair_intraday_tz: nur diese Ticker (kommagetrennt)
        'purge_h60': False, # repair_intraday_tz: Stundendaten verwerfen (einmalig!)
    }

    if len(argv) <= 1:
        return result

    if argv[1].lower() == 'true':
        result['simulate'] = True
    if argv[1].lower() == 'init':
        result['init'] = True

    for i in range(1, len(argv)):
        if len(argv[i]) == 0:
            continue
        if argv[i][:1] == '/':
            # Lower-case only the key (prefix before ':'), leave the value as-is
            # — otherwise case-sensitive values would be lost
            # (e.g. /index:^SPX or /select:'... LIKE "%.MC"'; SQLite '='/ LIKE
            # are case-sensitive). Values that should be case-insensitive are
            # explicitly normalised below (group → upper, backfill → lower).
            raw = argv[i][1:]
            if ":" in raw:
                pref, suf = raw.split(':', 1)
            else:
                pref, suf = raw, None
            pref = pref.lower()
            if pref == 'silent':
                result['silent'] = True
            if pref == 'select':
                result['select'] = True
                if suf:
                    result['selection'] = suf
            if pref == 'index_member':
                result['index_member'] = True
            if pref == 'add_current':
                result['add_current'] = True
            if pref == 'all':
                result['all'] = True
            if pref == 'init':
                result['init'] = True
            if pref == 'inverse':
                result['inverse'] = True
            if pref == 'memory':
                result['memory'] = True
            if pref == 'year' and suf:
                try:
                    result['year'] = int(suf)
                except Exception:
                    result['year'] = ''
            if pref == 'worker' and suf:
                try:
                    result['worker'] = int(suf)
                except Exception:
                    result['worker'] = 1
            if pref == 'batch' and suf:
                try:
                    result['batch'] = max(1, int(suf))
                except Exception:
                    result['batch'] = 0
            if pref == 'index':
                if suf:
                    result['index_name'] = suf
                else:
                    result['index_only'] = True
            if pref == 'group' and suf:
                # Group names in the DB are uppercase (CRYPTO, METALS, ^GDAXI …);
                # the query also uses UPPER(i.name) → input case is irrelevant.
                result['group'] = [s.strip().upper() for s in suf.split(',') if s.strip()]
            if pref == 'log':
                result['log_to_console'] = True
                if suf:
                    result['log_level'] = suf.upper()
            if pref == 'logfile' and suf:
                result['log_file'] = suf
            if pref == 'backfill' and suf:
                # Indicator keys in INDICATOR_BACKFILL_MAP are lowercase →
                # normalise input so that /backfill:Heikin still matches.
                result['backfill'] = [s.strip().lower() for s in suf.split(',') if s.strip()]
            if pref == 'fill':
                result['fill'] = True
            if pref == 'dry':
                result['dry'] = True
            if pref == 'vacuum':
                result['vacuum'] = True
                if suf:
                    result['vacuum_pattern'] = suf
            if pref == 'force':
                result['force'] = True
            if pref == 'parallel':
                result['parallel'] = True
            if pref == 'repair':
                result['repair'] = True
            if pref == 'apply':
                result['apply'] = True
            if pref == 'nocheck':
                result['nocheck'] = True
            if pref == 'tickers' and suf:
                result['tickers'] = suf
            if pref == 'purge_h60':
                result['purge_h60'] = True
            if pref == 'stale':
                result['stale'] = True   # recompute_sim_rows: rows whose close != day_data
            if pref == 'since' and suf:
                result['since'] = suf    # recompute_sim_rows /stale: first day (YYYY-MM-DD)
            if pref == 'simdb' and suf is not None:
                result['simdb'] = suf    # recompute_sim_rows /stale: '' | all | etp
            if pref == 'build':
                result['build'] = True
            if pref == 'update':
                result['update'] = suf or True
            if pref == 'extras':
                result['extras'] = True  # get_asset_info: only the quality-score extras
            if pref == 'show' and suf:
                result['show'] = suf     # quality_score: one ticker in detail

    return result


def parse_interval_periods(argv=None):
    """Parse positional interval:period pairs from argv while preserving
    the original script behavior.

    Returns: (intervals, periods, pos, arg)
      - intervals: list of interval strings (left side of colon)
      - periods: list of period strings (right side of colon)
      - pos: '' if no pairs found, otherwise the integer index of the last ':' found
      - arg: last pref-style argument (without leading '/') seen, or '' when none
    """
    if argv is None:
        argv = sys.argv

    intervals = []
    periods = []
    pos = ''
    arg = ''

    last_suf = None
    for i in range(1, len(argv)):
        a = argv[i]
        if not a:
            continue
        # treat args that start with '/' as pref-style options and do not
        # parse them as interval:period colon pairs (cleanup of legacy ambiguity)
        if a.startswith('/'):
            try:
                arg = a[1:]
            except Exception:
                pass
            continue

        # only non-pref args may be colon pairs like '1d:1mo'
        if ':' in a:
            try:
                pos = a.index(':')
                pref, suf = a.split(':', 1)
                intervals.append(pref)
                periods.append(suf)
                last_suf = suf
            except Exception:
                # ignore malformed pairs
                pass

    return intervals, periods, pos, arg, last_suf
