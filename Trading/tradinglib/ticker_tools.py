import logging
import os
import sqlite3
import inspect
from datetime import datetime, timedelta
import time
from io import BytesIO
import pandas as pd
# yfinance access is centralized in tradinglib.market_data (md).
# Avoid direct yfinance calls here to keep data access through the wrapper.
import json
from math import floor
from urllib.parse import quote

from tradinglib import tools
from tradinglib.tools import open_db
import tradinglib.indicator as indicator_pkg

logger = logging.getLogger(__name__)
import pkgutil
import importlib
import re
from typing import Tuple
import streamlit as st 
from tradinglib.utils import DataUtils
from tradinglib import market_data as md


def exchange_calendar(asset_info_path: str, ticker: str) -> Tuple[str, bool]:
    """(exchange timezone, trades on weekends) for a ticker.

    Read from asset_info.db; unknown symbols fall back to UTC and a
    weekday-only calendar unless the symbol looks like a crypto pair.
    """
    tz, quote_type = None, None
    if asset_info_path and os.path.exists(asset_info_path):
        try:
            con = sqlite3.connect(f"file:{asset_info_path}?mode=ro", uri=True)
            try:
                row = con.execute(
                    "SELECT exchangeTimezoneName, quoteType FROM asset_info "
                    "WHERE ticker = ?", (ticker,)).fetchone()
            finally:
                con.close()
            if row:
                tz, quote_type = row
        except Exception:
            logging.getLogger(__name__).debug(
                "no exchange calendar for %s", ticker, exc_info=True)
    try:
        import zoneinfo
        zoneinfo.ZoneInfo(tz)
    except Exception:
        tz = "UTC"
    weekends = (str(quote_type or "").upper() == "CRYPTOCURRENCY"
                or bool(re.search(r"-(USD|EUR|USDT|BTC|ETH)$", ticker)))
    return tz, weekends


def calculate_investment(asset_log_vola=0.20, target_avg=2000, ref_vola=0.1):
    """Compute a volatility-scaled investment amount.

    Invests proportionally more when asset volatility is low, less when high.
    Capped at 3× target_avg to avoid concentration risk.
    """
    # Scaling factor: invest less at high volatility, more at low volatility
    factor = ref_vola / asset_log_vola

    # Optional: cap to avoid concentration risk (e.g. max 3x average)
    final_amount = target_avg * min(factor, 3.0) 
    
    return round(final_amount, 2)

class OHLCQueryPlanner:
    """
    Plans which table and how many rows need to be loaded
    to cover a given aggregation interval and time period.
    Trading hours (e.g. 480 min/day) are taken into account.
    """

    # Max. trading values per day per data source
    DATA_RESOLUTION_PER_DAY = {
        "min": 480,     # 8h * 60min
        "h60": 8,         # 8 hours per day
        "day": 1,          # 1 per trading day
        "month": 1 / 21,   # approx. 1 per 21 trading days
    }

    # Mapping from target interval to source data type
    INTERVAL_TO_SOURCE = [
        ("min", ["m"]),
        ("h60",   ["h"]),
        ("day",    ["d", "wk"]),
        ("month",  ["mo", "y"]),
    ]

    # Trading calendar: how many trading days per week/month/year
    PERIOD_TO_TRADING_DAYS = {
        "h": 1/8,
        "d": 1,
        "wk": 5,
        "mo": 21,
        "y": 252,  # 21 days * 12 months
        "max": 25*252,  # 21 days * 12 months
    }

    def __init__(self, interval: str, period: str):
        self.interval = interval
        self.period = period
        self.source_table = self._resolve_source_table()
        self.required_rows = self._calculate_required_rows()

    def _parse_freq(self, s: str) -> Tuple[int, str]:
        """Parse a frequency string like '5m' or '1wk' into (value, unit)."""
        if s == "max":
            return 1, s
        match = re.match(r"(\d+)([a-z]+)", s)
        if not match:
            raise ValueError(f"unknown format: {s}")
        return int(match[1]), match[2]

    def _resolve_source_table(self) -> str:
        """Map the requested interval to the correct SQLite source table prefix."""
        (_, unit) = self._parse_freq(self.interval) 
        for base_table, intervals in self.INTERVAL_TO_SOURCE:
            if unit in intervals:
                return base_table
        raise ValueError(f"unknown intervall: {self.interval}")

    def _calculate_required_rows(self) -> int:
        """Calculate the number of rows needed to cover the requested period at the given interval."""
        interval_val, _ = self._parse_freq(self.interval)
        period_val, period_unit = self._parse_freq(self.period)

        base = self.source_table
        resolution_per_day = self.DATA_RESOLUTION_PER_DAY[base]

        if period_unit not in self.PERIOD_TO_TRADING_DAYS:
            raise ValueError(f"unknown periods: {period_unit}")

        total_trading_days = period_val * self.PERIOD_TO_TRADING_DAYS[period_unit]
        rows_per_day = resolution_per_day

        return int(total_trading_days * rows_per_day)

    def get_plan(self) -> Tuple[str, int]:
        """Return (table_name, required_rows) for the configured interval/period combination."""
        return f"{self.source_table}_data", self.required_rows


class TickerTools(tools.Tools):

    xr = {}
    imported_modules = {}
    intervals=["1m","60m","1d", "1mo"]
    periods=['7d','60d','max','max']

    def add_url(self, search, interval: str = '30m', period: str = '1mo'):
        """Build an app-internal URL for a ticker detail page."""
        try:
            search = search[:20]
            for r in [',','-',"'",'\"',".",";","/","#","+","&","(",")","[","]","=","@"]:
                search = search.replace(r, ' ')
            search = quote(search, safe='')
        except Exception:
            pass
        return f'/?symbol={search}&details=True'#&interval=1mo&period=10y&details=False'

    def load_tradinglib_indicator_instances(self):
        """Dynamically import all indicator modules from the tradinglib.indicator package."""
        # Dynamically import all modules in the indicator package, except those starting with "_"
        for loader, module_name, is_pkg in pkgutil.iter_modules(indicator_pkg.__path__):
            if not module_name.startswith("_"):
                full_module_name = f"{indicator_pkg.__name__}.{module_name}"
                try:
                    self.imported_modules[module_name] = importlib.import_module(full_module_name)
                except Exception as e:
                    logger.warning("Indicator '%s' konnte nicht geladen werden: %s", module_name, e)


    def init_instance(self, instance_name=None, replace_values_in_df=False, df=pd.DataFrame(), symbol=None):
        """Instantiate indicator plugin(s) and attach them as attributes on self.

        Pass instance_name to load a single indicator; omit to load all discovered ones.
        When replace_values_in_df=True, self.df is updated with the indicator's output.
        """
        # Load instances — reload if the requested module is missing (picks up
        # newly added indicator files without requiring a server restart)
        if len(self.imported_modules) == 0 or (
            instance_name is not None and instance_name not in self.imported_modules
        ):
            self.load_tradinglib_indicator_instances()

        sys_conf = getattr(self, 'sys_conf', None)

        def instanciate(name, module):

            class_name = name.capitalize()
            try:
                cls = getattr(module, class_name)

                # Merge stored plugin params over defaults (if any)
                extra = {}
                if sys_conf and hasattr(cls, 'params') and cls.params:
                    extra = sys_conf.get_plugin_params(name)

                # Filter to params accepted by __init__ to avoid TypeError
                # when the DB contains stale or style_params keys.
                try:
                    valid = set(inspect.signature(cls.__init__).parameters) - {'self'}
                    extra = {k: v for k, v in extra.items() if k in valid}
                except Exception:
                    pass

                if df.empty:
                    instance = cls(df=self.df, **extra)
                else:
                    instance = cls(df=df, symbol=symbol, **extra)
                    replace_values_in_df = False

                setattr(self, name, instance)
                if replace_values_in_df:
                    self.df = instance.df

            except AttributeError:
                logger.warning("Not found '%s' in '%s'", class_name, name)
            except Exception as e:
                logger.error("Error in '%s': %s", class_name, e)

        if instance_name is None:
            for name, module in self.imported_modules.items():
                instanciate(name, module)
        elif instance_name in self.imported_modules:
            instanciate(instance_name, self.imported_modules[instance_name])
        else:
            logger.warning("Indicator module '%s' not found in imported_modules", instance_name)


    def get_sheet_as_df(self, ticker, item, name):
        """Extract a financial sheet (e.g. balance sheet) from a ticker dict as a DataFrame."""
        try:
            sht = self.get_ticker_value(ticker,item, True)                
            columns = []
            try:
                for key in sht['columns']:
                    time = datetime.fromtimestamp(int(key/1000)).strftime("%Y-%m-%d")
                    columns.append(time)
            except Exception:
                pass

            del sht['columns']
            sht_df = pd.DataFrame(sht['data'], columns=columns, index=sht['index'])
            sht_df.index.name = name

            return sht_df

        except Exception:
            pass

        return pd.DataFrame()
    

    def get_ticker_value(self, ticker, key, from_json=False, digits=2):
        """Safely extract a scalar value from a ticker metadata DataFrame.

        from_json=True: deserializes the raw string as JSON first.
        Returns 0 for missing or NaN values.
        """
        def _get_value(id, key):
            return ticker[key].iloc[id]

#        if 1:
        try:
            v = _get_value(0,key)
        except Exception:
            pass

        try:
            if from_json:
                v  = json.loads(v.replace("'", "\""))
        except Exception:
            pass
    
        value = 0
        try:
            value = v
        except Exception:
            pass
    
        # 1703980800
        if value != value:
            value = 0
        if value == None:
            value = 0

        if not type(value) == str and not type(value) == dict:
            return round(float(value),digits)
            
        return value


    def transform_df(self, df):
        """Transpose a DataFrame and promote the first row to column headers."""
        df = df.reset_index()
        df = df[df.columns[1:]]
        df = df.transpose()
        new_header = df.iloc[0] #grab the first row for the header
        df = df[1:] #take the data less the header row
        df.columns = new_header #set the header row as the df header

        return df


    def get_income_statement(self, t, symbol):
        """Return the income statement for ticker t as a transposed DataFrame."""
        df = t.income_statement()
        return self.transform_df(df)


    def get_exchange_rate(self, symbol='EUR', system_currency='EUR', period='1d', interval='1m'):
        """Return the exchange rate symbol→system_currency (delegates to DataUtils for caching)."""
        # Delegate to the centralized helper in DataUtils which provides caching
        try:
            return DataUtils.get_exchange_rate(symbol=symbol, system_currency=system_currency, period=period, interval=interval)
        except Exception:
            return 1


    def get_table_name(self, interval):
        """Return the SQLite table name for the given interval (delegates to DataUtils)."""
        return DataUtils.get_table_name(interval)
        
    def get_num_rows(self, df):
        """Return the number of rows in df (delegates to DataUtils)."""
        return DataUtils.get_num_rows(df)


    def fetch_yahoo_ticker_data(self, symbol, period, interval):
        """Download price history and metadata from Yahoo Finance via market_data wrappers.

        Enriches the info dict with income statement and balance sheet JSON.
        Returns (price_df, info_dict).
        """
        df = pd.DataFrame()
        info = {}
        try:
            # Use centralized wrapper for history to allow unified error handling / caching
            df = md.ticker_history(symbol, period=period, interval=interval)
            try:
                from tradinglib.utils import DataUtils
                DataUtils.normalize_index_to_tz_naive(df, tz='UTC')
            except Exception:
                pass
            if self.get_num_rows(df) > 0:
                tz_info = getattr(self, 'tz_info', 'Europe/Berlin')
                df.index = DataUtils.convert_utc_naive_to_tz(df.index, tz=tz_info)
                df.index = df.index.strftime(self.ftime_str)
                df.index = pd.to_datetime(df.index).strftime(self.ftime_str)
                df.index.name = 'Date'
        except Exception:
            pass

        try:
            # use centralized metadata wrappers to allow caching and consistent error handling
            info = md.ticker_info(symbol)
            financials = md.ticker_financials(symbol)
            balance_sheet = md.ticker_balance_sheet(symbol)
        except Exception:
            info = {}
            financials = pd.DataFrame()
            balance_sheet = pd.DataFrame()
        
        try:
            # Get income sheet data
            info['incomeSheet'] = financials.to_json(orient="split")
        except Exception:
            pass

        try:
            # Get balance sheet data
            info['balanceSheet'] = balance_sheet.to_json(orient="split")
        except Exception:
            pass

        return df, info


    def read_stock_list(self, excel_file='All_Assets.xlsx', db_path='database', db_name='yf_tickers.db', tbl_columns=['id', 'Ticker', 'Date', 'Invested', 'ISIN']):
        """Import the stock list from an Excel file into yf_tickers.db.

        Creates stocks, indices, and stock_indices tables if needed, then upserts
        each row. Returns a DataFrame from the file, or empty if the file doesn't exist.
        """
        
        db_name =  self.get_path(path = db_path, file_name=db_name)
    
        if os.path.isfile(excel_file):

            date = datetime.now().strftime(self.ftime_str)
            conn = open_db(db_name)
            cursor = conn.cursor()
            table_name = 'stocks'

            cursor.executescript(f"""
-- Tabelle für Ticker-Daten ohne Index-Zugehörigkeit
CREATE TABLE IF NOT EXISTS {table_name} (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    Ticker TEXT,
    Date TEXT,
    INVESTED REAL,
    ISIN TEXT
);

-- Tabelle für Indices
CREATE TABLE IF NOT EXISTS indices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE
);

-- Verbindungstabelle zwischen stocks und indices
CREATE TABLE IF NOT EXISTS stock_indices (
    stock_id INTEGER,
    index_id INTEGER,
    FOREIGN KEY(stock_id) REFERENCES stocks(id),
    FOREIGN KEY(index_id) REFERENCES indices(id)
);
""")
            
            df = pd.read_excel(excel_file, index_col=0, comment='#')
            for _, row in df.iterrows():
                ticker = row["symbol"]
                invested = row["invested"]
                isin = row["isin"]
                index_list = [i.strip() for i in str(row["indices"]).split(",") if i.strip()]

                # Check if stock entry already exists (z. B. per Ticker + Date)
                cursor.execute(f"""SELECT id FROM {table_name} WHERE Ticker = ?""", 
                               [ticker])
                result = cursor.fetchone()

                if result:
                    stock_id = result[0]
                    # Optional: update existing data
                    cursor.execute(f"""
                        UPDATE {table_name} SET INVESTED = ?, ISIN = ? WHERE id = ?
                    """, (invested, isin, stock_id))
                else:
                    # Create new entry
                    cursor.execute(f"""
                        INSERT INTO {table_name} (Ticker, Date, INVESTED, ISIN)
                        VALUES (?, ?, ?, ?)
                    """, (ticker, date, invested, isin))
                    stock_id = cursor.lastrowid

                # Handle indices
                for index_name in index_list:
                    # Ensure index
                    cursor.execute("INSERT OR IGNORE INTO indices (name) VALUES (?)", (index_name,))
                    cursor.execute("SELECT id FROM indices WHERE name = ?", (index_name,))
                    index_id = cursor.fetchone()[0]

                    # Check link, insert only if not already present
                    cursor.execute(f"""
                        SELECT 1 FROM stock_indices
                        WHERE stock_id = ? AND index_id = ?
                    """, (stock_id, index_id))
                    if not cursor.fetchone():
                        cursor.execute("""
                            INSERT INTO stock_indices (stock_id, index_id)
                            VALUES (?, ?)
                        """, (stock_id, index_id))

            conn.commit()

            if df.empty:        
                cursor.execute(f"SELECT * FROM {table_name}")
                rows = cursor.fetchall()
                conn.close()
    
                # Convert to a pandas DataFrame
                df = pd.DataFrame(rows, columns=tbl_columns)
            else:
                df = df.rename(columns={'symbol': 'Ticker'})

            return df
        else:
            return pd.DataFrame()


    def read_asset_data(self, ticker, db_path='database'):
        """Placeholder — joins asset_info with yf_tickers via ATTACH DATABASE (not yet implemented)."""
        db_assets = self.get_path(path=db_path, file_name='asset_info.db')
        db_info =  self.get_path(path = db_path, file_name='yf_tickers.db')
        
        conn = open_db(db_assets)

        # Attach second database
        conn.execute("ATTACH DATABASE 'db_info' AS db2;")

        # Execute SQL query to join the tables
        cursor = conn.cursor()
        cursor.execute('''
            SELECT c.customer_name, o.order_id
            FROM customers c
            JOIN db2.orders o ON c.customer_id = o.customer_id;
        ''')

        # Fetch and display results
        rows = cursor.fetchall()
        for row in rows:
            logger.debug("%s", row)

        # Close connection
        conn.close()            
        
    def export_to_excel(self, data, button_label='Export', file_name='data.xlsx', region=st):
        """Render a Streamlit download button that exports data as an Excel file."""
        df_xlsx = self.get_bin_excel_data(data) # portfolio.get_transaction_dataframe())
        region.download_button(label=button_label,
            data=df_xlsx,
            file_name= file_name,
            mime='application/octet-stream'
        )

    def get_bin_excel_data(self, data=pd.DataFrame(), tbl='results'):
        """Serialize data to an in-memory Excel BytesIO (delegates to DataUtils)."""
        return DataUtils.get_bin_excel_data(data, tbl=tbl)


# Small scale changes of a daily history (see StockDataSaver._stale_scale)
SMALL_SCALE_DAYS = 10         # days both series hold
SMALL_SCALE_MIN = 0.01        # smaller shifts are ignored
SMALL_SCALE_SPREAD = 0.002    # a day follows the shift when it is this close to the median ...
SMALL_SCALE_SHARE = 0.8       # ... and this share of the days has to


class StockDataSaver(TickerTools):

    def __init__(self, ticker, db_path='database', tz_ready=""):
        """Bind to the per-ticker SQLite database yf_<ticker>.db for OHLCV storage.

        The file is created by the first write, not here: opening it up front
        left a 4 KB file without tables behind for every ticker the provider
        did not serve (670 of them by 11/2026), and every reader of such a
        file then failed with "no such table: day_data".

        tz_ready: optional IANA timezone name (e.g. 'Europe/Berlin') to convert
        downloaded timestamps into. Leave empty to keep UTC.
        """
        self.ticker = ticker
        self.tz_ready = tz_ready
        self.db_path = db_path
        self.db_file = self.get_path(path=self.db_path, file_name=f"yf_{self.ticker}.db")
        self._conn = None
        self._cursor = None

    def _connect(self, create=False):
        """The connection to the price DB; None while the file is missing and create is False."""
        if self._conn is None and (create or os.path.exists(self.db_file)):
            self._conn = open_db(self.db_file)
            self._cursor = self._conn.cursor()
        return self._conn

    @property
    def conn(self):
        """Writable connection; creates the file if it does not exist yet."""
        return self._connect(create=True)

    @property
    def cursor(self):
        """Cursor of the writable connection; creates the file if it does not exist yet."""
        self._connect(create=True)
        return self._cursor

    def _parse_date(self, date_str):
        """Converts various date formats into a consistent datetime object."""
        for fmt in (self.ftime_str, "%Y-%m-%d"):
            try:
                return datetime.strptime(date_str, fmt).date()
            except ValueError:
                pass
        raise ValueError("Date not in supported format.")


    def fetch_data(self, interval: str = "1m", period: str = 'max'):
        """Download ticker history via the market_data wrapper (thin alias)."""
        # Use centralized wrapper instead of calling Ticker.history directly
        data = md.ticker_history(self.ticker, period=period, interval=interval)
        return data

    def fetch_data_dl(self, interval, period="max", force_remote=False):
        """Download OHLCV data from Yahoo Finance, clamped to yfinance's max lookback limits.

        Normalizes some interval aliases (30m→1h) and derives start_date from the
        maximum history Yahoo supports for each interval.
        """
        interval, start_date = self.download_window(interval, period)
        data = md.download(tickers=self.ticker, start=start_date, interval=interval, actions=False, progress=False, auto_adjust=False, prepost=True, force_remote=force_remote)
        return self.shape_download(data, self.ticker, tz_ready=self.tz_ready)

    @staticmethod
    def shape_download(data, ticker, tz_ready="", drop_foreign_rows=False):
        """Cut one ticker's OHLCV frame out of a provider download.

        drop_foreign_rows is for batch downloads: they return the union of all
        tickers' timestamps, so a ticker gets all-NaN rows on bars only the
        others had (other exchange, other trading days). The single-ticker
        path keeps its rows exactly as the provider sent them.
        """
        if not tz_ready == "":
            try:
                data.index = data.index.tz_convert(tz_ready)
            except Exception:
                pass
        data = data.xs(ticker, axis=1, level='Ticker')
        data = data.drop(columns=['Adj Close'], axis=1)
        if drop_foreign_rows:
            price_cols = [c for c in ('Open', 'High', 'Low', 'Close') if c in data.columns]
            if price_cols:
                data = data.dropna(subset=price_cols, how='all')
        return data

    def download_window(self, interval, period="max"):
        """(provider interval, start date 'YYYY-MM-DD') for an interval:period request.

        Shared by the single-ticker download and batch_download, so both ask
        the provider for exactly the same window.
        """
        interval = interval.lower()
        interval_length = {
            '30m': '1h',
            '60m': '1h',
            '2h': '1h'   
        }
        if interval in interval_length:        
            interval = interval_length[interval] 
        
        # Yahoo's hard lookback limits per interval — the clamp below never lets a
        # request reach further back than these.
        #
        # '1d' used to sit at -729 as well, which is the *intraday* limit: Yahoo
        # serves 60m/1h for roughly two years, but daily bars go back decades.
        # The clamp therefore capped every daily request at two years, silently.
        # Two effects: a newly added ticker could never gain more than two years
        # of daily history (while long-standing ones kept their decades from
        # earlier imports), and "1d:5y" quietly delivered 2y. Daily now shares
        # the 20-year window of the weekly/monthly series.
        period_length = {
            '1m':-6,
            '5m':-6,
            '15m':-59,
            '60m':-59,
            '1h':-729,
            '1d':-20*365,
            '1wk':-20*365,
            '1mo':-20*365
        }

        if period == 'max':        
            days = -6
            if interval in period_length:
                days = period_length[interval]
        else:
            (days, unt) = self.split_interval(period)
            # Calendar days, because the result becomes a calendar start date.
            # These used to be trading-day counts (wk=5, mo=21, y=252), which
            # were then subtracted as calendar days -- so every period came out
            # roughly 30 % short: "5y" reached back 1260 days (3.5 years) and
            # "2y" barely 1.4 years.
            units = {
                "d": 1,
                "wk": 7,
                "mo": 30,
                "y": 365,
            }
            days = -int(days * units[unt])
        if days < period_length[interval]:
            days = period_length[interval]

        date = datetime.now() #.strptime(date_str, self.ftime_str).date()
        start_date = (date + timedelta(days=days)).strftime("%Y-%m-%d")
        return interval, start_date

    def create_table(self, interval):
        """Create the OHLCV table for the given interval if it doesn't exist."""
        table_name = self.get_table_name(interval)
        self.cursor.execute(f"""
            CREATE TABLE IF NOT EXISTS {table_name} (
                Date TEXT PRIMARY KEY,
                Open REAL,
                High REAL,
                Low REAL,
                Close REAL,
                Volume INTEGER
            )
        """)

    def save_to_db(self, data, interval):
        """Persist a price DataFrame to the local SQLite database for this ticker."""
        table_name = self.get_table_name(interval)
        # Use utility bulk saver for better performance
        DataUtils.save_ohlc_to_sql(self.conn, table_name, data, date_format=self.ftime_str)

    def save_all_intervals(self, intervals=['1m','1h','1d','1wk','1mo'], periods=['7d','60d','max','max'], force_remote=False,
                           prefetched=None):
        """Downloads and saves OHLC data for all given intervals.

        prefetched: optional {interval: DataFrame} from batch_download. An
        interval found there is saved without a request of its own (and without
        the pause between requests); every other interval is downloaded here as
        before, so a ticker the batch missed falls back to the single path.

        Returns a list of intervals for which the download failed (empty list = all OK).
        """
        import logging
        _log = logging.getLogger(__name__)
        failed_intervals = []
        daily_requested = False   # wurde 1d (day_data) überhaupt angefragt?
        daily_stunted = False     # Yahoo lieferte für 1d nur ≤ 5 Zeilen
        daily_failed = False      # 1d download raised or came back empty

        for interval in intervals:
            _log.debug("Fetching data for interval: %s", interval)
            period = periods[intervals.index(interval)]
            try:
                is_daily = self.get_table_name(interval) == 'day_data'
            except Exception:
                is_daily = False
            if is_daily:
                daily_requested = True
            batched = (prefetched or {}).get(interval)
            try:
                if batched is not None:
                    data = batched
                else:
                    data = self.fetch_data_dl(interval, period=period, force_remote=force_remote)
                if data is None or (hasattr(data, 'empty') and data.empty):
                    _log.warning("No data for %s interval=%s (ticker unknown or delisted)", self.ticker, interval)
                    failed_intervals.append(interval)
                    if is_daily:
                        daily_failed = True
                else:
                    rescale = self._stale_scale(data) if is_daily else None
                    self.save_to_db(data, interval)
                    if rescale:
                        self._reload_full_history(rescale)
                    # Manche Yahoo-Symbole (z. B. Vola-Indizes wie ^VIXEQ) liefern
                    # auf Tagesbasis KEINE Historie, nur die letzte Kerze
                    # ("period must be one of: 1d, 5d") → ≤ 5 Zeilen = verkümmert.
                    if is_daily and len(data) <= 5:
                        daily_stunted = True
            except Exception:
                _log.warning("Download failed for %s interval=%s", self.ticker, interval)
                failed_intervals.append(interval)
                if is_daily:
                    daily_failed = True
            if batched is None:
                time.sleep(0.8)  # pause between single requests (rate limit)

        # Fallback: fehlende Tageshistorie aus den (längeren) Stundendaten
        # resampeln, statt sie dauerhaft leer zu lassen. Läuft NUR wenn 1d
        # angefragt und verkümmert war → normale Ticker bleiben unberührt.
        #
        # A failed 1d download (HTTP 429, timeout, empty answer) is NOT a
        # stunted symbol: it used to trigger this fallback too, and a single
        # rate-limited run then replaced years of provider daily bars with
        # hourly resamples. On failure the fallback only runs when day_data is
        # still (almost) empty, e.g. ^VIXEQ where period='max' raises.
        if daily_requested and daily_failed and not daily_stunted:
            daily_stunted = self._daily_row_count() < 20
        if daily_requested and daily_stunted:
            try:
                n = self._backfill_daily_from_hourly()
                if n:
                    _log.info("%s: Tageshistorie aus Stundendaten resampled (%d Kerzen) — Yahoo liefert kein 1d.", self.ticker, n)
                    if '1d' in failed_intervals:
                        failed_intervals.remove('1d')
            except Exception:
                _log.debug("daily-from-hourly backfill failed for %s", self.ticker, exc_info=True)

        return failed_intervals

    def _stale_scale(self, data):
        """Scale factor between the stored and the freshly downloaded daily closes, or None.

        After a split the provider delivers the whole history adjusted, but a
        download covers only its window (1mo, 2y): everything older stays on the
        old scale, and the series gets a seam at the window's start (GOSS: x80).
        Compared on the days both hold: a clean split ratio, or a small factor (spin-off,
        CMCSA 2026-01-05: 1.067) that is practically the same on every day.
        """
        conn = self._connect()
        if conn is None:
            return None                                    # nothing stored yet
        try:
            new = data['Close'].copy()
            new.index = pd.DatetimeIndex(pd.to_datetime(new.index)).tz_localize(None).normalize()
            old = pd.read_sql_query('SELECT Date, Close FROM day_data', conn)
        except Exception:
            return None
        if old.empty:
            return None
        old.index = pd.DatetimeIndex(pd.to_datetime(old['Date'], errors='coerce')).normalize()
        both = pd.concat([pd.to_numeric(new, errors='coerce').rename('n'),
                          pd.to_numeric(old['Close'], errors='coerce').groupby(level=0).last().rename('o')],
                         axis=1).dropna()
        both = both[(both['n'] > 0) & (both['o'] > 0)]
        if len(both) < 3:
            return None
        import math
        from tradinglib import sim_repair
        ratio = float((both['n'] / both['o']).median())
        if abs(math.log(ratio)) < math.log(sim_repair.STALE_FACTOR):
            # Single closes differ now and then (intraday values); a new scale moves them all alike.
            same = ((both['n'] / both['o'] / ratio - 1).abs() < SMALL_SCALE_SPREAD).mean()
            if (len(both) >= SMALL_SCALE_DAYS and abs(ratio - 1) >= SMALL_SCALE_MIN
                    and same >= SMALL_SCALE_SHARE):
                return round(ratio, 5)
            return None
        return sim_repair.clean_ratio(ratio)

    def _reload_full_history(self, factor) -> None:
        """Replace the daily and monthly history with the provider's full, adjusted one.

        Then the hourly/minute bars are aligned to the new daily scale. The
        simulation rows are repaired by the daily sim_repair job. Both only know
        factors from sim_repair.STALE_FACTOR up: after a small one (spin-off) the older
        intraday bars and simulation rows keep the old scale -- hence the warning.
        """
        import logging
        from tradinglib import sim_repair
        _log = logging.getLogger(__name__)
        small = 1 / sim_repair.STALE_FACTOR < factor < sim_repair.STALE_FACTOR
        _log.warning('%s: stored history off by x%g (%s) -- reloading the full history', self.ticker, factor,
                     'spin-off or similar; intraday bars and simulation rows stay on the old scale'
                     if small else 'split')
        for interval, table in (('1d', 'day_data'), ('1mo', 'month_data')):
            try:
                data = self.fetch_data_dl(interval, period='max', force_remote=True)
                if data is None or data.empty:
                    continue
                self.create_table(interval)
                first = pd.Timestamp(data.index.min()).strftime('%Y-%m-%d')
                self.cursor.execute(f'DELETE FROM {table} WHERE DATE(Date) >= ?', (first,))
                self.save_to_db(data, interval)
                self.conn.commit()
            except Exception:
                _log.warning('%s: full %s reload failed', self.ticker, interval, exc_info=True)
        try:
            sim_repair.align_price_tables(self.get_path(self.db_path, f'yf_{self.ticker}.db'), apply=True)
        except Exception:
            _log.warning('%s: aligning intraday bars failed', self.ticker, exc_info=True)

    def _daily_row_count(self) -> int:
        """Number of rows currently stored in day_data (0 if the table or file is missing)."""
        conn = self._connect()
        if conn is None:
            return 0
        try:
            return int(conn.execute("SELECT COUNT(*) FROM day_data").fetchone()[0])
        except Exception:
            return 0

    def _exchange_calendar(self) -> Tuple[str, bool]:
        """(exchange timezone, trades on weekends) for this ticker."""
        try:
            path = self.get_path(self.db_path, "asset_info.db")
        except Exception:
            path = ""
        return exchange_calendar(path, self.ticker)

    def _backfill_daily_from_hourly(self, min_rows: int = 20) -> int:
        """Fallback für Symbole ohne Yahoo-Tageshistorie: baut Tageskerzen aus
        ``h60_data`` (O=first/H=max/L=min/C=last/V=sum) und schreibt sie in
        ``day_data``. Nutzt die im DB akkumulierte Stundenhistorie (nicht nur
        den aktuellen Fetch). Gibt die Zahl der geschriebenen Tageskerzen
        zurück (0 = zu wenig Stundendaten / nichts).

        h60_data is stored UTC-naive. Bars are grouped by the EXCHANGE-LOCAL
        calendar day: grouping by UTC day put the US post-market bar stamped
        Sat 00:00 UTC (and the Sunday-evening open of futures/FX, the Monday
        open of the ASX) into a day of its own. Local weekend days are dropped
        unless the symbol trades on weekends.

        Only days missing from day_data are written -- a provider daily bar is
        never replaced by a resample, which would also pull in pre/post-market
        prints.
        """
        conn = self._connect()
        if conn is None:
            return 0                                       # no hourly bars stored
        try:
            h = pd.read_sql_query(
                "SELECT Date, Open, High, Low, Close, Volume FROM h60_data", conn)
        except Exception:
            return 0
        if h.empty or len(h) < min_rows:
            return 0
        h['Date'] = pd.to_datetime(h['Date'], errors='coerce')
        h = h.dropna(subset=['Date']).set_index('Date').sort_index()
        for c in ('Open', 'High', 'Low', 'Close', 'Volume'):
            h[c] = pd.to_numeric(h[c], errors='coerce')
        tz, weekends = self._exchange_calendar()
        h.index = h.index.tz_localize('UTC').tz_convert(tz).tz_localize(None)
        daily = h.resample('1D').agg(
            {'Open': 'first', 'High': 'max', 'Low': 'min',
             'Close': 'last', 'Volume': 'sum'}).dropna(subset=['Close'])
        if not weekends:
            daily = daily[daily.index.dayofweek < 5]
        try:
            existing = pd.read_sql_query("SELECT Date FROM day_data", self.conn)['Date']
        except Exception:
            existing = pd.Series(dtype=object)  # no day_data table yet
        existing = pd.to_datetime(existing, errors='coerce').dropna().dt.normalize()
        daily = daily[~daily.index.isin(existing)]
        if daily.empty:
            return 0
        daily.index.name = 'Date'
        self.save_to_db(daily, '1d')
        return len(daily)

    def get_data(self, interval):
        """Read all stored OHLCV rows for the given interval from SQLite."""
        table_name = self.get_table_name(interval)
        conn = self._connect()
        if conn is None:
            raise sqlite3.OperationalError(f"no such table: {table_name}")
        rows = conn.execute(f"SELECT * FROM {table_name}").fetchall()

        df = pd.DataFrame(rows, columns=['Date', 'Open', 'High', 'Low', 'Close', 'Volume'])
        df['Date'] = pd.to_datetime(df['Date'])  # convert to datetime
        return df

    def close_connection(self):
        """Close the SQLite connection for this ticker's database, if one was opened."""
        if self._conn is not None:
            self._conn.close()
            self._conn = self._cursor = None


def provider_supports_batch() -> bool:
    """True when the active data provider answers many tickers in one call (Yahoo).

    FMP and EODHD keep the single-ticker path with its pauses: their quotas
    count requests, and their download() is not built for ticker lists.
    """
    try:
        from tradinglib.providers import get_provider
        return get_provider().name == 'yahoo'
    except Exception:
        return False


def batch_download(tickers, interval, period="max", force_remote=True):
    """Download one interval for many tickers in a single provider call.

    Returns {ticker: frame} for every ticker that came back with rows, shaped
    exactly like StockDataSaver.fetch_data_dl (same window, same columns).
    Tickers missing from the answer (unknown, delisted, rate-limited) are left
    out; save_all_intervals then fetches them singly, as before.
    """
    tickers = list(dict.fromkeys(tickers))
    if not tickers:
        return {}
    planner = StockDataSaver.__new__(StockDataSaver)  # window math only, no DB
    provider_interval, start_date = planner.download_window(interval, period)
    data = md.download(tickers=tickers, start=start_date, interval=provider_interval,
                       actions=False, progress=False, auto_adjust=False, prepost=True,
                       force_remote=force_remote)
    if data is None or data.empty or not isinstance(data.columns, pd.MultiIndex):
        return {}
    present = set(data.columns.get_level_values(-1))
    result = {}
    for ticker in tickers:
        if ticker not in present:
            continue
        try:
            frame = StockDataSaver.shape_download(data, ticker, drop_foreign_rows=True)
        except Exception:
            logger.debug("batch_download: could not cut %s out of the answer", ticker, exc_info=True)
            continue
        if not frame.empty:
            result[ticker] = frame
    return result

