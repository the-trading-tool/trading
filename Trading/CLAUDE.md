# Trading App — Claude Context

Dieses Dokument ist die Übergabe zwischen Claude-Sessions.
Beim Start einer neuen Session: kurz lesen, dann loslegen.

---

## Projektübersicht

Streamlit-basierte lokale Trading-App (noch nicht produktiv).

**Einstiegspunkt:** `asset_analyzer.py` (Hauptapp), läuft via `streamlit run asset_analyzer.py`

**Kern-Module:**
| Datei | Zweck |
|---|---|
| `tradinglib/tools.py` | Basis-Utilities: `Tools`, `Db_tools` (SQLite-Wrapper), `St_tools`, `ExpressionEvaluator*`, `BuySellSignalGenerator` |
| `tradinglib/fetch_data.py` | Lokale OHLC-Daten aus SQLite laden + Yahoo-Finance-Fallback |
| `tradinglib/market_data.py` | Zentraler yfinance-Wrapper mit Caching und lokalem DB-Fallback |
| `tradinglib/providers/` | Austauschbare Marktdaten-Provider (`yahoo`/`fmp`/`eodhd`) hinter `get_provider()`; aktive Quelle = `_app:data_provider` in `config.db` |
| `tradinglib/ticker_tools.py` | Ticker-Daten, `OHLCQueryPlanner`, Yahoo-Download |
| `tradinglib/system_config.py` | App-Konfiguration via `config.db` (erbt von `Db_tools`) |
| `tradinglib/multi_transaction.py` | Portfolio-Transaktionslogik, Buy/Sell-Signale |
| `tradinglib/scheduler.py` | Job-Scheduler mit SQLite-Backend |
| `tradinglib/indicator/` | 36 technische Indikatoren (ewo, rsi, macd, …) |
| `tradinglib/utils.py` | `DataUtils`: Tabellennamen, OHLC-Save, Exchange-Rates |

**Hilfsskripte (CLI):**
- `get_asset_data.py` — Preisdaten von Yahoo holen und lokal speichern
- `get_asset_info.py` — Asset-Metadaten laden
- `asset_perf2.py` — Performance-Simulation
- `schedserver.py` — Scheduler als Daemon

**Datenbanken (alle lokal unter `./database/`):**
- `asset_info.db` — Ticker-Stammdaten
- `yf_<TICKER>.db` — OHLC-Preisdaten je Ticker (Tabellen: min_data, h60_data, day_data, week_data, month_data)
- `asset_simulation_.db` — Berechnete Performance-Werte (neue Namenskonvention mit `_`-Trenner; ältere Versionen nutzen noch die Namen ohne `_`). WAL-Modus aktiv → parallele Lese-/Schreibzugriffe ohne Lock-Konflikte. `asset_performance_.db` wird nicht mehr benötigt.
- `config.db` — App-Konfiguration (Key-Value)
- `scheduler.db` — Scheduler-Jobs

---

## Abgeschlossene PRs

| PR | Branch | Inhalt |
|---|---|---|
| #1 | `add-readme` | README.md + .gitignore erstellt |
| #2 | `fix/db-connection-safety` | `__enter__`/`__exit__` auf `Db_tools`; `try/finally` in `fetch_data.py`, `utils.py`; `with Db_tools` in `search.py`; parameterisierte Queries in `fetch_data.py` |
| #3 | `fix/code-quality` | SQL-Injection (f-String → `?` params) in `fetch_data.py`, `excel_executor.py`, `multi_transaction.py`; Cache-Begrenzung (512 Einträge) in `market_data.py`; alle `except:` → `except Exception:` in 60 Dateien |
| #4 | `feature/pine-export-and-portfolio-analysis` | Pine Script v5-Exporter (22 Templates, `pine_exporter.py`); Indikator-`params`-Schema (22 Klassen); ⚙-Config-Dialog in `system_config.py`; `MultiCheckboxSelector` lädt Config-Defaults; Markov-Regime-Indikator; Portfolio-Analyse-Tab auf "Own Transactions"-Seite |
| (WIP) | `refactor/indicator-naming` | Einheitliches `{prefix}_{name}`-Schema für alle ~30 Indikatoren; DB-Dateien auf `_`-Trenner umgestellt; pdict-Keys, buy/sell-Query-Defaults, pine_exporter, live_ticker, performance_details synchronisiert. `macd_signal` in pdict. `--backfill`-Fast-Mode in `asset_perf2.py`. SQLite WAL-Modus auf `asset_simulation_.db`; `asset_performance_.db` entfernt. Siehe Naming-Tabelle unten. |
| (WIP) | `feature/sector-rotation` | Sector Rotation Dashboard: `tradinglib/sector_rotation.py` (Backend: SectorRotation, RSC/CMF/OBV/RRG-Indikatoren, US+EU+EM-Universen, Industry-Drill-down); `tradinglib/sector_rotation_page.py` (6-Tab-UI: RRG Weekly, RRG Daily, Treemap, Sector Matrix, Industry Drill-down, Best of Sector); `tradinglib/sector_stocks.py` (DB-Query für Top-Stocks je Sektor + RSC vs ETF Anreicherung); Route in `asset_analyzer.py` via `?rotation=true` |

---

## Indikator-Spalten-Namenskonvention

Regel: `{indikator_prefix}_{semantischer_name}` in `snake_case`.
Gilt für: DataFrame-Spalten, pdict-Keys (= DB-Spalten), buy/sell-Queries.

### OHLC in `asset_simulation` (2026-07, Commit `ddde705`)

Roh-OHLC ist in `asset_simulation` als **`Open`/`High`/`Low`/`close`** verfügbar
(Ausnahme von der snake_case-Regel — großgeschrieben `Open/High/Low`).
→ In Buy/Sell-Queries direkt nutzbar, z. B. `(close > Open) & (High > sup_resistance)`.

> **⚠️ SQLite ist bei Spaltennamen case-INSENSITIV.** Das Großschreiben von `Open`
> verhindert **nicht** die Kollision mit `asset_info.open` — für SQLite sind `Open`
> und `open` derselbe Bezeichner. Sobald `asset_simulation` mit `asset_info` gejoint
> wird (z. B. All-Assets-Screener, `all_assets.py`), ist unqualifiziertes `Open`/`High`/
> `Low` in der `WHERE`-Klausel **mehrdeutig** → `ambiguous column name: Open`, die
> ganze Query crasht. Fix in `all_assets.py`: der JOIN exponiert per Subquery nur
> `ticker/longName/exchange` aus `asset_info`, damit `asset_info.open/dayHigh/dayLow`
> nicht im Scope sind. Bei neuen Joins mit `asset_info` dieselbe Vorsicht — entweder
> Spalten qualifizieren (`ap.Open`) oder den Join auf die gebrauchten Spalten narrowen.

- **Umbenannt:** `dayHigh → High`, `dayLow → Low` (in `asset_perf2.py` pdict +
  `score_df: col('Low')`; alle 9 `asset_simulation_*.db` per `ALTER TABLE RENAME COLUMN`).
- **Neu:** `Open` (pdict `safe_last(df,'Open')`; DB-Spalte per `ADD COLUMN`).
- **Kein** rohes `open` (lowercase) — das wäre ein Kollisionsname zu `asset_info.open`.
- Bestandsdaten via `python asset_perf2.py /backfill:ohlc /force` gefüllt
  (Map-Eintrag `'ohlc': ['Open','High','Low']`; liest lokale OHLCV, kein Yahoo).
  **Achtung Windows/Git-Bash:** `/force` wird von MSYS in einen Pfad gemangelt →
  `MSYS2_ARG_CONV_EXCL='*'` voranstellen oder über PowerShell laufen lassen.
- **Vintage-Hinweis:** Der Backfill lädt `Open/High/Low` frisch, `close` bleibt der
  alte Sim-Wert → bei Split-/Adjust-Tickern passt `close` ggf. nicht zu `O/H/L`
  (~0,2 % Zeilen). Heilt beim nächsten vollen `init`-Lauf (alle vier aus einem Fetch).

| Alte(r) Name(n) | Neuer Name | Indikator |
|---|---|---|
| `RelVol_Ratio`, `RelVol_Current`, `RelVol_Past`, `AdjVolume` | `relvol_ratio`, `relvol_current`, `relvol_past`, `relvol_adj_vol` | relvol |
| — | `relvol_direction` | relvol (neu) |
| `plus_di`, `minus_di`, `adx_plus_di`, `adx_minus_di` | `adx_plus`, `adx_minus` | adx |
| — | `adx_angle` | adx (neu) |
| — | `momentum_ema_angle` | stoch/indicator (neu) |
| — | `ema9_angle` | fetch_data (neu) |
| `stoch` (aus rsi.py), `rsi_momentum` | `momentum` | rsi |
| `stoch_ema` | `momentum_ema` | stoch/indicator |
| `MA20`, `MA50`, `MA100`, `MA200` | `sma20`, `sma50`, `sma100`, `sma200` | indicator.sma() |
| `dema_buy_signal`, `dema_sell_signal` | `dema_buy`, `dema_sell` | dema |
| `Resistance`, `Support` | `sup_resistance`, `sup_support` | sup |
| `ewoEma` | `ewo_ema` | ewo |
| `ema_ha_high`, `ema_ha_low`, `HA_Close`, `HA_Open` | `ha_ema_high`, `ha_ema_low`, `ha_close`, `ha_open` | heikin |
| `horcrux` | `hor_val` | hor |
| `ATR` (in bos.py) | `bos_atr` | bos |
| `ATR`, `BB_width`, `Phase`, `Signal`, `HighTF_Phase` (in mmm.py) | `mmm_atr`, `mmm_bb_width`, `mmm_phase`, `mmm_signal`, `mmm_htf_phase` | mmm |
| `Delta`, `CumDelta` (in cumd.py) | `cumd_delta`, `cumd_cum_delta` | cumd |
| `Delta`, `CumDelta`, `CumDelta_SMA` (in vol.py) | `vol_delta`, `vol_cum_delta`, `vol_cum_delta_sma` | vol |
| `Delta`, `CumDelta` (in mmm.py) | `mmm_delta`, `mmm_cum_delta` | mmm |
| `upperDon`, `lowerDon`, `midDon` | `don_upper`, `don_lower`, `don_mid` | don |
| `bbBbm{n}`, `bbBbh{n}`, `bbBbl{n}` | `bol_mid_{n}`, `bol_upper_{n}`, `bol_lower_{n}` | bol |
| `gan_R{i}`, `gan_S{i}` | `gan_r{i}`, `gan_s{i}` | gan |
| `Price Change`, `Buy Volume`, `Sell Volume`, etc. (oft.py) | `oft_price_change`, `oft_buy_vol`, `oft_sell_vol`, etc. | oft |

### pdict-Keys / DB-Spalten (asset_perf2.py → asset_simulation_*.db)

Bei den folgenden Bezeichnern war die DataFrame-Spalte bereits konsistent benannt
(`sup_resistance`/`sup_support`/`relvol_ratio`), aber das pdict (und damit die
persistierten Spalten in `asset_simulation_.db`, `asset_simulation_{year}.db`,
`asset_simulation_all.db`) verwendete abweichende, nicht-snake_case Namen.
Hier wurde **das pdict an die df-Konvention angepasst** (umgekehrte Richtung zur
Tabelle oben — Regel: bei Konflikt gewinnt der bereits etablierte df-/Indikator-Name,
sofern er der `{prefix}_{name}`-Konvention folgt; sonst gewinnt der pdict-Name).
Die Spalten in allen drei DB-Dateien wurden per `ALTER TABLE ... RENAME COLUMN`
migriert (Daten bleiben erhalten):

| Alter pdict-/DB-Name | Neuer Name | Quelle |
|---|---|---|
| `resistance` | `sup_resistance` | sup (Tagesbasis) |
| `wkResistance` | `sup_resistance_wk` | sup (Wochenbasis) |
| `moResistance` | `sup_resistance_mo` | sup (Monatsbasis) |
| `support` | `sup_support` | sup (Tagesbasis) |
| `wkSupport` | `sup_support_wk` | sup (Wochenbasis) |
| `moSupport` | `sup_support_mo` | sup (Monatsbasis) |
| `relVolRatio` | `relvol_ratio` | relvol (Tagesbasis) |
| `wkRelVolRatio` | `relvol_ratio_wk` | relvol (Wochenbasis) |
| `moRelVolRatio` | `relvol_ratio_mo` | relvol (Monatsbasis) |
| `atc_high` | `atc_top_high` | atc (df-Spalte + Backfill-Map waren schon korrekt) |
| `atc_low` | `atc_bot_low` | atc (df-Spalte + Backfill-Map waren schon korrekt) |

`atc`-Migration (2026-07-02): Der Hauptlauf schrieb `atc_high`/`atc_low`, während
`INDICATOR_BACKFILL_MAP`/`atc.py` schon `atc_top_high`/`atc_bot_low` verwendeten →
8 der 9 `asset_simulation_*.db` hatten **beide** Paare. Migration: bestehende
Backfill-Spalten `atc_top_high`/`atc_bot_low` gelöscht, dann `atc_high`/`atc_low`
per `RENAME COLUMN` an ihre Stelle (Hauptlauf-Datenspur bleibt kanonisch). Hinweis:
die beiden Spuren wichen inhaltlich ~92 % ab (Sim-vs-OHLC-Vintage). Der Backward-
Compat-Alias in `atc.py` (`self.df['atc_high']=atc_top_high` u. `atc_low`) bleibt
als reine Live-DF-Bequemlichkeit bestehen — er wird nicht mehr ins pdict/DB gelesen.

Hinweis: `relvol_ratio_wk`/`relvol_ratio_mo` stammen bereits architektonisch aus
`relvol.py` — `fetch_data.fetch_data()` instanziiert die `Relvol`-Klasse für jedes
Timeframe (1d/1wk/1mo) separat; `asset_perf2.py` liest lediglich den letzten Wert
der Spalte `relvol_ratio` aus `df_weekly`/`df_monthly` (analog zu `ewo_wk`/`ewo_mo`
aus `ewo.py`). Es war also keine zusätzliche Berechnung in `relvol.py` nötig,
sondern nur die Vereinheitlichung der pdict-Schlüssel.

Neu: `relvol_direction` (+ `_wk`/`_mo`) zeigt an, **ob** das Relativvolumen von
Käufen oder Verkäufen ausgelöst wurde: `+1` = Close>Open (kauf-getrieben),
`-1` = Close<Open (verkauf-getrieben), `0` = Doji. Deckt sich mit der Balkenfarbe
in `relvol.add_fig()`. In Formeln nutzbar wie `relvol_ratio > 1.5 & relvol_direction
> 0`. Verdrahtung identisch zu `relvol_ratio`: Spalte in `relvol.py`, pdict +
`INDICATOR_BACKFILL_MAP['relvol']` in `asset_perf2.py`; `_wk`/`_mo` kommen aus der
Pro-Timeframe-Instanziierung (kein TF-Backfill-Eintrag → nur beim vollen `init`,
nicht via `/backfill:relvol`). Neue DB-Spalten legen `bulk_upsert_dicts` bzw.
`_ensure_sim_columns` selbst an — kein manuelles `ALTER TABLE` nötig.

### Trend-Scores nach ewo.py / macd.py verlagert

Analog zu `adx_angle` (→ adx.py) wurden zwei weitere, bisher nur als Skalare in
`asset_perf2.py` (für `overallValueTrend`) berechnete Trend-Scores als echte
DataFrame-Spalten in die jeweiligen Indikator-Klassen verlagert. Dadurch stehen
sie jetzt auch live im Asset Viewer (z. B. in buy/sell-Queries) zur Verfügung,
und die wk/mo-Varianten ergeben sich automatisch aus der Pro-Timeframe-
Instanziierung in `fetch_data.fetch_data()` (wie bei `ewo`/`relvol_ratio`):

| Alter pdict-Name (Skalar via Helper) | Neue Spalte (Indikator) | Neuer pdict-Name |
|---|---|---|
| `ewoDayTrend` (`trend(df)`) | `ewo_trend` (ewo.py) | `ewo_trend_day` |
| `ewoWeekTrend` (`trend(df_weekly)`) | `ewo_trend` (ewo.py, Wochen-DF) | `ewo_trend_wk` |
| `ewoMonthTrend` (`trend(df_monthly)`) | `ewo_trend` (ewo.py, Monats-DF) | `ewo_trend_mo` |
| `macdTrend` (`macd_trend(df)`) | `macd_trend` (macd.py) | `macd_trend` |
| `wkMacdTrend` (`macd_trend(df_weekly)`) | `macd_trend` (macd.py, Wochen-DF) | `macd_trend_wk` |
| `moMacdTrend` (`macd_trend(df_monthly)`) | `macd_trend` (macd.py, Monats-DF) | `macd_trend_mo` |
| `wkEwo` | `ewo` (ewo.py, Wochen-DF) | `ewo_wk` |
| `moEwo` | `ewo` (ewo.py, Monats-DF) | `ewo_mo` |

- `ewo.py`: neue Spalte `ewo_trend = np.where(ewo.diff() > 0, 1, -1)` (Richtung
  ggü. Vortag, ersetzt die alte `trend(df, id='ewo')`-Helperfunktion 1:1).
- `macd.py`: neue Spalte `macd_trend = (±0.5 je nach Richtung von macd_diff) +
  (±0.5 je nachdem ob macd > macd_signal)`, Wertebereich -1..+1 (ersetzt die alte
  `macd_trend(df)`-Helperfunktion 1:1).
- Die alten Modulfunktionen `trend()` und `macd_trend()` in `asset_perf2.py`
  wurden entfernt; `fill_pdict` liest die Werte jetzt per
  `DataUtils.safe_last(df[_weekly/_monthly], 'ewo_trend'/'macd_trend', ...)`.
- Auch die Spalten in `asset_simulation_.db`, `asset_simulation_{year}.db`,
  `asset_simulation_all.db` wurden per `ALTER TABLE ... RENAME COLUMN` migriert.

**DB-Dateinamen** (ab Branch `refactor/indicator-naming`):
- `asset_performance.db` → `asset_performance_.db`
- `asset_simulation.db` → `asset_simulation_.db`
- `asset_simulation{year}.db` → `asset_simulation_{year}.db`
- `asset_simulationall.db` → `asset_simulation_all.db`

---

## Bekannte Probleme & Backlog

### Prio 1 — Sicherheit (vor Produktiv-Einsatz zwingend)

**A) `eval()` auf Benutzereingaben (Code-Injection-Risiko)**

Wer die Config-DB schreiben kann (z.B. über den SQLite-Editor in der App), kann
beliebigen Python-Code ausführen.

| Datei | Zeile | Problem |
|---|---|---|
| `asset_analyzer.py` | 336 | `tickers = eval(ti)` |
| `banner_page.py` | 43 | `eval(sys_conf.get_value('multi_transactions', …))` |
| `multi_transaction.py` | 404, 504, 508 | `eval()` auf Buy/Sell-Bedingungen aus Config-DB |
| `system_config.py` | 119, 132, 158 | `eval()` auf Overlay/Oszillator-Werte aus DB |
| `indicator/indicator.py` | 123, 130 | `eval()` auf transformierte Ausdrücke |
| `tools.py` (BuySellSignalGenerator) | 718, 760, 768 | Fallback-`eval()` auf rohe Sell-Conditions |

**Fix-Ansatz:** Config-Werte als JSON speichern (`json.loads` statt `eval`). Der
`ExpressionEvaluatorNew.validate_and_transform()` ist bereits vorhanden — kein
Fallback auf bare `eval()` mehr verwenden.

**B) `pd.json.loads` existiert nicht (`fetch_data.py:113`)**
```python
# Falsch — pd hat kein json-Modul:
df[col] = df[col].apply(pd.json.loads)
# Richtig:
df[col] = df[col].apply(json.loads)
```
Fehler wird durch `except Exception: pass` verschluckt → JSON-Spalten in
`asset_info` werden **nie deserialisiert** (stilles Datenproblem).

---

### Prio 2 — Stabilität (kurzfristig)

**C) sqlite3-Verbindungen ohne garantiertes `.close()` bei Exceptions**

Viele Klassen öffnen Connections in `__init__` ohne `try/finally`:
- `asset_simulator.py:417` — `self.ticker_conn`, `self.info_conn`
- `market_map.py:28,55` — `self.ticker_conn`, `self.info_conn`
- `performance_details.py:69,95,211` — `self.ticker_conn`, `self.info_conn`
- `ticker_tools.py:315,411` — lokale `conn` ohne `try/finally`
- `live_ticker.py:89,106,208,234,245` — alle ohne `try/finally`
- `search.py:31,212` — ohne `try/finally`
- `sqlite_editor.py:31,53,70,95` — ohne `try/finally`

**Fix:** `with sqlite3.connect(...) as conn:` oder `try/finally: conn.close()`

**D) `DataUtils._xrate_cache` ist unbegrenzt**

Klasssen-Variable in `utils.py` wächst endlos in langen Sessions.
**Fix:** `_put_cache()` aus `market_data.py` wiederverwenden, max. 256 Einträge.

**E) Strftime-Tippfehler in `pushover_notifier.py:27`**
```python
# %M = Minuten (falsch), %m = Monat (richtig):
now = datetime.now().strftime("%Y-%M-%d 00:00:00")
```
`now` wird danach nicht verwendet (toter Code), aber der Tippfehler zeigt
ein Muster, das auch an echten Stellen auftreten könnte.

---

### Prio 3 — Code-Qualität (mittelfristig)

**F) 131 `print()`-Statements** — sollten durch `logger.debug/info/warning` ersetzt
werden. Structured Logging ist in ~15 Dateien bereits vorhanden.

**G) 134x `pandas inplace=True`** — in Pandas 2.0+ deprecated, wird irgendwann
entfernt. Migration: `df = df.sort_values(...)` statt `df.sort_values(inplace=True)`

**H) Zwei parallele `ExpressionEvaluator`-Klassen in `tools.py`**

`ExpressionEvaluator` (alt) und `ExpressionEvaluatorNew` (neu) koexistieren.
`BuySellSignalGenerator` probiert zuerst den neuen, fällt auf den alten zurück —
inkonsistentes Verhalten je nach Expression.
**Fix:** Alten Evaluator entfernen, sobald der neue alle Fälle abdeckt.

**J) Stale `.tmp.*`-Dateien** in `tradinglib/` bereinigen:
```
tradinglib/market_data.py.tmp.19064.*
tradinglib/multi_transaction.py.tmp.19064.*
tradinglib/tools.py.tmp.19064.*
tradinglib/search.py.tmp.19064.*
```

---

### Prio 4 — Architektur (langfristig)

**K) `tools.py` ist ein God Object** — enthält Utilities, SQLite-Wrapper,
Streamlit-Helpers, zwei Evaluatoren und einen Signal-Generator. Schwer testbar.
Aufteilen in: `db_tools.py`, `st_tools.py`, `expression_eval.py`.

**L) Keine `st.session_state` für DB-Verbindungen** — Klassen wie `AssetSimulator`,
`MarketMap`, `PerformanceDetails` öffnen Connections in `__init__`. Bei jedem
Streamlit-Rerun wird eine neue Instanz gebaut → Connection-Leak.
**Fix:** Instanzen in `st.session_state` cachen.

**M) Testabdeckung noch dünn** — erste Tests existieren unter `tests/`
(`pytest tests/ -q`, pytest 9.x im venv):
- `tests/test_signal_mask.py` — BuySellSignalGenerator / Multi-Strategies-Masking
- `tests/test_index_normalization.py` — DatetimeIndex-Sort/Dedup (ensure_datetime_index, Bsz)

Für eine App, die Handelsentscheidungen trifft, bleibt die Abdeckung das größte
Stabilitätsrisiko. Nächste sinnvolle Ziele: `fetch_data.load_price_data`
(Lade-Pipeline) und `tools.py` (Evaluator/Db_tools).

**N) `Scheduler` nicht thread-safe genug** — `check_same_thread=False` mit nur
einem `Lock`, aber `load_schedule_from_db` und `save_schedule_to_db` sind nicht
beide unter dem Lock geschützt.

---

## asset_perf2.py — Fast-Mode (backfill)

Nach einem `init`-Lauf können fehlende Indikator-Spalten ohne Neuberechnung befüllt werden:

```bash
# 1. Fehlende Spalten aus lokaler OHLCV auffüllen (kein Internet):
python asset_perf2.py /backfill:heikin,markov,macd
python asset_perf2.py /backfill:heikin,markov,macd /year:2024
python asset_perf2.py /backfill:heikin,markov,macd /all

# Bekannte Indikatoren für --backfill (siehe INDICATOR_BACKFILL_MAP):
#   heikin  → ha_close, ha_open, ha_ema_high, ha_ema_low
#   markov  → markov_regime
#   macd    → macd, macd_diff, macd_signal, macd_trend
#   rsi     → rsi, rsi_ema, momentum
#   ewo     → ewo, ewo_ema, ewo_diff, ewo_angle, ewo_trend
#   adx     → adx, adx_plus, adx_minus, adx_angle
#   dema    → dema_ema_fast, dema_ema_slow, dema_buy, dema_sell
#   hor     → hor_val, hor_threshold
#   sup     → sup_support, sup_resistance
#   relvol  → relvol_ratio
#   atc     → atc_top_high, atc_bot_low
```

**Hinweis:** `macd_signal` ist in allen 8 `asset_simulation_*.db` via `ALTER TABLE ADD COLUMN` ergänzt (Wert=0).
Nach `--backfill macd` werden echte Werte eingetragen.

---

## Coding-Konventionen (bisher beobachtet)

- SQLite-Zugriff idealerweise über `Db_tools` (aus `tools.py`) — direkte
  `sqlite3.connect()`-Calls sind Legacy und sollten schrittweise ersetzt werden
- Parameterisierte Queries: immer `?`-Platzhalter + `params=(value,)` — kein f-String
  mit Benutzerwerten
- Exception-Handling: `except Exception:` (nie bare `except:`) — spezifische Typen
  wo bekannt (`ValueError`, `TypeError`, `IndexError`, `KeyError`, `AttributeError`)
- Cache-Dicts: mit `_put_cache(cache, key, value)` aus `market_data.py` befüllen,
  max. 512 Einträge
- Logging: `logger = logging.getLogger(__name__)` pro Modul, kein `print()` in Prod-Code

---

## Git-Workflow

```bash
# Neues Feature:
git checkout -b feature/mein-feature
# ...
gh pr create --title "feat: ..." --body "..."

# Bugfix:
git checkout -b fix/mein-fix
```

GitHub-Repo: https://github.com/the-trading-tool/trading

---

## Neu in dieser Session (2026-06-01)

### Umgebungen
- **Dev/Test:** `C:\Users\kurtl\Claude\Trading` und `C:\Users\kurtl\trading.cloogidoo.com.V2`
- **Produktion:** `C:\Users\kurtl\trading.cloogidoo.com` — **NICHT anfassen**
- Nach jeder Änderung in `Claude\Trading` die geänderten Dateien nach `trading.cloogidoo.com.V2` kopieren
- Korrekte pip-Installation: immer `.venv\Scripts\python.exe -m pip install ...` (nicht `.venv\Scripts\pip.exe`)
- Datenbank-Pfad wird via `TradingDB`-Env-Var überschrieben; Produktions-DBs liegen in `C:\Users\kurtl\Development\database\`

### KI-Integration (`tradinglib/ai_client.py`, `tradinglib/banner_ai.py`, `tradinglib/gemini_api.py`)

**`ai_client.py`** — Unified AI Client mit Provider-Fallback:
- `AiClient(provider='auto'|'groq'|'gemini'|'ollama')` — Provider-Auswahl via `config.db` key `ai_provider`
- Fallback-Reihenfolge: Groq → Gemini → Ollama
- `GeminiRateLimitError` = Alias auf `AiRateLimitError` (Rückwärtskompatibilität)
- Groq-Modelle: `llama-3.3-70b-versatile` → `llama-3.1-8b-instant` → `gemma2-9b-it`
- Gemini-Modelle: `gemini-2.0-flash-lite` → `gemini-2.5-flash-lite` → `gemini-2.5-flash` → `gemini-2.0-flash`
- Ollama: lokale Instanz unter `http://localhost:11434`, Modell aus ksp-Entry `ollama`
- KSP-Keys: `gapi` (Gemini), `groq` (Groq), `ollama` (URL+Modell)
- Installed in both venvs: `groq>=1.4.0`, `google-genai>=2.7.0`

**`banner_ai.py`** — Auto-Analyse des letzten Trade-Signals:
- `BannerAiGenerator.run(force=False)` — liest `trades{year}.db` → Top-Asset → Simulation → Gemini/Groq-Analyse → `banner_notes.db`
- `BannerAiGenerator.build_debug_info()` — sammelt alle Daten ohne API-Call (für Debug-Ansicht in Admin)
- Datenquellen: `trades{year}.db` (letzter Kauf), `asset_simulation_all.db` (85 Spalten), `asset_info.db`, `yf_<ticker>.db`
- Upsert in `banner_notes.db`: alte Einträge für denselben Ticker werden gelöscht
- `buyDate`-Spalte wird via `ALTER TABLE ADD COLUMN` nachgerüstet falls sie fehlt

**`gemini_api.py`** — Backward-Compat-Wrapper um `ai_client.AiClient`

**Admin-UI (`admin.py`):**
- Banner Note Expander: Provider-Dropdown, Debug-Checkbox, Analyse-Button
- Debug-Ergebnis wird in `st.session_state['_bn_dbg']` gespeichert (überlebt Reruns)
- `from tradinglib import system_config as sysconf` ist als Import vorhanden (wurde in dieser Session ergänzt)

### Banner Page (`tradinglib/banner_page.py`, `locales/en.json`, `locales/de.json`)

**Struktur:**
1. 🌐 Sprachauswahl (Deutsch als Default, gespeichert in `config.db` key `language`)
2. 4 Metriken: Startkapital · Portfoliowert · Performance · Max. Positionen
3. Strategien-Label + Indizes-Label (korrekte Terminologie)
4. Expander "Wie die Strategie funktioniert" mit Detail-Tabelle
5. KI Trading-Tipp aus `banner_notes.db`
6. Trades-Tabelle + Cumulative-Gain-Chart
7. **Strategie-Performance-Analyse** (Kennzahlen je Strategie aus `trades{year}.db`)
8. **Disclaimer-Expander** (zugeklappt)

**Terminologie (wichtig!):**
- Äußere `multi_transactions`-Keys = **Strategie-Namen** (z.B. "Value Trend Strategy")
- Innere Keys = **Index-Namen** (z.B. "SPX", "GDAXI")
- `num_assets`-Gesamtmenge = Summe der **Maxima** pro Index über alle Strategien
  (Wenn Strategy1/SPX=3 und Strategy2/SPX=4 → 4 wird addiert, nicht 3+4)

**Strategie-Kennzahlen (`_render_strategy_analysis`):**
- Offene Positionen, Profit-Faktor, Trefferquote, Ø Gewinn/Trade, Realisierter Gewinn
- Längste Gewinn-/Verlustserie
- Beste/Schlechteste Trades als 2-Spalten-DataFrame (3M + 1J)
- Der frühere automatische `⚠️ Geopolitik-Hinweis` für Strategien mit "value trend" im
  Namen wurde 2026-09-05 entfernt (Locale-Key `banner.hint_global_tensions` gelöscht) —
  die Strategie lieferte über alle Jahre die besten Ergebnisse, der pauschale Warnhinweis
  passte nicht dazu. Der allgemeine Disclaimer-Expander bleibt.

**Strategien sind 2019–heute getestet, auch 2020 positiv:**
- Support/Resistance Strategy: PF 16.77, Win-Rate 75% (84 Trades)
- Value Trend Strategy: PF 3.02, Win-Rate 50.6% (233 Trades)

### Nächste Session — Priorisierte Optimierungen

**Prio 1 — Pushover-Alert bei neuem Buy-Signal** ✅ implementiert
- **`tradinglib/signal_notifier.py`** — zentrales Notifier-Modul (kein Streamlit-/MTP-Overhead):
  - Liest Buys/Sells direkt aus `trades{year}.db`
  - Buy: `stop_loss`/`take_profit` aus `asset_simulation_all.db` + KI-Text aus `banner_notes.db`
  - Sell: `gainPct`/`gain` direkt aus trades-DB
  - Deduplication via `pushover_notifier.json` — kein Doppelversand
  - CLI: `python -m tradinglib.signal_notifier [/force] [/date:YYYY-MM-DD] [/user:admin]`
- **`tradinglib/premium/multi_transaction.py` `run_notifier()`** → dünner Wrapper auf `signal_notifier.run()`
- **`tradinglib/pushover_notifier.py`**: `%M`-Bug gefixt, alle `print()` → `logger`
- `asset_perf2.py` ruft weiterhin `mt.run_notifier()` auf — keine Änderung nötig
- **Hinweis:** `tradinglib/multi_transaction.py` in V2 ist eine Leiche (Datei nach `premium/` verschoben)

**Prio 2 — Portfolio-Overlap-Check** ✅ implementiert (auf Banner Page + Multi Strategies)
**Prio 3 — Monatliche Performance-Heatmap** ✅ implementiert (auf Banner Page + Multi Strategies + Strategy Finder)

### Shared Backtest Widgets (`tradinglib/backtest_widgets.py`)
Zentrales Modul — alle Widgets einmalig implementiert, von allen 3 Seiten importiert:
- `render_monthly_heatmap(df, region, system_currency)` — RdYlGn Heatmap Monat×Jahr
- `render_strategy_analysis(df, region, system_currency)` — KPI-Block je Strategy (Banner + Multi)
- `render_portfolio_overlap(df, region)` — WARNING bei Doppelpositionen (Banner + Multi)
- `render_compact_analysis(df, region, system_currency)` — KPIs ohne Strategy-Gruppierung (Strategy Finder)

Einstiegspunkte:
- `banner_page.py` — delegiert via `_render_*`-Wrapper-Methoden
- `premium/multi_transaction.py` — Block nach Cumulative-Gain-Chart (vor `buy_gain = float(...)`)
- `premium/asset_simulator.py` — Block nach `total_gain_expander`, vor Parity-Render

### In dieser Session erledigt (2026-06-02)

**DB-Optimierungen:**
- `open_db()` in `tools.py` — zentraler SQLite-Wrapper mit WAL, synchronous=NORMAL, mmap, cache (64 MB)
- Alle ~64 raw `sqlite3.connect()`-Calls auf `open_db()` migriert (22 Dateien)
- `@st.cache_resource` für `market_map.py` + `performance_details.py` — Connection-Reuse über Reruns
  - **Wichtig:** `check_same_thread=False` nötig, da Connection thread-übergreifend genutzt wird
- `Scheduler`: `Lock()` → `RLock()`, `load_schedule_from_db` + `save_schedule_to_db` unter Lock

**Code-Qualität:**
- `eval()` → `ast.literal_eval()` in allen Config-DB-Lese-Stellen (banner_page, banner_ai, multi_select, system_config, asset_analyzer)
- `pd.json.loads` → `json.loads` in fetch_data.py
- `print()` → `logger.*` in 47 Dateien (84 → 8 intentionale Print-Calls)
- `inplace=True` → `df = df.method()` in 109 → 0 aktiven Stellen
- `ExpressionEvaluatorNew` → `ExpressionEvaluator` (alte Klasse gelöscht)
- `PortfolioAnalysis1.py` gelöscht, 133 `.tmp.*`-Dateien gelöscht
- `_xrate_cache` bounded auf 256 Einträge
- `duckdb>=1.0.0`, `scipy>=1.11.0`, `tqdm>=4.0.0` in `requirements.txt`

**DuckDB-Integration:**
- `duckdb` installiert in beiden venvs (V2 + Claude\Trading)
- `_duckdb_fetch_years()` in `performance_details.py` — analytische Multi-Jahr-Engine
  - `latest_only=True` für Performance-Seite (1 Zeile/Ticker)
  - `latest_only=False` für Simulation (alle Zeilen = Zeitreihe)
- **Wichtig:** nach duckdb-Installation Streamlit neu starten (Import-Cache!)
- Datenbank-Namenskonvention: `asset_simulation_.db` = aktuelles Jahr (kein Suffix!), `asset_simulation_2025.db` = 2025

**Strategy Finder — Multi-Jahr:**
- `selectbox` → `multiselect` für Jahresauswahl in `asset_simulator.py`
- `📅 Stand per` Datumspicker für historische Snapshots (Backtesting)
- Multi-Jahr-Loop via SQLite: für jedes Jahr `fetch_combined_data_with_attach()` + `pd.concat()` + `drop_duplicates()`
- DuckDB als optionale Beschleunigung (kein Hard-Requirement)

**Performance-Seite:**
- `selectbox` → `multiselect` in `performance_details.py`
- DuckDB-Cache via `@st.cache_data(ttl=300)`
- Thread-Bug behoben: `check_same_thread=False` in `_cached_ticker_conn` + `_cached_info_conn`

**Backlog-Status (alle Prio 1-3 erledigt):**
- ✅ 1-A: eval() → ast.literal_eval
- ✅ 1-B: pd.json.loads fix
- ✅ 2-C: sqlite3 Connections via open_db
- ✅ 2-D: _xrate_cache bounded
- ✅ 2-E: strftime Bug (war schon gefixt)
- ✅ 3-F: print() → logger
- ✅ 3-G: inplace=True
- ✅ 3-H: ExpressionEvaluator konsolidiert
- ✅ 3-I: PortfolioAnalysis1.py gelöscht
- ✅ 3-J: .tmp-Dateien gelöscht
- ✅ 4-N: Scheduler thread-safe (RLock)
- ⬜ 4-K: tools.py God Object (große Refaktorierung)
- ⬜ 4-M: Keine Tests

---

## Neu in dieser Session (2026-06-13) — Ticker-Auswahl & paralleler Download

### `^`-Konvention für die Index-Auswahl (wichtig!)
In der `indices`-Tabelle (`yf_tickers.db`) beginnen **echte Börsen-Indizes
ausnahmslos mit `^`** (`^GDAXI`, `^MDAXI`, `^SPX`, `^N225`, … — 16 Stück).
Alles ohne `^` sind **Kategorie-Gruppen**: `INDEX`, `COMMODITIES`, `METALS`,
`CURRENCIES`, `CRYPTO` und neu `ETP` (3376 Mitglieder).

`/index_member` (get_asset_data.py) bzw. der Default-Lauf (asset_perf2.py)
filtern die Gruppenliste jetzt hart auf den `^`-Präfix:
```python
filtered = [name for name in filtered if name.startswith('^')]
```
→ robuster als die `NON_STOCK_GROUPS`-Blockliste: jede künftige Nicht-Index-Gruppe
ist automatisch ausgeschlossen, ohne Listenpflege. **`NON_STOCK_GROUPS` wurde
bewusst NICHT um ETP erweitert** — die Konstante hat zwei gegensätzliche
Verwendungen (Blockliste in `/index_member`, Auswahlliste in `/index`/`index_only`);
ETP dort einzutragen hätte 3376 ETPs in den `/index`-Pfad und die Sim gezogen.

### `/group:NAME` jetzt auch in asset_perf2.py
`asset_perf2.py` wertet `args.get('group')` jetzt aus (Parsing war in `cli.py`
längst vorhanden). Damit volle Parität mit get_asset_data.py:
- Default / `/index_member` → nur `^`-Indizes (998 Ticker)
- `/group:ETP` → ETPs (3376) im **eigenen Lauf** (so gewollt)
- `/group:CURRENCIES` → die 4 `=X`-FX-Paare
- `/inverse` → die **3650** Ticker ohne jede Gruppe (Einzeltitel wie BABA, AMC) —
  NICHT redundant zu `/group`, „keine Gruppe" ist kein Gruppenname → bleibt erhalten
- `/index:NAME` (asset_perf2) wertet jetzt **nur** den genannten Index aus; das alte
  pauschale `OR i.name IN (NON_STOCK_GROUPS)` war ein Relikt aus der Zeit vor `/group`
  und wurde entfernt.

Aus `get_asset_data.py` `/index_member` zusätzlich das `OR s.Ticker LIKE "%=X"`
entfernt (FX-Paare hängen alle an `CURRENCIES` → über `/group:CURRENCIES` erreichbar).

### Paralleler Download in get_asset_data.py (`/worker:N`)
Download-Schleife auf `ThreadPoolExecutor` umgestellt; `/worker:N` (Default 1).
yfinance ist **nicht threadsafe** (modul-globales `yfinance.shared._DFS`) → ein
`threading.Lock` serialisiert `yf.download` in `yahoo_provider.py` und im Fallback
von `market_data.py`. Empfehlung 2–4 Worker (Yahoo HTTP 429). asset_perf2.py nutzt
weiterhin `ProcessPoolExecutor` (CPU-lastig), get_asset_data ThreadPool (I/O).

Commits: `8137c55` (parallel download), `26e12fb` (get_asset_data ^-Filter),
`0d3c0ca` (asset_perf2 ^-Filter + /group). HELP-Seiten `get_asset_data.html` /
`asset_perf2.html` entsprechend aktualisiert.

### Daten-Pipeline: wann werden importierte Assets in der App sichtbar?
Drei DBs, drei Stufen — wichtig zu verstehen, warum ein frisch importierter Markt
(z.B. ETP) zwar im „Select by market" steht, aber „No options to select" bei den
Firmen zeigt:
1. **`get_asset_data.py`** (Excel-Default oder `/group`) → `yf_tickers.db`
   (stocks/indices/stock_indices) + `yf_<TICKER>.db` (OHLCV).
   → Der **Markt** erscheint sofort (`MarketSearch.get_index_list()` liest
   `SELECT name FROM indices`).
2. **`get_asset_info.py`** → `asset_info.db` (Stammdaten).
   → Erst jetzt füllt sich der **„Select company"-Dropdown** und die Volltextsuche.
   Grund: `make_query(q=7)` nutzt `INNER JOIN info_db.asset_info ON yt.Ticker =
   ai.ticker` ([make_query.py](tradinglib/make_query.py)) — ohne asset_info-Zeile
   kein Dropdown-Eintrag. q=7 joint NICHT auf asset_simulation, d.h. asset_perf2
   muss dafür noch nicht gelaufen sein.
3. **`asset_perf2.py`** → `asset_simulation_.db` (Scores/Signale).
   → Chart-Overlays, Buy/Sell, Kennzahlen-Panel.

**Volltextsuche** (`FullTextSearch`, search.py) liest `asset_info_fts` (FTS5 aus
`asset_info`). `create_fts_table()` befüllt nur, wenn leer. `get_asset_info.py`
baut die FTS-Tabelle am Ende automatisch neu auf (`rebuild_fts_table()`, direktes
SQL, kein Streamlit-Import) → neue Ticker sind sofort volltextsuchbar. Admin-Button
„Update index" (`update_fts_table()`) bleibt als Fallback.

### get_asset_info.py: `/group:NAME` + `/worker:N` ergänzt
Vorher las get_asset_info immer die volle Liste (~8000 Ticker). Jetzt:
- `/group:ETP` → nur Mitglieder dieser Gruppe(n) (via `build_ticker_list(group)`,
  Query mit `UPPER(i.name) IN (...)`) — gezieltes Nachladen statt alles.
- `/worker:N` → parallele Info-Downloads (ThreadPool). `.info/.financials/
  .balance_sheet` sind pro Ticker eigene Requests → threadsicher, **kein** Lock
  nötig (anders als `yf.download`). row_maps werden im Main-Thread per
  `as_completed` eingesammelt, einmal `bulk_upsert_dicts` am Ende.
- Schleifenkörper in `fetch_info_for(ticker)` ausgelagert; Flush sauber in
  `__main__` (vorher Modul-Ebene). HELP `get_asset_info.html` / `get_asset_data.html`
  um Pipeline-Tabelle erweitert.
- **FTS-Auto-Rebuild:** `rebuild_fts_table(conn, 'asset_info')` baut am Ende die
  `asset_info_fts`-Suchtabelle neu (DROP/CREATE fts5(ticker, longName)/INSERT) →
  neue Ticker sofort volltextsuchbar, kein Admin-„Update index" mehr nötig. Struktur
  identisch zu search.py, damit die App die Tabelle übernimmt. In try/except, damit
  ein Rebuild-Fehler den bereits committeten Upsert nicht gefährdet.

### Fix: `/add_current` in asset_perf2 war wirkungslos
Im `ProcessPoolExecutor`-Aufruf war das 3. Positionsargument (`add_current`) hart
auf `False` verdrahtet → die geparste `/add_current`-Option erreichte
`process_symbol` nie (aktuelle, noch nicht geschlossene Tageskerze wurde nie
ergänzt). Jetzt wird die Variable durchgereicht.

### ✅ cli.parse_args-Lowercasing-Bug gefixt
`cli.parse_args` schrieb `pref = (argv[i][1:]).lower()` über das **ganze** Argument
klein, also auch den Wert nach `:` → case-sensitive Werte gingen verloren
(`/index:^SPX` → `^spx` matchte `^SPX` nicht; `/select:… "%.MC"` → `%.mc`).
**Fix (commit s.u.):** erst auf `:` splitten, dann nur den Key (`pref`) lowercasen,
den Wert (`suf`) im Original belassen. Case-insensitive gewollte Werte werden
gezielt normalisiert: `group → .upper()` (+ Query `UPPER(i.name)`),
`backfill → .lower()` (Map-Keys sind lowercase). Verifiziert: `/index:^SPX` → 515,
`/select:… "%.MC"` → 30 Treffer (vorher je 0).

---

## Neu in dieser Session (2026-06-28) — Broker-Handelbarkeits-Filter

Ziel: Signale auf die beim eigenen Broker **tatsächlich orderbaren** Ticker
einschränken (Auslöser: Scalable Capital handelt nicht jeden ^RUT-Small-Cap).

**`tradinglib/broker_tradability.py`** — broker-agnostischer Filter (Plugin-Muster):
- Checker je Broker: `scalable` (Proxy `unofficial-scalable-capital-api`,
  `GET /securities/{isin}/buyable`), `alpaca` (`/v2/assets`-Liste), `ibkr`
  (permissiv: SMART deckt faktisch alles; `config.db ibkr_exclude`), `none`
  (kein Filter, Default). Aktiver Broker: `config.db '<user>:broker'`.
- Öffentliche API: `check_tradable(tickers, broker_id=None)` → `{ticker:
  Tradability}`; `filter_tradable(...)` → `{tradable, not_tradable, unknown}`.
  `drop_unknown=False` (Default) lässt Unbekannte durch (kein Signalverlust bei
  Broker/Proxy-Ausfall); `drop_unknown=True` = strikt.
- Cache: `asset_info.db.broker_tradability_cache` (PK broker+ticker), Re-Check
  nach `REFRESH_DAYS=7` → eine Online-Abfrage pro ISIN, danach offline.
- Scalable-Antwort wird defensiv geparst (`_parse_scalable_payload`); Proxy down
  / keine ISIN → `tradable=None`. Scalable-Config-Keys: `scalable_proxy_url`
  (Default `http://localhost:8080`), `scalable_gateway_token`.
- CLI: `python -m tradinglib.broker_tradability /index:^RUT|/tickers:A,B|/file:x.txt
  [/broker:scalable] [/strict] [/out:report.json]`. Ersetzt den Ad-hoc-
  `rut_*`-Workflow (die `.DE`-Yahoo-Heuristik in `rut_91_check.json` lieferte
  Fehltreffer wie IESC→tonies SE).

**ISIN-Quelle / -Lücke:** ISINs liegen in `yf_tickers.db.stocks.ISIN`
(`backfill_isin.py`). Ursprünglich nur ~43 % gefüllt — gerade junge Small-Caps
(PLUG, OKLO, RGTI…) fehlten, weil `yf.Ticker().isin` für sie nichts liefert.
**Stand 2026-08-28 nach den Backfill-Läufen: 6237/8858 = 70,4 %**
(gemessen gegen `C:\Users\kurtl\Development\database\yf_tickers.db`, gültig =
`ISIN NOT NULL AND TRIM(ISIN) NOT IN ('','None','nan')`; ohne Indizes/FX 70,7 %).
⚠️ **Mitglieder echter `^`-Indizes liegen mit 1977/3526 = 56,1 % deutlich darunter** —
also ausgerechnet die Menge, auf der Screener und Signale laufen. Wer `require_isin`
oder den Broker-Filter scharf stellt, verliert dort weiterhin rund 44 % der Kandidaten.
- `backfill_isin.py fetch_isin()` hat jetzt **Provider-Fallback** nach yfinance.
  (2026-07-15: nicht mehr FMP-fest — läuft über `get_isin_resolver()`, also FMP
  *oder* EODHD, je nach aktivem Provider/hinterlegtem Key. Param hieß `use_fmp`,
  jetzt `use_provider`; Helper `_get_fmp()` → `_get_isin_provider()`.)
- `tradinglib/providers/fmp_provider.py`: neue Methode `profile_isin(ticker)`
  (Inverse zu `search_isin`); `eodhd_provider.py` bietet beide ebenfalls.
- `IsinResolver` (in broker_tradability) liest `stocks.ISIN`, lädt Fehlende bei
  Bedarf nach und **schreibt sie zurück** → Lücke schließt sich progressiv.

**Einfacher `require_isin`-Vorfilter (verdrahtet):** Zusätzlich zum proxy-
basierten Broker-Check gibt es einen leichtgewichtigen Schalter, der die
Selektion auf Werte **mit gültiger ISIN** beschränkt — als Näherung für
„handelbar" ohne jede externe Abhängigkeit.
- Eingehängt in `AssetSimulator.fetch_combined_data_with_attach()`
  (asset_simulator.py) — der **gemeinsame Engpass**: Strategy Finder (Single-
  *und* Multi-Jahr via `_fetch_for_year`) UND Multi-Transactions
  (`multi_transaction.py:541`) laufen dort durch, ein Filter deckt alles ab.
- Schalter: `config.db` key `require_isin` (Default False). UI-Checkbox im
  Strategy-Finder-Sidebar („Nur handelbare (ISIN vorhanden)", Locale-Keys
  `sf.require_isin[_help]`), schreibt den Wert global in config.db (kein
  `on_change` → meidet das Overlay-Korruptions-Muster).
- **Global + per-Index-Override:** `fetch_combined_data_with_attach(...,
  require_isin=None)` — `None` = globaler Schalter, `True/False` = überschreibt
  global. Multi-Transactions liest pro Index das optionale Feld `require_isin`
  aus `multi_transactions` (analog `trailing_stop`) und reicht es durch; akzeptiert
  bool / `'yes'`/`'no'`/`'true'`/`'ja'`. Beispiel-Eintrag im Index-Dict:
  `'^RUT': { ..., 'order_by': 'sortino', 'require_isin': True }`. Fehlt das Feld
  → globaler Default. Strategy Finder ruft ohne Param → global.
- ISIN-Validierung: `AssetSimulator._has_valid_isin()` —
  Regex `[A-Z]{2}[A-Z0-9]{9}[0-9]`; NULL→'None'/'nan', Indizes (`^…`), FX (`=X`)
  fallen korrekt raus.
- **Wichtig:** erst nach vollem `python backfill_isin.py` (jetzt mit FMP-Fallback)
  aktivieren. Vor den Backfill-Läufen filterte er ~57 % bloß-noch-nicht-aufgelöste
  Werte (inkl. handelbarer Large-Caps) mit raus; Stand 2026-08-28 sind es
  **~30 % gesamt, aber ~44 % innerhalb der `^`-Index-Mitglieder** (Zahlen oben).
  „Keine ISIN" heißt also weiterhin eher „nicht aufgelöst" als „nicht handelbar".

**Noch offen:** Der proxy-basierte Scalable/IBKR-Filter (`broker_tradability.py`)
ist als Funktion/CLI nutzbar, aber noch **nicht** in den Live-Signal-Loop
eingehängt (Integrationspunkt: vor dem Trade-Insert). Scalable-Pfad braucht den
lokalen Proxy (Login/2FA, Session wird wiederverwendet).

---

## Neu in dieser Session (2026-07-15) — EODHD als dritter Datenprovider

Die Provider-Schicht kennt jetzt **drei** Quellen: `yahoo` (Default), `fmp`, `eodhd`.
Downstream (`market_data.py`, `fetch_data.py`, `get_asset_data.py`) blieb unverändert —
alles läuft weiter über `get_provider()`.

**`tradinglib/providers/eodhd_provider.py`** (neu, an `fmp_provider.py` angelehnt):
`download()`, `ticker_history()`, `search_isin()`, `profile_isin()`, `test_connection()`.
Key via KSP-Eintrag `eodhd`/`password`, Overrides unter `_app:eodhd_ticker_overrides`.

**Ticker-Format — der Hauptunterschied zu FMP.** EODHD verlangt **immer**
`CODE.EXCHANGE`, auch für US-Werte (`AAPL` allein liefert nichts). Indizes, Krypto
und FX laufen über virtuelle Exchanges:

| Yahoo | EODHD |
|---|---|
| `AAPL` | `AAPL.US` (Suffix wird angehängt) |
| `SAP.DE` | `SAP.XETRA` |
| `VOD.L` | `VOD.LSE` |
| `^GSPC`, `^GDAXI` | `GSPC.INDX`, `GDAXI.INDX` |
| `BTC-USD` | `BTC-USD.CC` |
| `EURUSD=X` / `JPY=X` | `EURUSD.FOREX` / `USDJPY.FOREX` |
| `CT=F` (Futures) | kein verlässliches Äquivalent → Override nötig |

Die meisten Börsensuffixe sind identisch (`.PA`, `.MI`, `.SW`, `.TO`, `.HK` …) →
`_SUFFIX_MAP` enthält **nur** die echten Abweichungen (`.DE→.XETRA`, `.L→.LSE`,
`.AX→.AU`, `.WA→.WAR`, `.KS→.KO`, `.SS→.SHG`, `.SZ→.SHE`, `.KL→.KLSE`, `.BD→.BUD`)
— Quelle ist die offizielle EODHD-Exchange-Liste, nicht geraten. Unsichere Kandidaten
(`.T`, `.NS`, `.BO`, `.SI`) sind bewusst **nicht** gemappt → über Overrides lösen.
`_eodhd_to_yahoo()` ist die Umkehrung (für die ISIN-Auflösung, deren Konsumenten
Yahoo-Ticker erwarten).

**Intervalle:** EODHD liefert intraday nur `1m`/`5m`/`1h`. Statt stillschweigend
5m-Kerzen zurückzugeben, wenn `15m` angefragt wurde, wird die nächstfeinere
Auflösung geholt und **lokal resampled** (`_resample_ohlcv`, O=first/H=max/L=min/
C=last/V=sum). Startdatum wird an die Historien-Limits geklemmt (1m ≈ 120 d,
5m ≈ 600 d, 1h ≈ 7200 d). `1d`/`1wk`/`1mo` → EOD-Endpoint mit `period=d/w/m`.

**Refactorings drumherum (Verhalten für Bestands-FMP-Nutzer unverändert):**
- `providers/__init__.py`: `_read_fmp_key` → generisches `_read_provider_key(name)`
  (der alte Name bleibt als Wrapper, `backfill_isin.py` importiert ihn). Neu:
  `KEYED_PROVIDERS`/`PROVIDERS`, `_build_keyed_provider()`, `get_eodhd_provider()`.
  Fehlender Key → weiterhin stiller Fallback auf Yahoo (nur Log-Eintrag).
- **`get_isin_resolver()`** (neu): ISIN-Auflösung war auf FMP verdrahtet
  (`scalable_import.py`, `backfill_isin.py`). Jetzt gewinnt der **aktive**
  Datenprovider, sonst der andere mit Key → ein EODHD-Key allein genügt, kein
  Zusatz-FMP-Key mehr nötig. Bei `data_provider = yahoo`/`fmp` bleibt FMP erster
  Kandidat → Bestandsverhalten identisch.
- `system_config.py`: der FMP-Block ist jetzt **ein** generischer Pfad über
  `KEYED_PROVIDERS` (Key-Status, Overrides, 🔌-Test). Locale-Keys `cfg.fmp_*` →
  `cfg.provider_*` mit `{provider}`-Platzhalter (de+en). Die FMP-Texte rendern
  wortgleich wie vorher; für Inline-Labels wird der Kurzname genutzt
  (`EODHD-Ticker`, nicht `EOD Historical Data (EODHD)-Ticker`).
- HELP `providers.html`/`providers_en.html` um EODHD-Abschnitt erweitert
  (Ticker-Tabelle, Intervalle, Rate-Limits, ISIN-Hinweis); Labels „Datenquellen
  (Yahoo / FMP / EODHD)" in `index.html`, `setup_scheduler*.html`, `system_config.py`.

**⚠ Noch nicht gegen die Live-API getestet** — im Dev-Env ist kein EODHD-Key
hinterlegt. Verifiziert wurde mit gemockten Responses (Ticker-Mapping hin/zurück,
EOD-/Intraday-Shaping, 5m→15m-Resampling, MultiIndex-Form, ISIN-Suche inkl.
Primary-Listing-Auswahl, Fallback ohne Key). Endpoints/Feldnamen stammen aus der
aktuellen EODHD-Doku. **Erster echter Call = eigentlicher Test:** Key als
KSP-Eintrag `eodhd` anlegen → 🏵-Konfiguration → 🔌 Verbindung testen.

**Rate-Limits:** EODHD-Free nur **20 Anfragen/Tag** (reines Testkontingent — ein
`get_asset_data.py`-Lauf sprengt das sofort), kostenpflichtig 100.000/Tag. Für
echte Hintergrund-Jobs ist FMP-Free (250/Tag) praktikabler.

---

## Oszillatoren: keine Layout-Annotationen (2026-07-29)

**⚠️ Oszillatoren dürfen keine Layout-Annotationen via `_add_hline_outside`
setzen.** `_add_hline_outside` erzeugt eine Annotation mit
`xref='paper'`/`x=0.0`. Der **Overlay**-Pfad in `tiny_chart` (Zeile ~344ff.)
überträgt Annotationen bewusst **ohne** `row/col` und erhält `xref='paper'` —
darum funktioniert der Helper bei Overlays (`sup`/`gan`/`fib`/`pre`/`pvt`). Der
**Sub-Plot-Pfad** (Zeile ~674) überträgt sie dagegen mit
`add_annotation(an, row=1, col=1)`, wodurch Plotly `xref='paper'`→`'x'`
umschreibt → `x=0.0` wird zur Epoch-Datumskoordinate **1970-01-01** und streckt
die geteilte `type="date"`-Achse. Oszillatoren nutzen deshalb reine
`add_hline`-Referenzlinien (nur Shapes, die als `x{row} domain` sauber übertragen
werden). Latent: der Sub-Plot-Annotations-Pfad in `tiny_chart` ist generell
fehlerhaft (homed nach `row=1` statt `row=row` + xref-Override).

---

## Neu in dieser Session (2026-08-17) — 4PS-Methode (4 Phase Sequence)

Neue Seite + Indikator + Backtest-Spalten für die "4 Phase Sequence"-Methode
(Trendfolge: bewährte Historie → Konsolidierung → Ausbruch → bestätigter Trend).

| Datei | Rolle |
|---|---|
| `tradinglib/four_ps.py` | Rechenkern (kein Streamlit): `compute()`, `analyze()`, `scan()`, `index_regime()`, `zigzag()`, CLI |
| `tradinglib/indicator/fps.py` | Overlay `fps` — lädt die volle lokale Tageshistorie, projiziert das Ergebnis auf die Chart-Zeitebene |
| `tradinglib/four_ps_page.py` | Seite (`?four_ps=true`): Index-Regime, Screener, Detail, Methode |
| `HELP/four_ps_page[_en].html` | Hilfeseite (in `system_config` unter "Hauptansichten" registriert) |
| `tests/test_four_ps.py` | Phasenlauf + Kausalitätstest auf synthetischen Kursen |

**Phasen-Logik (alles kausal):**
- Phase 1: Monats-Zickzack (25 % Umkehr) — ein Aufwärtsschub zählt erst mit
  **bestätigter** Gegenbewegung, nie am (dann noch unbekannten) Extrempunkt.
- Phase 2: längstes Wochenfenster (≥ 8 W) mit Spanne ≤ 25 % **und** nahe 52W-Hoch.
- Phase 3/4: Zustandsautomat auf **Tages**-Closes; Basislevel kommen aus
  `_to_daily(..., completed_only=True)`, also aus abgeschlossenen Wochen/Monaten
  (`PeriodIndex` + `shift(1)`) — deshalb kein Look-ahead.
- Verifiziert: `compute()` auf abgeschnittener Historie == `compute()` auf voller
  Historie für den überlappenden Teil (Test `test_no_look_ahead`, zusätzlich
  gegen echte Ticker geprüft).

**Spalten (live == Backtest):** `fps_phase` (0–4), `fps_best_trend`,
`fps_trend_gain`, `fps_base_high/_low/_weeks`, `fps_breakout`, `fps_buy`,
`fps_sell`, `fps_stop`, `fps_target`, `fps_rs`, `fps_dist_high`.
Verdrahtet in `asset_perf2.py`: `INDICATOR_BACKFILL_MAP['fps']`, `'fps'` in der
Indikatorliste von `process_symbol`, pdict-Schleife (NaN → 0.0).
**Bestandsdaten füllen:** `python asset_perf2.py /backfill:fps /force`
(+ `/year:YYYY` bzw. `/all`) — noch **nicht** gelaufen, das ist der nächste Schritt.

**Performance-Falle:** `scan()` läuft bewusst **single-threaded**
(`workers=1`). Gemessen an 60 SPX-Mitgliedern: 6,3 s mit 1 Worker, 21,6 s mit 8 —
die Arbeit ist CPU-gebunden (pandas + Zustandsautomat), Threads bringen nur
GIL-Contention. Ergebnis wird tageweise in `rotation_cache.db` persistiert
(`rotation_cache.four_ps_key`), ein SPX+DAX-Scan dauert einmalig ~70 s.

**Sonstiges:** Sidebar-Eintrag `four_ps` (Gruppe Assets, Default an), Route in
`_START_PAGE_ROUTES` + `app_edition._ROUTE_PARAMS`, 98 Locale-Keys je Sprache
(`fps.*`, `nav/page/error.four_ps`). Parameter pro Nutzer in `config.db`
(`fps_params`), Universen-Default `^GDAXI,^MDAXI,^SDAXI,^SPX` (`fps_universes`).

### 4PS-Nachbesserung: zwei Filter, die die Methode erst tragfähig machen

Erster Praxistest zeigte Kaufsignale in Abwärtstrends (Beispiel KMB 2026-07-02:
Basis 92,42–111,82, Kurs 26 % unter dem Rekordhoch, **fallender** 30W-SMA):

1. **`near_high` lief gegen das 52-Wochen-Hoch.** Das sinkt mit dem Kurs mit → nach
   einem Jahr Abwärtstrend ist „20 % unter dem 52W-Hoch" praktisch immer erfüllt.
   Jetzt gegen ein **Rekordhoch-Fenster** (`record_weeks`, Default 520 Wochen),
   Toleranz enger (`near_high_pct` 20 → 15 %).
2. **Einstieg hatte keinen Trendfilter, Ausstieg schon.** Verkauft wird bei
   `close < Wochen-SMA30`; gekauft wurde ohne diese Bedingung → Positionen, die am
   Folgetag ausstiegsreif waren. Neu `require_uptrend` (Default True): Ausbruch nur
   über dem SMA30 **und** wenn dieser über `slope_weeks` (8) steigt.

Gemessen über ^SPX+^GDAXI+^MDAXI+^SDAXI (656 Ticker, Signale seit 2015, Signal→Signal,
ohne Kosten):

| Variante | Trades | Trefferquote | Ø | PF |
|---|---|---|---|---|
| alt (52W-Hoch, kein Trendfilter) | 6566 | 37,2 % | +4,2 % | 1,96 |
| nur Rekordhoch-Filter | 4744 | 38,8 % | +4,2 % | 1,95 |
| nur Trendfilter | 5229 | 40,0 % | +4,8 % | 2,08 |
| **neu (beides)** | **4209** | **40,8 %** | **+4,4 %** | **2,02** |

Profil der Methode (neue Defaults): Median −3,3 %, Haltedauer Ø 143 Tage, ~11 % p. a.
je Position; getragen vom rechten Rand (173 Trades > +50 %, 37 > +100 %). Zusätzliche
Entry-Filter (RS > 0, `fps_best_trend` ≥ 150, Abstand zum ATH, lange Basen) brachten
**nichts** — lange Basen (≥ 20 W) sind sogar schlechter (PF 1,81).

**Datenqualität schlägt durch:** die 16 Trades unter −20 % (bis −93 %) sind
Split-Artefakte in `yf_*.db` (ORLY, MNST, FAST, VST …), keine Methodenverluste →
`tradinglib/data_quality.py` gegenprüfen, bevor Ergebnisse interpretiert werden.

### 4PS-Ausstiegsvarianten (Messung 2026-08-17)

Gleiche Einstiege, nur anderes Positionsmanagement (656 Ticker, Signale seit 2015,
Signal→Signal, ohne Kosten). Trades unter −60 % (Split-Artefakte) ausgeschlossen:

| Ausstieg | Trades | Win | Ø | PF | Haltedauer | p. a. |
|---|---|---|---|---|---|---|
| SMA20 | 5111 | 39,7 % | +2,6 % | 1,68 | 99 d | +9,6 % |
| SMA30 (Default) | 4208 | 40,8 % | +4,4 % | 2,03 | 143 d | +11,4 % |
| SMA35 | 3955 | 40,4 % | +5,3 % | 2,18 | 162 d | +12,1 % |
| SMA40 | 3721 | 39,6 % | +6,1 % | 2,32 | 181 d | +12,4 % |
| SMA45 | 3565 | 39,2 % | +6,6 % | 2,39 | 195 d | +12,4 % |
| SMA50 | 3419 | 38,9 % | +7,2 % | 2,46 | 209 d | +12,6 % |
| SMA40 + Stop 12 % | 3615 | 41,2 % | +6,6 % | 2,40 | 190 d | +12,6 % |
| SMA30 + Trailing 20 % | 4227 | 40,9 % | +4,2 % | 1,99 | 141 d | +11,0 % |
| SMA30 + Zielverkauf | 4346 | 40,5 % | +4,1 % | 1,93 | 137 d | +10,8 % |

- **Monotone Rampe, kein Peak:** PF steigt durchgehend mit der SMA-Länge, weil die
  Haltedauer proportional mitwächst — annualisiert bleibt es bei ~12 %. Also kein
  überangepasster Sweet Spot, aber auch kein großer Hebel.
- **Trailing-Stop und Gewinnmitnahme schaden** (kappen den rechten Rand) → bleiben aus.
- Robustheit von SMA40+Stop 12 % gegen SMA30+Stop 8 %: **in allen drei Teilperioden
  (2015–19, 2020–22, 2023–26) und beiden Regionen besser** (PF 6/6, Win 5/6).
  Schwächste Phase bei beiden: 2020–2022 (PF 1,76 bzw. 1,89).
- **Einschränkung:** Alles gerechnet je Position (Signal→Signal), NICHT als Portfolio
  mit begrenzten Slots. Längere Haltedauern binden Kapital — im `multi_transactions`-
  Kontext mit `num_assets` kann das die Reihenfolge der Varianten drehen.

**Entscheidung 2026-08-17:** Defaults auf **SMA40 + Stop 12 %** umgestellt (`trend_sma_weeks` 30→40, `stop_pct` 8→12) — in allen Teilperioden und Regionen besser. Trailing/Zielverkauf bleiben aus.

### 4PS: Sektor-Vergleich (2026-08-17)

Screener + Detail zeigen `sector`, `vs_sector` (eigene 52W-Rendite − Sektor-**Median**, pp)
und `sector_rank` (Perzentil im Sektor) plus Filter „nur über dem Sektor-Median“.
Engine: `four_ps.sector_map/window_return/quick_return/sector_reference/sector_context`.

- **Vergleichsgruppe = Sektor im gewählten Universum** (nicht Sektor-ETF, nicht global).
  `scan()` nutzt die beim Scoring ohnehin berechneten Renditen → keine zusätzliche IO;
  die Detailansicht baut die Referenz über `quick_return` (liest nur den Tail von
  `day_data`, ~8 s für 656 Ticker) und cached sie tageweise in `rotation_cache.db`.
- Sektoren mit < 5 Werten bleiben leer (`_MIN_PEERS`).
- **Bewusst KEINE `fps_*`-Spalte in der Sim-DB**: universumsabhängige Momentaufnahme,
  keine kausale Zeitreihe. Für Backtests bleibt `fps_rs` (gegen den Index) zuständig.

### 4PS: Spaltenerklaerung + zwei Hoch-Referenzen (2026-08-17)

Screener-Spalten sind jetzt im Tab **Methode** (`fps.columns_md`, de/en) und in beiden
HELP-Seiten erklaert. Zwei Punkte, die vorher verwirrten:

- **`bis Ausbruch %`** stand ab Phase 3 auf 0 (las sich wie „direkt am Ausloeser") →
  wird jetzt leer gelassen, sobald der Ausbruch passiert ist.
- **Zwei verschiedene Hoch-Referenzen:** `fps_dist_high` („vom Hoch %") misst gegen das
  **Allzeithoch** (`close.cummax()` ueber die volle lokale Historie), der Phase-2-Filter
  dagegen gegen das **Rekord-Fenster** (`record_weeks`, 10 Jahre). Deshalb kann ein Wert
  86 % unter seinem Hoch stehen und sich trotzdem qualifizieren (CBK.DE: Hoch 2007 bei
  282,86, aktueller Kurs 39,61, 10-Jahres-Hoch 40,13). Bewusst so gelassen — beide
  Aussagen sind fuer sich sinnvoll —, aber in Doku und Spaltentext explizit gemacht.

### 4PS-Fund: Level-Shifts in yf_*.db blenden die Methode (2026-08-17)

Frage aus der Praxis: „Warum loest der IBKR-Anstieg ab Dez 2023 kein Buy aus?" Ursache
ist kein Regelproblem, sondern die Datenreihe: in `yf_IBKR.db` faellt der Kurs am
2023-12-12 von 83,44 auf 20,94 (Faktor 0,251 = **Split 4:1, nicht rueckwirkend
bereinigt**). Das Vor-Bruch-Hoch 94,88 bleibt 10 Jahre im Rekord-Fenster → Phase 2
verlangt eine Basis ueber 80,65, waehrend der Kurs 21–71 lief → 614 Tage Phase 1, erstes
Signal erst 2026-06-17. Gegenprobe mit bereinigten Daten: Kauf am 2024-01-22 zu 22,77
(+313 % bis heute).

- **Neue Fehlerklasse, neuer Detektor:** `data_quality.detect_price_gaps()` /
  `scan_price_gaps()` + CLI `python -m tradinglib.data_quality /gaps /index:^SPX`
  (PowerShell wegen MSYS-`/flag`-Mangling). `scan_ohlc_issues` findet das prinzipbedingt
  **nicht** — dort ist `close` innerhalb `[Low, High]`, die ganze Reihe springt sauber.
- **Verbreitung:** 32 von 656 Tickern (^SPX+DAX-Familie) mit Sprung > 40 % seit 2015.
  Auffaellig sind Cluster auf gleichen Tagen (2023-12-12: IBKR/FAST/ORLY/NFLX/DD;
  2024-08-15/16: BKNG/CRWD/KLAC/NOW/…) → das sind Umstellungen der lokalen Pipeline,
  keine echten Unternehmensereignisse.
- **Sichtbar gemacht:** `analyze()` liefert `gap_date`/`gap_factor`/`gap_cause`; Detail
  zeigt eine Warnung, der Screener eine Spalte „Daten" mit `⚠ Datum ×Faktor`.
- **Bereinigung** bleibt manuell: `get_asset_data.py` fuer die Ticker neu laden, dann
  `asset_perf2.py /index:…` — betrifft alle Konsumenten (Scores, Charts), nicht nur 4PS.

### get_asset_data: `/tickers:A,B,C` statt `/select:'WHERE …'` (2026-08-18)

Der aus `data_quality.build_cleanup_commands()` kopierte Befehl scheiterte in der
Praxis: `python get_asset_data.py /select:'WHERE Ticker IN ("IBKR",…)'` zerbricht in
PowerShell/cmd am ersten Leerzeichen →
`Execution failed on sql 'SELECT Ticker FROM stocks 'WHERE;'`. Ursache ist nicht der
Parser (`cli.parse_args` nimmt alles nach dem ersten `:`), sondern die Shell: der
Wert enthaelt Leerzeichen **und** Anfuehrungszeichen.

- **Neu:** `get_asset_data.py` wertet `/tickers:A,B,C` aus (Parsing lag in `cli.py`
  schon vor, nur die Auswertung fehlte). Keine Leerzeichen, keine Quotes, laeuft in
  jeder Shell. Symbole, die nicht in `stocks` stehen, werden geladen und nur geloggt.
- `build_cleanup_commands()` gibt jetzt
  `python get_asset_data.py /tickers:… 1d:max` aus. **`1d:max` ist entscheidend** —
  ein normaler Tageslauf schreibt nur die juengsten Zeilen und laesst den alten,
  falsch skalierten Teil stehen.
- **Verifiziert gegen ein Scratch-`TradingDB`** (Produktion unberuehrt): nach
  `/tickers:IBKR 1d:max` liefert Yahoo die vollstaendig adjustierte Historie,
  `detect_price_gaps` meldet nichts mehr, und 4PS kauft am 2024-01-22 zu 22,77
  (Phase 4) statt erst 2026 — genau die Gegenprobe aus der Analyse.
- `/select:'WHERE …'` bleibt als maechtigere Variante erhalten (unter PowerShell das
  **ganze** Argument quoten: `"…/select:WHERE Ticker LIKE '%.MC'"`).

### 4PS: weitere Einstiege gemessen — neue Hochs schlagen den Basis-Ausbruch (2026-08-18)

Frage: „Gibt es weitere optimale Einstiegspunkte?“ Testbank (Scratch `fps_entries.py`):
gleiche Qualifikation (Phase 1), gleicher Trendfilter, **gleicher Ausstieg**, nur der
Ausloeser variiert. 656 Ticker, Signale seit 2015, Reihen mit Level-Shift ausgeschlossen:

| Ausloeser | Trades | Win | Ø | PF | p. a. |
|---|---|---|---|---|---|
| breakout (Basis-Ausbruch, Standard) | 3560 | 41,2 % | +6,5 % | 2,41 | +12,6 % |
| **record_high** (neues Rekordhoch) | 3053 | 42,3 % | +7,8 % | **2,59** | **+14,5 %** |
| new_high (52-Wochen-Hoch) | 4175 | 41,3 % | +7,5 % | 2,52 | +14,4 % |
| both (Ausbruch oder Rekordhoch) | 3762 | 41,0 % | +7,2 % | 2,55 | +13,9 % |
| retest (Ruecklauf ans gebrochene Niveau) | 3830 | 40,1 % | +6,2 % | 2,39 | +12,7 % |
| reclaim (SMA-Rueckeroberung) | 6855 | 18,6 % | +1,4 % | 1,87 | +11,2 % |
| pullback (Ruecksetzer an den SMA) | 11023 | 21,1 % | +1,8 % | 2,03 | +12,0 % |

- `record_high` ist in **allen** Teilperioden und beiden Regionen besser als der Ausbruch
  (2020-22 PF 2,12 vs 1,94; 2023-26 PF 3,30 vs 2,74).
- **Nur 861 von ~3000 Einsätzen ueberschneiden sich** → die Arten finden verschiedene
  Trades; `both` nimmt, was zuerst kommt. Werte, die durchmarschieren, bilden nie eine
  enge Basis und waren mit `breakout` grundsaetzlich unerreichbar.
- Ruecksetzer-Varianten sind eine **andere Strategie** (kurze Haltedauer, ~20 % Treffer),
  kein besserer Einstieg in dieselbe.
- Umgesetzt als Parameter `entry_mode` (Engine, Indikator-Dialog, Seiten-Expander,
  Locale de/en, Tests inkl. Look-ahead je Modus). **Default bleibt `breakout`** — die
  Methode des Artikels; die Umstellung ist bewusst eine Nutzerentscheidung.

### 4PS: Legs im Monatschart sind Rueckschau (2026-08-18)

Frage: „Warum passen die Legs nicht zu den Buy/Sell-Signalen (WAT)?“ Antwort: Ein Leg ist
erst mit der **bestaetigenden Gegenbewegung** bekannt. WAT: Schub 10/2023 → 01/2025 (+74 %)
wurde erst 07/2025 bei 288,76 bestaetigt = 30 % unter dem Hoch, ein halbes Jahr spaeter.
Alle vier WAT-Legs zeigen dasselbe Muster (-25 bis -30 %, 4-8 Monate Verzug). Signale
koennen also gar nicht auf Leg-Enden liegen — sonst waeren sie Rueckschau.

- Der Monatschart zeigt jetzt **zusaetzlich** die Kauf-/Verkaufsmarker und ein `X` am
  Bestaetigungspunkt jedes Legs, dazu eine Bildunterschrift, die den Unterschied benennt.
- Wie nah der Einstieg an den Leg-Anfang rueckt, haengt am `entry_mode`: bei WAT kaufte
  `breakout` 11/2024 zu 387, `new_high` schon 02/2024 zu 338 (Leg-Start 10/2023 bei 238).

### 4PS: Wie viel eines Legs die Signale wirklich mitnehmen (2026-08-18)

Einwand: „Wenn die Legs Rueckschau sind, dann sollten die Buy-Signale dazu passen."
Gemessen ueber 1010 qualifizierte Legs (>= 90 %) seit 2015, ALLE Trades im Leg verkettet:

| Einstieg | Legs mit Kauf | Kaeufe/Leg | mitgenommen (Median) | Anteil am Leg |
|---|---|---|---|---|
| breakout | 76,3 % | 3,9 | +25,3 % | 7,4 % |
| record_high | 76,5 % | 3,5 | +21,2 % | 5,8 % |
| **new_high** | **90,6 %** | 3,9 | +28,7 % | 10,3 % |
| both | 78,6 % | 4,0 | +27,0 % | 8,0 % |

**Der Massstab „Anteil am ganzen Leg" ist unfair** (Korrektur meiner ersten Deutung, der
Ausstieg sei die Hauptursache): ein Leg wird ab seinem TIEF gemessen, die Methode kauft
aber bewusst Staerke. Von einem Median-Leg von 236 % sind ab dem ersten moeglichen
Einstieg nur noch **114 %** offen — die untere Haelfte ist strukturell unerreichbar.
Am offenen Teil gemessen (250 SPX-Werte, Einstieg new_high):

| Ausstieg | Anteil am offenen Teil | oberes Viertel | PF | p. a. | Haltedauer |
|---|---|---|---|---|---|
| SMA40 (Default) | 19,9 % | 44,7 % | 2,57 | +14,2 % | 193 d |
| **SMA60** | **26,7 %** | 46,9 % | **3,20** | **+15,9 %** | 272 d |
| nur Trail 25 % | — | — | 3,27 | +13,5 % | 395 d |
| SMA40 + Trail 25 % | — | — | 2,52 | +13,9 % | 191 d |

Also: **rund die Haelfte der Luecke ist strukturell** (Kauf bei Staerke), die andere
Haelfte haengt am Ausstieg und ist verbesserbar. Ein reiner 25-%-Trailing-Stop (= die
Zickzack-Definition) hebt den PF, kostet aber p. a., weil Kapital 395 Tage gebunden ist.
Kein Default geaendert — die Messung ist ^SPX-only mit einem Einstiegsmodus.

**Chart:** Der Monatschart zeigt die tatsaechlich gehaltenen Abschnitte als dicke gruene
Auflage auf der Kurve (`fps.lg_held`), dazu Signale und Bestaetigungspunkte. Damit ist im
Bild sichtbar, welcher Teil eines Legs im Depot lag und welcher nicht.

---

## Neu in dieser Session (2026-08-28) — Scalable MCP, Transaktions-Import, Order-Korb

Scalable Capital bietet seit v1.0.0 zwei Zugaenge (Seite `de.scalable.capital/agentic-investing`):
eine **CLI** (Rust, Apache-2.0, nur macOS/Linux — **kein Windows-Binary**, damit fuer
diesen Stack unbrauchbar) und einen **Remote-MCP-Server** `https://mcp.scalable.capital/mcp`
(OAuth 2.1 + PKCE, Dynamic Client Registration, Scope `offline_access`). Freischaltung im
Konto unter **Profil > Sicherheit**, dann als Connector verbinden. Der MCP-Weg ist der
einzige, der unter Windows laeuft.

### Drei Fallen der MCP-Transaktionsdaten (verifiziert am Live-Depot)

1. **`amount` ist brutto inkl. Transaktionssteuer.** `amount/quantity` ueberschaetzt den
   Einstandskurs, sobald Finanztransaktionssteuer anfaellt (ES/FR/IT). Beleg Solaria:
   `averagePrice` 17,02, `marketValuation` 1191,40, `taxAmount` 2,38 (span. FTT),
   `totalAmount` 1193,78 → Division ergaebe 17,054. Ausfuehrungskurs und Steuer gibt es
   **nur** ueber `get_transaction_details` → N+1 bleibt unvermeidbar.
2. **Zahlen muessen deutsch formatiert eingespeist werden.** `parse_scalable_csv` nutzt
   `_parse_de_number`, das Punkte streicht — aus "17.02" wuerde 1702. Immer ueber
   `_format_de_number`.
3. **Zeitstempel:** `lastEventAt` ist UTC, `history[FILLED].timestamp` lokale Zeit
   (= was die CSV schreibt). Naiv `lastEventAt` nehmen verschiebt neue Trades um 2 h
   gegen die Altbestaende.

**Serverseitiger Bug:** `transactionTypes: ["fee"]` bzw. `["distribution"]` liefern
reproduzierbar `upstream_unavailable`; `["buy"]`/`["sell"]` funktionieren. Workaround:
ungefiltert laden, clientseitig filtern. Gebuehren fallen ohnehin nicht pro Trade an,
sondern als monatliche Cash-Buchung ("Entgelt PRIME+ Broker").

### Neue Module

| Datei | Zweck |
|---|---|
| `tradinglib/scalable_mcp.py` | mappt MCP-JSON auf das CSV-Spaltenlayout → `parse_scalable_csv()` bleibt unveraendert. `split_payloads`, `mcp_to_scalable_frame`, `transaction_ids_needing_details`. Spalte `price_estimated` markiert Zeilen ohne Detaildaten |
| `tradinglib/scalable_orders.py` | Order-Korb: `OrderDraft`, `OrderBasket` (eigene `scalable_orders.db`), `validate`, `to_preview_payload`, Builder fuer Agent-Signale und Positionsverkaeufe, `isin_map_from_trades`, `render_order_basket` |

### Dedup im CSV-Import (behebt einen alten Datenfehler)

`_insert_scalable_rows` warf die vom Parser durchgereichte `ref`-Spalte weg → jeder
erneute Import derselben CSV erzeugte Duplikate. Jetzt: neue Spalte **`ext_id`**
(Broker-Referenz bzw. MCP-Transaktions-ID) plus **Fingerprint-Fallback**
(`timestamp|action|isin|shares|value`) fuer Altzeilen ohne `ext_id`. Abgeglichen wird
mit **Countern, nicht mit Sets** — ein Depot darf zwei identische Zeilen enthalten,
nur der Ueberschuss eines Re-Imports faellt weg. Rueckgabe ist `(inserted, duplicates)`.

### Order-Korb — Grenzen, die der Broker setzt

`preview_*_order` liefert einen signierten `submission`-Block, den `submit_*_order` nur
nach **ausdruecklicher Einzelbestaetigung** akzeptiert. Der Korb bereitet deshalb nur vor;
abgesendet wird bei Scalable. Die Validierung bildet die Schema-Grenzen ab:
ISIN Pflicht, **nur ganze Stuecke**, Verkaeufe ausschliesslich stueckbasiert (kein Betrag),
Ordertypen market/limit/stop (**kein Trailing Stop, keine OTO-/Bracket-Legs**),
Handelsplaetze gettex/Xetra/EIX. Es gibt **kein** `list_orders` — offene Orders ueber
`list_portfolio_transactions` mit `statuses` holen (Statusfilter funktioniert, Typfilter nicht).

**Verdrahtet an drei Stellen:** Trading-Seite ▸ Tab Signale (Kaufsignale, gesized via
`_apply_sizing`, Limit aus `agent_limit_buffer_pct`), Own Transactions ▸ Tab Risiko
(gerissene Trailing Stops als Verkaeufe), Asset Viewer ▸ Order-Dialog (manuell, neben
der Alpaca-Warteschlange). Der Korb selbst sitzt als Panel im Scalable-Tab.

**Wichtig fuer die Verkaufsseite:** die Trailing-Stop-Tabelle fuehrt keine ISIN. Der
Resolver ueber `yf_tickers.db` reicht dort nicht (Index-Mitglieder nur 56 % gefuellt) —
deshalb `isin_map_from_trades()`: `trades.db` traegt fuer alles real Gehaltene die ISIN
aus dem Scalable-Import.

**Fuer den autonomen Agenten bleibt Alpaca zustaendig** — Scalable kennt weder
OTO-Stop-Legs noch Trailing Stops noch eine Marktzeiten-Abfrage (`agent_rth_only` haette
dort keine Datenquelle), und der Bestaetigungsschritt ist bewusst nicht automatisierbar.

### 4PS-UI: leere Zellen zeigten den Text „None" (2026-08-30)

Beim Filter „nur Phase 3" stand in `bis Ausbruch %` ueberall **None** statt einer leeren
Zelle. Der Wert ist ab Phase 3 absichtlich leer (der Ausbruch ist passiert) — der Fehler
lag in der Darstellung: die Spalte wurde als Python-Liste gebaut, und sobald **alle**
Eintraege `None` sind, entsteht eine object-Spalte; `st.dataframe` schreibt darin `None`
als Text. Mit gemischten Werten fiel es nicht auf, deshalb erst mit dem Phasenfilter
sichtbar.

- Fix: Helper `_blank_col()` liefert eine **float64-Series mit NaN** → leere Zelle.
  Genutzt von `bis Ausbruch %` und (gleiche latente Falle) den Sektor-Spalten.
- Merksatz: ausgeblendete Zahlenzellen in `st.dataframe` immer als `np.nan` in einer
  typisierten Spalte liefern, nie als `None` in einer Liste.
- `Basis (W) = 0` bei Phase-3-Zeilen ist dagegen korrekt, wenn ein basisloser
  `entry_mode` (record_high/new_high/both) laeuft — dort gibt es keine Basis.

### 4PS: Setup-Score - die kurze Liste statt langer Suche (2026-08-30)

Frage: "Wie findet man ohne lange Suche die Kandidaten mit der hoechsten
Ausbruchs-Wahrscheinlichkeit?" Dafuer wurden fuer **3.561 Ausbrueche seit 2015** die
zum Einstiegszeitpunkt bekannten Merkmale erfasst (Scratch `fps_features.py`,
Pickle `fps_features.pkl`) und gegen das Trade-Ergebnis gebucketet.

**Trennschaerfe der Einzelmerkmale:**

| Merkmal | gut | schlecht |
|---|---|---|
| Basislaenge | 8-12 W: 48 % / PF 3,38 | 30-60 W: 38 % / 1,72 |
| Basisbreite | 10-15 %: PF 3,26 | 20-26 %: 2,27 |
| SMA-Steigung 8 W | >= 5 %: 47 % / 3,37 | 0-5 %: 40 % / 2,19 |
| Abstand ueber SMA40 | 20-40 %: 49 % / 3,30 | 0-10 %: 36 % / 2,05 |
| RS 52W | > 50 pp: 14,0 % / 3,16 | < 0: 4,9 % / 2,13 |
| **Volumen** | **kein Signal** (hoeher = eher schlechter) | |
| **best_trend** | **kein Signal** (leicht invers) | |

**Score = Anzahl erfuellter Bedingungen (0..5)**, monoton und in allen Teilperioden
stabil: 0 -> 38,1 % / PF 1,86 - 2 -> 42,6 % / 2,86 - 3 -> 48,9 % / 3,37 -
4 -> 51,7 % / 3,86. Score >= 3 schlaegt den Rest in 2015-19 (3,11 vs 2,45),
2020-22 (3,61 vs **1,56**) und 2023-26 (3,72 vs 2,20). Nur **15 %** der Ausbrueche
erreichen Score >= 3.

- Umgesetzt als Spalte `fps_setup` (Engine, Screener-Spalte + Filter "min. Setup-Score",
  Sortierung Phase -> Setup -> RS, Detail-Aufschluesselung der fuenf Kriterien,
  `INDICATOR_BACKFILL_MAP['fps']` + pdict -> in Buy/Sell-Formeln nutzbar).
- **Arbeitsweise:** Phase = 2, min. Setup-Score = 3, max. Abstand zum Ausbruch ~3-5 %.
  Beispiel ^SPX 2026-08-30: 6 Kandidaten von 457 (INCY 5, FTNT 4, BMY/GOOGL/MGM/CMI 3).
- Schwellen bewusst als Konstante `SETUP_RULES`, nicht als Parameter - sie stammen aus
  einer Messung, nicht aus Geschmack; wer sie aendert, sollte neu messen.

### 4PS: Schluss-Validierung und gesetzte Defaults fuer kurt (2026-08-30)

Offene Frage war die Kombination aus Einstiegsart und Ausstiegslaenge. Gemessen ueber
alle vier Universen (656 Ticker, Signale seit 2015, Stop 12 %, Reihen mit Level-Shift
ausgeschlossen), aufgeteilt nach Teilperioden, Regionen und zusaetzlich gefiltert auf
Setup-Score >= 3:

| Variante | gesamt PF | 2015-19 | 2020-22 | 2023-26 | US | EU | Setup>=3 |
|---|---|---|---|---|---|---|---|
| both / SMA40 | 2,50 | 2,49 | 2,18 | 2,83 | 2,48 | 2,62 | 3,67 (+27,6 % p.a.) |
| **both / SMA60** | **3,01** | 2,86 | 2,91 | **3,30** | 2,92 | **3,56** | **3,66** (+24,6 %) |
| new_high / SMA40 | 2,47 | 2,49 | 2,46 | 2,45 | 2,50 | 2,34 | 3,92 (+34,5 % p.a., n 321) |
| new_high / SMA60 | 3,07 | **3,02** | **3,27** | 2,99 | **3,10** | 2,99 | 3,14 (+23,0 %) |

- **SMA60 schlaegt SMA40 bei beiden Einstiegsarten** und in praktisch jeder Teilmenge
  (both: 6 von 6; new_high: 5 von 6). Das ist der belastbare Teil.
- **both vs. new_high liegt im Rauschen** (3,01 vs 3,07 gesamt, je drei gewonnene
  Teilmengen). Ausschlag gab die Arbeitsweise: `both` feuert auch auf klassische
  Basis-Ausbrueche, damit bleibt die Screener-Spalte "bis Ausbruch %" auf das Basis-Hoch
  bezogen — genau die Liste "steht kurz vor dem Ausbruch". Mit Setup-Filter war `both`
  ausserdem vorn (PF 3,66 vs 3,14), wenn auch bei kleiner Stichprobe (377 bzw. 295).
- Die setup-gefilterten Zeilen sind mit 295-446 Trades **klein** — Reihenfolge dort nicht
  ueberinterpretieren; der Score selbst ist ueber 3.561 Ausbrueche belegt.

**Gesetzt in `config.db` fuer kurt** (`kurt:fps_params`, `kurt:fps_universes`):
`entry_mode='both'`, `trend_sma_weeks=60`, `stop_pct=12`, `near_high_pct=15`,
`record_weeks=520`, `require_uptrend=True`, `trail_pct=0`, `take_profit` bleibt aus,
Universum `^GDAXI,^MDAXI,^SDAXI,^SPX,^IBEX,^RUT` (vorher gar nicht gespeichert -> nach
Neustart waeren es wieder die vier Default-Indizes gewesen).

**Ausgelieferter Engine-Default bleibt `breakout` / SMA40** — die Methode des Artikels.
Wer die gemessene Kombination global will, setzt `four_ps.DEFAULTS['entry_mode']='both'`
und `trend_sma_weeks=60`; die Zahlen dafuer stehen oben.

---

## Neu in dieser Session (2026-09-12) — Messgeruest fuer Scores, Gates und Risikoprofile

Ausgangspunkt: Der Auswahl-Score aus `asset_perf2.py`/`indicator/ovt.py` sollte
"Chartdaten gegen inneren Wert und Dynamik" stellen — nachpruefbar war das nicht.
Schritt 1 des Umbaus ist deshalb **kein neuer Score, sondern das Messgeraet**.

| Datei | Rolle |
|---|---|
| `tradinglib/score_eval.py` | Rechenkern: Panel-Aufbau (read-only), IC, Quantilstabellen, Gate-Statistik, Profil-Konformitaet, Turnover |
| `score_eval.py` (Wurzel) | CLI mit Default-Batterie (`/years:`, `/horizon:`, `/columns:`, `/gate:`, `/json:`, `--no-gates`, `--no-profiles`) |
| `tests/test_score_eval.py` | 13 Tests auf synthetischen Panels (perfektes Signal -> IC 1, Turnover 0/1, Vorwaertsziele schauen nicht rueckwaerts) |

**Alle DB-Zugriffe `mode=ro`** — im Gegensatz zum Chart-Pfad, wo ein Yahoo-Fallback
in `yf_*.db` zurueckschreibt. Ein Messlauf kann Produktionsdaten nicht veraendern.

### Messergebnisse 2023-2025 (2,34 Mio. Zeilen, 759 Tage, 3619 Ticker, Horizont 21 T)

- `overallValueTrend` IC **0,065**, `overallTrend` IC **0,099**. Nach Neutralisierung
  gegen `pctTargetHighPrice` nur noch 0,042 bzw. 0,062 — **rund ein Drittel der
  Trennschaerfe haengt an einer einzigen Spalte**.
- Diese Spalte allein hat IC **0,181** (t 53, Trefferquote 97 %, Quintilspreizung
  6,85 % je 21 Tage). Das ist kein Alpha: `asset_info` hat genau **eine Zeile je
  Ticker** mit `timestamp` = letzter Abruf, keine Historie. Jeder `rescore_db()`-Lauf
  schreibt die heutigen Fundamentaldaten in die gesamte Vergangenheit.
- **Rendite ist kaum vorhersagbar, Risiko sehr gut:** Score -> Rendite IC 0,065,
  `logVola` -> realisierte Vola IC **0,703**, Vola -> Drawdown **-0,331**.
- **Trend-Gates liefern Sicherheit, keine Rendite.** Gegen die Universums-Baseline
  (1,28 % / 21 T): `close>sma200 & sma50>sma200` -0,17, voller MA-Stapel -0,36,
  `trendDirection>=2` -0,18, 4PS-Phase 3/4 -0,26, < 5 % unter ATH -0,11; einzig
  `markov_regime>0` +0,15. Vorwaerts-Vola faellt dabei von 0,39 auf 0,31-0,36.
- **Aber: die Reihenfolge entscheidet.** Auf den drei niedrigsten Vola-Quintilen
  (Baseline 0,99 %) steigt der Vorteil des 6M-Momentum-Top-Quintils von +0,25 auf
  **+0,49** bei Trefferquote 54,7 %. Erst Risikoprofil (Universum), dann Trend
  (Ranking) — nicht umgekehrt.

### Vorlaeufige Risikobaender (aus der gemessenen Verteilung)

`DEFAULT_BANDS` in `score_eval.py`; Konformitaet gemessen ueber `logVola`-Schnitte:

| Profil | logVola | Anteil | Vorwaerts-Vola (Band) | eingehalten |
|---|---|---|---|---|
| conservative | <= 0,110 | 24,4 % | [0; 0,25] | 68,9 % |
| balanced | <= 0,170 | 59,1 % | [0; 0,39] | 84,5 % |
| dynamic | <= 0,214 | 74,0 % | [0; 0,49] | 89,6 % |

Die Drawdown-Zusage halten alle drei zu ~99,7 %. Baender sind **(Boden, Decke)** und
auf der harmlosen Seite offen — eine Position, die nie unter den Einstand faellt,
haelt jede Drawdown-Grenze ein.

**Absolut kalibriert, nicht als Perzentilrang** — ein Rang haengt vom Universum des
Tages ab und laesst sich im Live-Chart nicht reproduzieren (genau das Zweipfad-Problem,
das `ovt.py` heute mit dem Stored/Live-Merge umschifft).

### Bekannte Grenzen, die in jedem Bericht stehen

- Universum = heutiger Indexstand ohne Historie -> Ueberlebensverzerrung, begünstigt
  alles Mean-Reversion-artige (`stock_indices` hat keinen Zeitstempel).
- Renditen sind brutto: keine Gebuehren, kein Slippage, kein Spread.
- Jede Kennzahl wird **zusaetzlich je Jahr** ausgewiesen — gepoolte Bucket-Vergleiche
  haben hier schon Vorzeichenwechsel produziert (Simpson-Paradox, `market_phase`).

### Schritt 2 erledigt — `tradinglib/risk_profile.py`

Vier Presets (conservative/balanced/dynamic/offensive) als **absolute Schnitte**, nicht
als Perzentilraenge — ein Rang haengt am Universum des Tages und laesst sich im
Live-Chart nicht reproduzieren.

**Risikomass ist ATR als Anteil am Kurs**, nicht `logVola`: sagt die Vorwaerts-Vola
etwas besser vorher (Spearman 0,71 vs 0,68) und ist die eine Zahl, die man sich
vorstellen kann ("bewegt sich ~2 % am Tag"). `logVola` bleibt Fallback fuer Frames ohne
ATR, geschnitten bei **derselben Abdeckung** (1,8 % der Zeilen haben kein ATR).

| Profil | ATR-Schnitt | logVola | Abdeckung | typ. Vola | Vola-Band (p85) | max. DD (p10) | Stop |
|---|---|---|---|---|---|---|---|
| conservative | <= 2,2 % | 0,1123 | 21,5 % | 0,213 | 0,315 | -10,2 % | 11 % |
| balanced | <= 3,0 % | 0,1543 | 46,3 % | 0,249 | 0,371 | -11,7 % | 12 % |
| dynamic | <= 4,2 % | 0,2147 | 70,6 % | 0,285 | 0,441 | -13,3 % | 13 % |
| offensive | kein | kein | 100 % | 0,339 | 0,623 | -16,9 % | 17 % |

**Das Band ist gemessen, nicht behauptet** — und es steht dabei, auf welchem Quantil.
"Konservativ" heisst nicht "nie mehr als 25 % Vola", sondern "die Haelfte der Zeit unter
21 %, in 85 % der Faelle unter 31,5 %". Kalibriert ueber 2020-2026 (5,02 Mio. Zeilen,
Krise eingeschlossen); eine Kalibrierung nur auf dem Bullenmarkt 2023-2025 haette die
Baender zu eng gesetzt.

**Out-of-sample geprueft** (Kalibrierung 2020-2023, Messung 2024-2026): Vola-Band in
82,6-85,7 % der Faelle eingehalten (Ziel 85), Drawdown-Boden in 89,9-93,5 % (Ziel 90),
Abdeckung stabil. Die Zusage haelt ausserhalb ihres Kalibrierfensters — das ist der
Unterschied zu einem selbsterfuellenden In-Sample-Band.

**Kosten der Ruhe, ebenfalls gemessen:** der Vorteil gegen das Universum ist bei allen
Profilen negativ (conservative -0,98 pp je 21 Tage), am staerksten **2020** (-5,54 pp) —
nach dem Corona-Crash liefen ruhige Titel der Erholung hinterher. Ein Profil wird
deshalb an der Konformitaet gemessen, nicht am Renditevorsprung.

**API:** `settings/save_settings(username)` (per Nutzer, Muster `candidates.py`),
`resolve(username|name, calibration=)`, `apply(df, profile)` -> Maske,
`filter_expression(profile)` -> `(atr / close <= 0.03)` fuer Buy/Sell-Formeln,
`bands(profile)` -> Zusage im Format von `score_eval.conformity`,
`score_frame(df)` -> `riskScore` (0..100, stueckweise linear ueber eingefrorene
Stuetzstellen) + `riskBucket` (1..4). Kalibrierung global unter `_app:risk_profile_calibration`,
Nutzer-Einstellung unter `<user>:risk_profile`.

**CLI:** `python -m tradinglib.risk_profile` zeigt die Tabelle,
`--calibrate` misst neu (read-only), `--calibrate --save` schreibt sie app-weit.
`score_eval.py` zieht seine Profil-Ausdruecke und Baender jetzt aus diesem Modul
(lazy importiert, sonst Zirkel).

**Nicht editierbar per Nutzer** sind die gemessenen Felder (`coverage`, `vol_band`, …) —
sie beschreiben, was der Schnitt geliefert hat, und waeren nach einer Handaenderung
schlicht falsch. Editierbar: `max_atr_pct`, `max_log_vola`, `stop_loss_pct`,
`target_position_vol`. Wer einen Schnitt aendert, muss neu kalibrieren.

### Schritt 3 erledigt — Profil-Spalten in `asset_simulation`

Neuer Indikator `tradinglib/indicator/prof.py` (Klasse `Prof`, Oszillator) liefert
`riskScore` / `riskBucket` / `trendScore` **live und gespeichert unter denselben Namen** —
damit laufen sie in Buy/Sell-Formeln des Strategy Finders und der Multi Strategies
genauso wie im Chart.

Verdrahtung wie bei `fps`: `INDICATOR_BACKFILL_MAP['prof']`, `'prof'` in der
Indikatorliste von `process_symbol`, pdict-Schleife in `fill_pdict`.
Bestandsdaten: `python asset_perf2.py /backfill:prof /force` (PowerShell wegen
MSYS-`/flag`-Mangling). **`/force` ist Pflicht** — `_ensure_sim_columns` legt neue
Spalten mit `DEFAULT 0` an, der „schon gefuellt"-Test prueft auf `IS NOT NULL` und
wuerde sonst alles ueberspringen.

**Warum der Indikator die volle Tageshistorie selbst nachlaedt:** ATR und Rekordhoch
sind pfadabhaengig. Ein auf 2024 gezoomter Chart wuerde sonst einen Wert „am Hoch"
zeigen, der in Wahrheit 40 % darunter steht. Gleiche Loesung wie `fps` — und genau
das macht Live- und Backtest-Wert identisch (per Test abgesichert).

**Rekordhoch = laufendes Maximum der vollen taeglichen Close-Historie**, also die
Definition von `fps_dist_high` — bewusst **nicht** die gespeicherte `ath`-Spalte: die
entsteht aus einem 10-Jahres-Monatsfenster, das am *Laufzeitpunkt* verankert ist
(BAS.DE: gespeichert 62,94 gegen tatsaechliche ~94 — je nach Laufdatum ein anderer Wert
fuer denselben Balken). Die volle Historie schneidet in der Messung ausserdem besser ab.

### trendScore: das gemessene Ergebnis ist bewusst bescheiden

Ueber 2020-2026 (5,02 Mio. Zeilen) sagt **kein** Trend-Ranking die Rendite verlaesslich
vorher: 12M-Momentum IC -0,001, 6M-Momentum -0,001, Abstand zum Hoch +0,003 (t 0,8).
Der fruehere Befund „6M-Momentum-Top-Quintil +0,49 im Profil" war ein Fenstereffekt —
per Jahr aufgeschluesselt steht er 2021/2022 im Minus, und +0,37 gesamt stammten fast
vollstaendig aus 2020 (+5,02).

Was **haelt**, ist die Konsistenz-Achse. Abstand zum Rekordhoch, Quintile 1→5:

| | Q1 (weit weg) | Q2 | Q3 | Q4 | Q5 (am Hoch) |
|---|---|---|---|---|---|
| Rendite 21 T | 1,93 % | 1,06 % | 0,93 % | 0,94 % | 0,85 % |
| Trefferquote | 50,7 % | 50,9 % | 51,7 % | 52,1 % | **52,1 %** |
| Drawdown | -9,70 % | -7,79 % | -7,12 % | -6,39 % | **-5,97 %** |

Trefferquote und Drawdown steigen bzw. fallen **monoton ueber alle fuenf Quintile** —
als einzige der geprueften Varianten (Blends mit Momentum oder SMA-Steigung waren in
einzelnen Jahren besser und verloren die Monotonie). Die hoechste Durchschnittsrendite
liegt dagegen bei den am weitesten gefallenen Titeln — Mean Reversion, zusaetzlich
geschmeichelt davon, dass im Universum nur die Ueberlebenden stehen.

`trendScore` ist deshalb im Code und in der Doku als **Qualitaetsfilter** ausgewiesen,
nicht als Alpha-Quelle. Wer das aendern will, muss es neu messen — `score_eval` kann es.

**0 heisst „nicht berechnet", nicht „Stufe 0":** neue Spalten entstehen per
`ALTER TABLE ... DEFAULT 0`, und auch `fill_pdict` schreibt bei fehlendem Wert 0.
`riskBucket <= 2` wuerde damit alle noch nicht gefuellten Zeilen mitnehmen — in Formeln
deshalb `(riskBucket >= 1) & (riskBucket <= 2)` schreiben.

Die Spalten landen ohne weitere Verdrahtung in Strategy Finder und Multi Strategies:
`make_query(q=3)` baut seine Feldliste per `PRAGMA table_info(asset_simulation)`, neue
Spalten sind also automatisch im `combined_df` und damit im `ExpressionEvaluator`.

**Achtung bei festen Schwellen:** absolute Kalibrierung heisst, dass `trendScore >= 75`
in einem schwachen Markt weniger Titel liefert als in einem starken (ein Quintilschnitt
liefert immer ein Fuenftel). Das ist gewollt, aber es muss bei Positionszahlen
eingeplant werden.

### Schritt 4 erledigt — Seite "Risikoprofil"

`tradinglib/risk_profile_page.py` (Route `?risk_profile=true`, Gruppe Assets neben
Kandidaten). Aufbau: Preset-Auswahl → Zusage des Profils (vier Metriken) → was vom
Universum uebrig bleibt (Anzahl, Verteilung je Risikostufe, Kurzliste nach Trendwert) →
fertiger Ausdruck zum Kopieren → Methoden-Expander.

- **Kein `on_change`**, Speichern nur per Knopf im `st.form` — das Re-Fire bei Widget-GC
  hat schon einmal halbfertige Auswahlen in die Config geschrieben (Overlay-Defaults).
- **Vorschau** ueber `risk_profile.universe_snapshot()`: letzte Zeile je Ticker aus einem
  10-Tage-Fenster, nicht `WHERE Date = MAX(Date)` — der juengste Tag ist regelmaessig nur
  halb geschrieben.
- Verdrahtet in `system_config` (Sidebar-Default, Gruppe, Label-Key, Startseiten,
  HELP-Registrierung), `asset_analyzer` (`_START_PAGE_ROUTES`, Nav, Route) und
  `app_edition._ROUTE_PARAMS`.
- 62 Locale-Keys je Sprache (`risk.*`, `nav/page/error.risk_profile`),
  HELP-Seiten `risk_profile_page[_en].html`.
- Ein Test prueft, dass jeder in der Seite benutzte Locale-Key in **beiden** Sprachen
  existiert — ein Tippfehler faellt damit im Testlauf auf, nicht erst in der UI.

**Die Seite verspricht bewusst keine Rendite.** Sie zeigt die Zusage (Vola-Band,
Drawdown-Boden, jeweils mit Quantil), dass die Zusage out-of-sample geprueft ist, und im
Methoden-Expander auch, dass Ruhe Rendite kostet. Der Trendwert steht als Qualitaetsfilter
da, nicht als Alpha-Quelle.

### Schritt 5 erledigt — die Bewertungsachse ist Rueckschau, nicht Signal

**Erst gemessen, dann entschieden.** Die auffaellige Spalte `pctTargetHighPrice`
(IC 0,181) war weder Alpha noch Ueberlebensverzerrung — der Effekt ist bei den
**groessten und liquidesten** Werten am staerksten (IC 0,151 gegen 0,121 im
illiquidesten Drittel), also genau umgekehrt zu dem, was Delisting-Verzerrung
erzeugen wuerde.

Entscheidend ist das Horizont-Profil:

| Horizont | 5 T | 21 T | 63 T | 126 T | 252 T |
|---|---|---|---|---|---|
| gespeicherte Spalte | 0,072 | 0,151 | 0,253 | 0,340 | **0,453** |
| bewusst gebautes Look-ahead | 0,074 | 0,156 | 0,260 | 0,349 | 0,463 |

Ein echtes Signal **zerfaellt** mit dem Horizont. Dieses wird besser, je weiter man
schaut — die Signatur einer Zahl, die an einem spaeteren Preisniveau verankert ist.
Die Rangkorrelation zur absichtlich gebauten Look-ahead-Variante (heutiges Kursziel
geteilt durch den historischen Close) betraegt **0,976**: fuer die Rangfolge sind es
dieselbe Spalte.

**Das betrifft jede Fundamentalzahl aus dem Snapshot**, nicht nur das Kursziel:
`operatingMargins` IC 0,039, `returnOnAssets` 0,044, `revenueGrowth` 0,039 — heutige
Margen und Wachstumsraten beschreiben Firmen, die im gemessenen Zeitraum bereits gut
gelaufen sind. Rueckschau, kein Signal.

### Konsequenz: `asset_info_history` statt Reparaturversuch

`tradinglib/fundamentals_history.py` haengt bei jedem `get_asset_info.py`-Lauf einen
**datierten Schnappschuss** an, wenn sich eine der 26 verfolgten Kennzahlen geaendert
hat (Append-on-Change, relative Toleranz 1e-4 gegen Yahoo-Rundungsrauschen). Der
Sonntags-Job 09:00 laeuft bereits — die Reihe waechst ab jetzt von selbst.

**Nur preisunabhaengige Groessen** werden gespeichert: `forwardEps` und `bookValue`
statt KGV und KBV. Ein Verhaeltnis mit heutigem Preis im Nenner wuerde genau das
Artefakt zurueckholen; die Kennzahl entsteht beim Lesen gegen den historischen Close.
Ein Test nagelt fest, dass keine preisabgeleitete Spalte in `TRACKED_FIELDS` rutscht.

- Startpunkt gesetzt: `python -m tradinglib.fundamentals_history /seed` → 9.091 Zeilen
  zum 2026-09-12. Zweiter Lauf schreibt 0 (idempotent).
- Lesen: `asof_frame(tickers, datum)` liefert die letzte Zeile **am oder vor** dem
  Datum — und eine **leere** Tabelle fuer Daten vor Beginn der Reihe. Das ist die
  ehrliche Antwort, nicht die neueste Zeile.
- `rescore_db()` hat jetzt Docstring-Warnung **und** Log-Warnung: der Lauf ueberschreibt
  die Historie mit den heutigen Fundamentaldaten. Bis die Reihe einen Marktzyklus
  abdeckt, ist `/backfill` (nur preisabgeleitete Indikatoren) dem `/rescore` vorzuziehen.

**Bewusst NICHT gemacht:** `overallValueTrend` bleibt unveraendert — Live-Strategien
haengen an seinem heutigen Verhalten (siehe `Sum`-Docstring), und die neue Profil-Kette
nutzt ohnehin keine Fundamentaldaten. Die Frage „traegt die Bewertungsachse etwas bei?"
ist damit nicht beantwortet, sondern **beantwortbar gemacht** — in etwa einem Jahr.

---

## Kandidaten-Trichter kennt jetzt das Risikoprofil (2026-09-12)

Zwei neue Schritte in `candidates.find()`, beide optional und beide mit eigener
Trichter-Zeile:

| Schritt | Einstellung | Wirkung |
|---|---|---|
| **Risikoprofil** | `risk_profile` — `''` aus, `'user'` = das auf der Profilseite eingestellte, sonst ein Preset-Name | schneidet auf `atr/close <= Schnitt` (Fallback `logVola`) |
| **Trendwert** | `min_trend_score` 0–100, 0 = aus | `trendScore >= x`, bei Short gespiegelt zu `<= 100-x` |

**Die Reihenfolge ist der Punkt und steht so auch in der HELP-Seite:** Risikoprofil
**vor** dem Trendfilter. Gemessen 2020-2026 bringt eine Trendauswahl ueber das ganze
Universum keinen verlaesslichen Renditevorteil; auf das ruhige Ende beschraenkt
verdoppelt sich der Vorteil derselben Auswahl. Andersherum bleibt nichts davon.

Fallen, die in den Tests festgenagelt sind:

- **`trendScore == 0` heisst „nicht berechnet"**, nicht „am Boden" — solche Zeilen
  fallen raus und rutschen nicht durch. Ohne diese Pruefung waeren bei Short alle
  noch nicht gefuellten Titel plaetzlich Top-Kandidaten.
- **Fehlt die Spalte ganz** (alte Sim-DB), wird der Schritt uebersprungen und als
  „Spalte fehlt" vermerkt — nicht still gefiltert.
- **TEXT-Affinitaet**: `_mask_for` in `risk_profile.py` zieht `atr`/`close`/`logVola`
  jetzt durch `pd.to_numeric`; ein String-Vergleich haette die falsche Haelfte gewaehlt.

`RANK_COLUMNS` kennt zusaetzlich `trendScore` und `riskScore` als Sortierkriterium.

**Datenstand beachten:** `candidates._latest_rows` liest `asset_simulation_all.db`
**zuerst**. Solange dort der `/backfill:prof`-Lauf nicht durch ist, greift der
Trendwert-Schritt auf unbefuellte Zeilen und die Liste wird leer — der Risikoprofil-
Schritt funktioniert dagegen ueber den `atr`/`close`-Fallback sofort.

---

## Positionsgroesse nach Risikoprofil (2026-09-12)

Bisher war die Groesse **relativ**: inverse Vola, normiert auf die Tagesauswahl (live)
bzw. auf die Ø-Vola des Index (Backtest). Beide geben **immer** das ganze Budget aus,
egal was an dem Tag zur Auswahl steht. Neu und optional ist eine **absolute** Regel:

    Budget_i = Einsatz / num_assets × (Ziel-Vola / Vola_i),  geklammert auf [1/f, f]

Ein Titel mit der Ziel-Vola bekommt genau einen Anteil, ein ruhigerer mehr, ein
unruhigerer weniger. An einem Tag mit lauter unruhigen Titeln wird **weniger** gekauft,
statt still ein unruhiges Depot aufzubauen.

**Einheiten-Falle, der eigentliche Knackpunkt:** die gespeicherte Spalte `vola` ist eine
21-Bar-Standardabweichung in **Prozent** (Median ~10,5), die Profile sprechen in
**annualisierten Bruchteilen** (0,21–0,34). Umrechnung in `risk_profile.annualised_vol`:
`vola/100 × sqrt(252/21)` — Faktor 3,46. Ohne sie waere jedes Gewicht am unteren Anschlag
gelandet. Per Test festgenagelt (10,5 → 0,364).

**Drei Pfade, eine Formel** (`risk_profile.position_weight`), weil genau diese drei in der
Vergangenheit auseinandergelaufen sind:

| Pfad | Schalter |
|---|---|
| Strategy Finder / Multi Strategies | `sizing_cap = 'profile'` (Sidebar) |
| Signale-Tab | Profil des Nutzers, wenn `sizing` an |
| Trading-Agent | dito, ueber `risk_profile.sizing_profile(username)` |

`tests/test_profile_sizing.py` vergleicht Agent und Signale-Tab **direkt miteinander** und
beide gegen den Backtest-Pfad.

**Was das kostet, und das steht auch in der UI:** der Kapitaleinsatz liegt im Mittel bei
rund **85 %** statt 100 % (gemessen auf dem heutigen Universum, alle vier Profile:
Median-Gewicht 0,81–0,87). Das ist die Zusage, kein Fehler — wer voll investiert sein
will, laesst den Schalter aus. Vorgabe ist **aus**, damit bestehende Ergebnisse
vergleichbar bleiben.

Weitere Details: Klammer `MAX_WEIGHT_FACTOR = 2.0` (im Backtest `sizing_factor_max`);
`vola = 0` oder fehlend faellt auf den glatten Anteil zurueck statt auf unendlich;
`sizing_cap='profile'` wird zusaetzlich auf das freie Kapital gedeckelt. Der
Signale-Cache-Key enthaelt jetzt das Profil — sonst zeigte der Tab nach einem
Profilwechsel weiter die alten Stueckzahlen. Und `tests/conftest.py` setzt
`_sizing_profile`/`username` mit; die Liste dort muss bei jedem neuen Attribut wachsen,
das `buy_asset` liest.

### Messung: sizing_cap='profile' im Strategy Finder (2026-09-13)

Headless gefahren (PortfolioSimulator direkt mit dem Frame der Seite, keine
Streamlit-Instanz), Value Trend Strategy / ^SPX, 2023-2025, 15.000 EUR, 5 Slots,
ohne Gebuehren. 501 Ticker, 13.538 Kaufsignale.

| Modus | CAGR % | Vola | max DD % | Rendite/Vola | Ø Investitionsquote |
|---|---|---|---|---|---|
| none | 32,34 | 0,093 | -4,76 | 3,48 | 54,0 % |
| cash | 32,40 | 0,092 | -4,75 | 3,53 | 54,0 % |
| **normalized** | **35,80** | 0,097 | **-3,99** | **3,69** | 54,3 % |
| profile (balanced) | 28,00 | **0,079** | -4,10 | 3,53 | 46,4 % |

**Ergebnis, unbequem, aber eindeutig: `profile` ist risikobereinigt NICHT besser.**
Es liefert die niedrigste Portfolio-Vola — also genau das, was es zusagt — aber
`normalized` bleibt in Rendite/Vola (3,69) und Drawdown vorn.

Der Grund ist messbar: Trades (578), Positionszahl (4,50) und Haltedauer (6,3 Tage)
sind in **allen** Modi identisch; nur die Groesse unterscheidet sich. Und das
Ø-Gewicht liegt bei 0,98x — die Kaufsignale dieser Strategie im SPX haben Vola-Werte
so nah am Balanced-Ziel, dass praktisch **kein Tilt** entsteht. `profile` wirkt hier
wie `cash` mit 14 % weniger Kapital: CAGR-Verhaeltnis 0,864, Vola-Verhaeltnis 0,859,
Quoten-Verhaeltnis 0,859 — dieselbe Zahl.

Als **Risiko-Regler** funktioniert es dagegen sauber und monoton:

| Profil | Ziel-Vola | Ø Gewicht | CAGR % | Portfolio-Vola | max DD % | Rendite/Vola | Quote |
|---|---|---|---|---|---|---|---|
| conservative | 0,21 | 0,83x | 25,10 | 0,072 | -3,78 | 3,49 | 41,6 % |
| balanced | 0,25 | 0,98x | 28,00 | 0,079 | -4,10 | 3,53 | 46,4 % |
| dynamic | 0,28 | 1,10x | 30,14 | 0,085 | -4,39 | 3,55 | 49,8 % |
| offensive | 0,34 | 1,32x | 34,13 | 0,096 | -4,90 | 3,57 | 56,1 % |

Rendite und Risiko bewegen sich zusammen, Rendite/Vola bleibt flach (3,49-3,57). Der
Schalter waehlt das Risikoniveau, er erzeugt keinen Vorsprung — und darf auch nicht so
verkauft werden.

**Wo er sich lohnen kann:** Universen mit breiter Vola-Streuung (CRYPTO, COMMODITIES,
Small Caps) oder ein Ziel weit weg von der typischen Vola der Auswahl. Im SPX mit
Value-Trend-Signalen ist beides nicht gegeben.

**Grenzen dieser Messung:** ein Index, eine Strategie, ein Bullenmarkt, keine Kosten.
Die Engine hat ausserdem 510 Bars in BKNG und KLAC wegen inkonsistentem OHLC
uebersprungen (Datenqualitaet, nicht Sizing).

### Gegentest: profile-Sizing auf CRYPTO (2026-09-13)

Gleiche Methode wie der SPX-Lauf, aber bewusst das Gegenteil an Universum: 8 Coins
(BTC/ETH/SOL/XRP/BNB/TRX/XMR/DOGE, alle -EUR), 2023-2025, 3 Slots, 15.000 EUR,
Trendformel `(close > sma50) & (ewo > ewo_ema)` — die Value-Trend-Formel feuert auf
Krypto **nie** (`overallValueTrend` erreicht dort maximal 57 gegen eine Schwelle von 69,
ohne Fundamentaldaten kommen die Punkte nicht zusammen).

| Modus | CAGR % | Vola | max DD % | Rend./Vola | Quote | Ø Gewicht | Streuung |
|---|---|---|---|---|---|---|---|
| none / cash | 39,24 | 0,195 | -17,57 | 2,01 | 33,2 % | — | — |
| normalized | 41,82 | 0,217 | -20,93 | **1,93** | 35,3 % | — | — |
| profile: conservative | 27,42 | 0,134 | -10,61 | 2,05 | 20,3 % | 0,51 | 0,03 |
| profile: balanced | 27,42 | 0,134 | -10,61 | 2,05 | 20,3 % | 0,54 | 0,07 |
| profile: dynamic | 27,67 | 0,135 | -10,73 | 2,06 | 20,6 % | 0,57 | 0,10 |
| profile: offensive | 28,11 | 0,139 | -11,63 | 2,02 | 22,3 % | 0,65 | 0,16 |
| profile: Ziel 0,45 | 31,65 | 0,160 | -14,62 | 1,98 | 27,0 % | 0,83 | 0,23 |
| profile: Ziel 0,58 | 38,08 | 0,190 | -17,19 | 2,01 | 32,3 % | 1,07 | 0,30 |
| profile: Ziel 0,80 | 45,47 | 0,236 | -22,11 | 1,93 | 41,2 % | 1,44 | 0,37 |

**Drei Befunde:**

1. **Die ausgelieferten Profile sind fuer Krypto unbrauchbar als Regler.** Die
   annualisierte Vola der Kaufsignale liegt im Median bei **0,58** (p05 0,35, p95 0,87),
   die Aktien-Ziele bei 0,21-0,34. Konservativ und ausgewogen landen deshalb **beide**
   an der Klammer (Ø Gewicht 0,51/0,54, Streuung 0,03/0,07) und liefern Zeile fuer
   Zeile dasselbe Ergebnis. Mit einem passenden Ziel (0,58 = Median der Auswahl)
   reproduziert die Regel den ungesizten Lauf fast exakt (38,08 gegen 39,24 CAGR,
   0,190 gegen 0,195 Vola) — und der Tilt lebt wieder (Streuung 0,30).
2. **Auch hier kein risikobereinigter Vorsprung.** Rendite/Vola bleibt ueber die ganze
   Reihe zwischen 1,93 und 2,06 — bei echter Vola-Streuung (BTC 12,4 gegen DOGE 22,7).
   Die These „bei breiter Streuung zahlt sich der Tilt aus" ist damit **widerlegt**,
   nicht bestaetigt.
3. **Wofuer es trotzdem taugt:** nur diese Regel bringt den Drawdown eines
   Krypto-Depots von -21 % auf -11 %. `normalized` kann das konstruktiv nicht, weil es
   immer das volle Budget einsetzt — und schneidet hier mit 1,93 sogar am schlechtesten
   ab.

**Daraus umgesetzt:** die Profilseite warnt jetzt, wenn mehr als die Haelfte der Auswahl
an der Klammer haengt (`risk.sizing_saturated`), und nennt typische Vola gegen Ziel. Ohne
diesen Hinweis waere „konservativ und ausgewogen liefern dasselbe" ein stiller Fehler.

---

## Fix: "[BUY-ERROR] name 'trendScore' is not defined" im Asset Viewer (2026-09-13)

Die gespeicherte Buy-Formel `(trendScore>55) …` brach im Chart, sobald der
`prof`-Oszillator nicht ausgewaehlt war. Ursache ist eine Luecke im Versprechen
„gleiche Spaltennamen live und im Backtest": in `asset_simulation` stehen die
Spalten immer, im Live-Frame nur, solange das erzeugende Indikatormodul aktiv ist.
Dieselbe Klasse Fehler gab es vorher schon mit `overallValueTrend` (ovt), dort nur in
`market_overview_page` umgangen (leere Queries), nicht behoben.

**Behoben in `fetch_data.py`:**
- `indicators_for_expressions(expressions, selected)` liest die Tokens einer
  Buy/Sell-Formel und liefert die noch nicht aktiven Indikatoren, deren Spalten sie
  referenziert. Quelle ist `asset_perf2.INDICATOR_BACKFILL_MAP` (lazy importiert,
  einmal gecacht, `ohlc` ausgenommen) plus ovt (`overallTrend`,
  `overallValueTrend`, Praefix `ovtEma`). Faellt der Import aus, bleiben wenigstens
  die Profil-Spalten abgedeckt.
- `FetchData.fetch_data` rechnet diese Indikatoren **mit, zeichnet sie aber nicht** —
  sie kommen in eine lokale Liste, nicht in `self.indicators`.
- **`atr` gab es live gar nicht** (nur `fill_pdict` schreibt die Spalte). Der Ausdruck
  von der Risikoprofil-Seite `(atr / close <= …)` waere also der naechste Fehler
  gewesen. Jetzt als leichter Helfer neben `log_return`, ueber `Prof.atr_series` —
  dieselbe Formel wie die Engine, ein Test vergleicht beide.

**Verifiziert** gegen eine Kopie der DBs (TradingDB auf Scratch, damit ein
Yahoo-Fallback nicht in Produktion schreibt): ^GDAXI mit genau den Oszillatoren aus dem
Screenshot (ewo, rsi) und kurts gespeicherten Formeln — keine Fehlermeldung,
`trendScore`/`riskScore`/`atr` vorhanden, 39 Kaufsignale im Jahr, letzter Close
25.568,56 wie im Chart.

---

## ATC kausal (2026-09-13)

**Befund.** `Atc` legte EINEN Regressionskanal ueber den ganzen Frame und schrieb
dessen Gerade in die Spalten. Jeder vergangene Balken bekam damit einen Wert aus
einem Fit, der die spaeteren Balken schon kannte — im Chart **und** in den
gespeicherten Daten: `process_symbol` rechnet die Indikatoren einmal auf 2 Jahren
und liest sie danach nur zeilenweise aus, `/backfill:atc` sogar einmal auf 10 Jahren.
Gemessen an `asset_simulation_2024/2025` (SAP.DE, AAPL, ALV.DE): 98,8-99,6 % der
Schritte in `atc_top_high` exakt geradlinig, Abweichung vom tagesaktuellen Kanal im
Median 3-40 %.

Folge fuer kurts Sell-Formel `(High>=atc_top_high)&(rsi>=72)&(Low>atc_mid_high)`:
Chart ^GDAXI 1 Jahr **0** Treffer, im Tagesbetrieb (Kanal jeden Tag neu) **16**.
Ueber 31 Werte im Tagesbetrieb Ø 15 Treffer je Wert/Jahr, alle haben ausgeloest.

**Umbau in `tradinglib/indicator/atc.py`:**
- Jede Spalte (`atc_{top,mid,bot}_{high,low,zero}`, `atc_width[_pct]_*`) traegt je
  Balken den letzten Punkt des Kanals ueber die **nachlaufenden `lookback` Balken**
  (neuer Parameter, Default 252), mit denselben Anker-Regeln wie vorher.
- Geschlossene Kleinste-Quadrate-Loesung ueber Praefixsummen statt sklearn je Balken;
  Nullsteigungs-Suche je Balken vektorisiert. 10 Jahre Tageskurse 0,30 s.
  `use_exp_weight` hat keine Praefixsummen-Abkuerzung und faellt auf den (langsamen)
  sklearn-Pfad zurueck.
- **Tagescharts laden die volle lokale Historie nach** (wie `fps`/`prof`), gekappt auf
  `lookback` Balken vor dem ersten Chartbalken — sonst bekaemen die ersten Chart-Balken
  Kanaele ueber eine Handvoll Balken und andere Zahlen als der Backtest. 1-Jahres-Chart
  0,12 s. **Intraday- und Wochenframes** werden auf ihren eigenen Balken gerechnet.
- **Gezeichnet wird weiter der heutige Kanal als Gerade** (`self.channels`), die
  Beschriftung ebenso. Eine Linie durch die kausalen Spalten waere ein Zickzack, weil
  jeder Punkt aus einem anderen Fit stammt.
- Der Wert am **letzten Balken ist unveraendert**, solange der Frame den Lookback
  abdeckt; nur die Historie aendert sich. **Sichtbare Aenderung:** laengere Charts
  (2 Jahre, Intraday mit vielen Balken) zeigen den Kanal nur noch ueber hoechstens
  `lookback` Balken.

`atc_mid_high` steht jetzt auch in `INDICATOR_BACKFILL_MAP['atc']` und im pdict — die
Chart-Variante der Sell-Formel lief bisher nur live, nie im Backtest.

**Tests:** der Test, der die konstante Breite der SPALTE festschrieb, war genau das
alte Verhalten und prueft jetzt den gezeichneten Kanal. Neu: Zukunft abschneiden aendert
keinen vergangenen Wert; jeder Balken == frischer sklearn-Fit auf seinem eigenen
Fenster; geschlossene Loesung == LinearRegression; letzter Balken unveraendert;
Intraday bleibt Intraday.

**Nachweis am gemeldeten Fall** (DB-Kopie, ^GDAXI 1y, ewo+rsi, kurts Formeln):
Sell-Bedingung roh 17 Tage (vorher 0), 5 Verkaufsmarker (vorher 0). Die Kaufmarker
fallen von 39 auf 34 — die Buy-Formel trifft weiter an 39 Tagen, aber an 5 davon
steht jetzt ein Verkauf: bei offener Position hat ein Sell auf demselben Balken
Vorrang (`BuySellSignalGenerator.apply_signals`).

**ERLEDIGT 2026-09-14:** `/backfill:atc /force` ueber aktuelles Jahr, `_all` und
2020-2025 (13.09. 15:16 bis 14.09. 02:14, 31.015 Ticker-Laeufe). Danach je DB 97,9-99,6 %
der Zeilen mit `atc_mid_high`; noch geradlinige `atc_top_high`-Reihen nur 3-50 je DB,
fast ausschliesslich Ticker **ohne lokale Tageskurse** („no such table: day_data" —
nicht neu berechenbar), dazu Einzelfaelle wie DAY/KAR (Uebernahme/Umbenennung).
Vorheriger Hinweis zur Einordnung: die gespeicherten ATC-Werte waren die
alten, nicht kausalen. Erst `python asset_perf2.py /backfill:atc /force` (je Jahr mit
`/year:YYYY`, dazu `/all`) bringt den Backtest auf denselben Stand wie den Chart.
Ueberschreibt bestehende Werte → Backtest-Ergebnisse ATC-basierter Formeln aendern sich.

---

## Neu in dieser Session (2026-10-18) — Minervini: Datengrundlage und Trend Template

### Schritt 1 — Fundamentaldaten point-in-time
- `tradinglib/fundamentals_quarterly.py`: Tabelle `fundamentals_quarterly` (je Ticker/Quartal,
  Meldedatum echt aus `earnings_dates` oder Quartalsende + 75 Tage = `estimated`), erster
  gemeldeter Wert gilt. `get_asset_info.py` holt faellige Quartale im Sonntagslauf mit.
  Erstbefuellung 2026-10-18: 95.989 Quartale, 4.594 Ticker, 96 % echte Meldedaten,
  4.145 Ticker mit >= 8 Quartalen.
- `fundamentals_history`: marketCap/enterpriseValue nicht mehr verfolgt, Leerverkaufsfelder neu,
  Backup vom 02.08.2026 per `/import:` vor den Reihenbeginn gesetzt.
  **Werte je Aktie sind nicht split-bereinigt** (BRCC 1:10) — beim Lesen korrigieren.

### Schritt 2 — Trend Template (`tradinglib/minervini.py`, Indikator `mtt`)
Spalten: `mtt_sma150`, `mtt_slope200` (% ueber 21 Balken), `mtt_high52`/`mtt_low52`
(Schlusskurse, 252 Balken), `mtt_rs_raw` (0,4·r63 + 0,2·r126 + 0,2·r189 + 0,2·r252),
`mtt_score` (0..7), `mtt_pass` (alle sieben), `mtt_rs` (RS-Rating 1..99).
Volle Vorlage als Formel: `(mtt_pass == 1) & (mtt_rs >= 70)`.

- **RS-Rating ist querschnittlich** und wird nach jedem asset_perf2-Lauf und nach
  `/backfill:mtt` von `minervini.update_rs()` geschrieben (vor dem Notifier). Vergleichsgruppe
  = alle ^-Indexmitglieder **derselben Handelswaehrung** (USD 2.398, JPY 225, EUR 219, ...);
  Nichtmitglieder werden auf deren Skala eingeordnet, ohne sie zu veraendern. Maerkte mit
  < 50 Mitgliedern (CHF: 19) bekommen kein Rating. 0 = nicht berechnet.
- Live liest der Indikator `mtt_rs` aus den Sim-DBs (ein neuer Balken traegt das letzte Rating);
  die sieben Einzelbedingungen rechnet er selbst auf der vollen lokalen Tageshistorie, deshalb
  live == gespeichert (geprueft an AAPL auf einer DB-Kopie).
- `lyHigh`/`lyLow` sind **kein** 52-Wochen-Fenster — fuer das Template `mtt_high52`/`mtt_low52`.
- Bestandsdaten: `python asset_perf2.py /backfill:mtt /force` (+ `/all`, `/year:YYYY`),
  gelaufen 2026-10-18 fuer aktuelles Jahr, `_all`, 2020-2025 (nicht etp), 8-19 min je DB;
  96-98 % der Zeilen mit Rating, gespeichert == live (0 Abweichungen in ~4.200 Stichproben).
  Template inkl. RS >= 70 erfuellt: 21 % der Zeilen 2021, 20 % 2024, 18 % 2026.
- Naechster Schritt: messen (score_eval je Jahr), bevor irgendetwas davon als Signal gilt.

### Schritt 3 — Messung: das Trend Template bringt in unseren Daten keinen Vorsprung (2026-10-19)

2020-2026, nur Zeilen mit RS-Rating (4,75 Mio. Zeilen, 3.556 Ticker), brutto, Universum =
heutige Indexmitglieder (Ueberlebensverzerrung).

**Filter gegen das Universum** (Vorsprung in Prozentpunkten, 21 / 63 Tage):

| Filter | Anteil | 21 T | Jahre positiv | 63 T | Jahre positiv |
|---|---|---|---|---|---|
| A: `mtt_pass==1 & mtt_rs>=70` | 16 % | -0,15 | 3/7 | -0,32 | 2/7 |
| nur Template (7 Bedingungen) | 22 % | -0,12 | 3/7 | -0,24 | 3/7 |
| nur `mtt_rs >= 70` | 30 % | +0,20 | 3/7 | +0,53 | 5/7 |
| nur `mtt_rs >= 90` | 10 % | +0,52 | 4/7 | +0,75 | 5/7 |
| A + neues 52W-Schlusshoch | 2,7 % | -0,40 | 1/7 | -0,69 | 2/7 |
| B: A + Ausbruch + Volumen | 0,5 % | -0,07 | 3/7 | -0,79 | 1/7 |
| Referenz `close>sma200 & sma50>sma200` | 48 % | -0,14 | 3/7 | -0,12 | 3/7 |

IC `mtt_rs` 0,012 (21 T) / 0,020 (63 T), `mtt_score` 0,013 / 0,022 — kaum messbar.
`mtt_score` 0..7 ist bei der Rendite **nicht monoton** (Score 0 am besten: Mean Reversion +
Ueberlebende), beim Drawdown schon (-8,2 % -> -6,1/-6,4 %): wie `trendScore` ein Ruhe-Filter,
keine Renditequelle. Innerhalb der Risikostufen bleibt A bei -0,51..+0,16 pp.

**Trades** (Einstieg naechster Schluss, Ausstieg `((close<sma50)&(relvol_ratio>=1.2))|(mtt_score<=4)`
oder 8 % Stop, eine Position je Ticker; "vs Markt" = gegen das gleichgewichtete Universum ueber
dieselben Tage):

| Einstieg | Trades | Treffer | Ø | PF | Haltedauer | Ø vs Markt | Jahre vs Markt positiv |
|---|---|---|---|---|---|---|---|
| A | 36.620 | 34,3 % | +1,64 % | 1,44 | 37 d | -0,11 % | 1/7 (nur 2025) |
| B | 7.939 | 32,9 % | +2,01 % | 1,37 | 48 d | -0,15 % | 2/7 (2020, 2025) |
| A + 52W-Hoch | 16.727 | 35,2 % | +1,94 % | 1,43 | 50 d | -0,25 % | 1/7 |
| Trend-Referenz | 210.846 | 41,4 % | +0,60 % | 1,34 | 14 d | -0,10 % | 2/7 |

Der PF > 1 ist der steigende Markt, nicht das Template. 2022 verliert jede Variante deutlich
(PF 0,41-0,52). **Fazit:** A und B nicht als Kaufsignal verwenden. Einzig `mtt_rs >= 90` zeigt
einen kleinen, nicht stabilen Vorsprung (63 T: 5/7 Jahre, 2026 bisher -3,2 pp) mit tieferem
Drawdown. Die Nachrechnung hat bestehende Daten nachweislich nicht veraendert (Vergleich gegen
die Sicherungen: gleiche Zeilenzahl, 0 geaenderte Zeilen ausserhalb `mtt_*`).

### Schritt 4 — VCP gemessen: kein belastbarer Vorsprung (2026-10-19)

Gemessen mit einer kausalen VCP-Erkennung (Zickzack mit ATR-Schwelle 3-8 %, Basis =
hoechstes bestaetigtes Hoch der letzten 325 Balken, 2-6 Ruecksetzer, jeder hoechstens so
tief wie der vorige, erster <= 40 %, letzter <= 10 %, Ausbruch = Schluss ueber dem Pivot
bei >= 1,4x Volumen). **Nach der Messung auf Wunsch nicht implementiert** — das Modul
wurde wieder entfernt, es gibt keine `vcp_*`-Spalten.

Messung auf lokalen Tageskursen, 3.420 Ticker mit RS-Rating, Einstiege seit 2020,
2.360 VCP-Ausbrueche; "vs Markt" = gegen das gleichgewichtete Universum ueber dieselben Tage.

| Einstieg (Ausstieg: 63 Balken oder 8 % Stop) | Trades | Ø vs Markt | Jahre positiv |
|---|---|---|---|
| Referenz: Template + 52W-Schlusshoch + Volumen, ohne VCP | 14.767 | -0,39 % | 2/7 |
| VCP-Ausbruch | 2.135 | -0,59 % | 2/7 |
| + Template | 1.543 | -0,59 % | 2/7 |
| + RS >= 70 | 1.190 | -0,25 % | 2/7 |
| + Volumen-Ruecklauf (dry-up) <= 0,8 | 371 | +0,79 % | 5/7 |
| + letzte Kontraktion <= 6 % | 889 | -0,92 % | 3/7 |
| + mind. 3 Kontraktionen | 512 | -0,63 % | 3/7 |

Mit den anderen beiden Ausstiegen (Schritt-3-Regel bzw. `close < sma50`) gleiches Bild.

**Der Dry-up-Effekt haelt der Gegenprobe nicht stand:** t-Wert ~1 (ueber Monate ~0,1-0,6),
nicht monoton (dry-up <= 0,6: -0,49 %), ohne die 10 besten Trades -1,46 %, positiv nur
ausserhalb der USA (KS/HK/T), US -0,13 %. **Belastbar ist nur die Gegenrichtung:** Ausbrueche,
bei denen das Volumen in der letzten Kontraktion NICHT zurueckging (dry-up > 1,2), liegen
bei -2,44 % gegen den Markt (t -2,7 / -3,0 ueber Monate, 6 von 7 Jahren negativ) — als
Ausschlussfilter brauchbar, als Kaufsignal nicht.

**Fazit der Minervini-Linie:** Weder Template noch VCP schlagen in diesem Universum den
gleichgewichteten Markt. Einschraenkungen: Universum = heutige Indexmitglieder
(Ueberlebensverzerrung hebt den Vergleichsmassstab), brutto, Ausstiege vereinfacht
(keine Teilverkaeufe/Nachkaeufe wie bei Minervini).

---

## sup und wkTrend kausal (2026-10-30)

- **`sup_support`/`sup_resistance`**: wieder rollierendes 21-Balken-Tief/-Hoch inkl. aktuellem
  Balken (Revert von a16220f). Vorher ein Skalar je Ticker-Jahr in den nachgerechneten DBs
  (2026: Jan-Mai 0-7 % der Zeilen kausal). `_wk`/`_mo` ueber `indicator.support_resistance_htf`,
  im Tageslauf und in der Nachrechnung aus derselben Funktion (`asset_perf2.sup_htf_series`).
- **`wkTrend`**: Schluss des Tages gegen den Schluss der letzten **abgeschlossenen** Woche
  (`asset_perf2.wk_trend_series` = `indicator.trend_pct_columns`, = Chart-Definition). Vorher trug
  der Montag-datierte Wochenbalken in 99 % der nachgerechneten Zeilen schon den Freitagsschluss.
  Nachrechnung: `/backfill:trend` (kein Indikatormodul, `NON_INDICATOR_BACKFILL`).
- Nachrechnung `python asset_perf2.py /backfill:sup,trend /force` je DB (2020-2025 sofort,
  aktuelles Jahr/_all/ETP nur ausserhalb der Scheduler-Laeufe — die laden die DB in den Speicher
  und schreiben sie ganz zurueck).
- `overallTrend`/`overallValueTrend` wurden nicht nachgezogen und am 2026-10-31 ganz entfernt (siehe unten).
- Folge fuer Backtests: Formeln mit `sup_support` oder `wkTrend` liefern andere (niedrigere)
  Ergebnisse als vorher; `close<=sup_support.shift(1)` ist kausal nur noch bei neuem 21-Tage-Tief erfuellt.

---

## overallTrend / overallValueTrend / ovt entfernt (2026-10-31)

Anlass: Messung 2020-2026 (Scratch `value_trend_clean.py`, `value_trend_pit.py`). Der Vorsprung
der Strategie "Value Trend ^2" kam ganz aus Vorausschau-Bausteinen des Scores (Snapshot-
Fundamentaldaten aus `asset_info`, `predictedHigh`, `macd_trend_wk`). Kausal nachgebaut ist die
Bedingung `overallValueTrend >= 1.1*overallTrend` auf 91-100 % der Zeilen erfuellt; auch echte
Quartals-EPS (KGV, EPS-Wachstum point-in-time aus `fundamentals_quarterly`) brachten keinen
stabilen Vorteil. Auf Wunsch komplett entfernt:

- **Engine** (`asset_perf2.py`): `Sum`, `score_df`, `rescore_db`, `OvtEmaUpdater`, `get_mo_trend`,
  `get_trend`, die Bewertungsbloecke in `fill_pdict`, Fast-Mode `/rescore` (auch aus `cli.py`).
  `predictedHigh/Low`, `roa`, `pctTargetHighPrice` werden weiter gespeichert (eigene Spalten).
- **Indikator** `tradinglib/indicator/ovt.py`, `HELP/ovt_*.html`, Hilfe-Tab "OVT-Indikator",
  Einstellung `ovt_smoothing`, `help_text.helptext_general`, Test `test_overall_score_semantics.py`.
- **UI**: Standard-Sortierung ist jetzt `sortino` (Kandidaten, Sektor-Aktien, Marktlage "Beste je
  Sektor", Performance, All Assets, Strategy Finder). Kennzahlen-Tab ohne Value/Overall-Trend und
  ohne OVT-Rang im Sektor. Markt-Karte ohne OVT als Farbe/Groesse. Multi Strategies ohne
  "Gesamttrend". Pine-Export: `_UNSUPPORTED` ist leer, die Spalten gelten als unbekannt.
- **Daten**: Spalten per `DROP COLUMN` aus allen `asset_simulation_*.db` (+ Altdateien
  `asset_simulationall.db`, `asset_performance[_].db`). Sicherung nur der Spalten (ticker, Date,
  Scores) in `database/ovt_columns_backup_20261031.db`.
- **config.db** (Sicherung `config.db.bak-20261031-ovt`): Score-Bedingung aus den Buy-Formeln von
  kurt/admin/None entfernt ("Value Trend ^2" kauft jetzt nur nach ATC-Unterband + ewo [+ close>Open]),
  Kommentarblock in `kurt:multi_transactions` entfernt, 3 Eintraege aus `kurt:sf_formula_history`,
  `ovt` aus `admin:oszilator`/`kurt:oszilator_no_plot`, `*:ovt_smoothing` geloescht.
  `SystemConfig.transactions` (Default fuer neue Nutzer) ist jetzt leer.
- Messwerte in aelteren Abschnitten dieses Dokuments, die die Scores nennen, sind Historie.

---

## Batch-Download in get_asset_data (2026-11-04)

**Gemessen vor dem Umbau** (12 Ticker, Scratch-Kopien): bei den echten Scheduler-Jobs
(`1m:2d`, `60m:2d 1d:1mo`) waren **79-85 % der Laufzeit feste Pausen** (0,5 s + 1 s je Ticker
plus 0,8 s je Intervall in `save_all_intervals`), ein Yahoo-Einzelabruf dauert nur ~0,3 s.
Hochgerechnet lief z. B. `YAHOO_M_DATA_MEMBER_EUROPE` (334 Ticker, alle 5 min geplant)
~16 min je Lauf. Achtung beim Nachmessen: `time.sleep` NICHT global patchen — yfinance
wartet intern mit `time.sleep(0.01)` auf seine Threads, eine Attrappe laesst es leerlaufen
und blaeht die gemessene Netzzeit um das Zehnfache auf.

**Umbau:**
- `ticker_tools.batch_download(tickers, interval, period)` — ein `md.download` fuer eine
  Ticker-Gruppe, zerlegt in `{ticker: frame}`. Zeitfenster aus `StockDataSaver.download_window()`
  (aus `fetch_data_dl` ausgelagert, beide Pfade fragen exakt dasselbe Fenster an), Zuschnitt aus
  `shape_download()`. Nur im Batch werden reine NaN-Zeilen verworfen (Union-Index anderer Boersen);
  der Einzelpfad speichert weiter genau, was der Provider liefert.
- `save_all_intervals(..., prefetched={interval: frame})` — vorgeholte Intervalle ohne eigenen
  Abruf und ohne 0,8-s-Pause; Split-Erkennung (`_stale_scale`), Daily-Resample-Fallback und
  Failed-Liste laufen unveraendert.
- `get_asset_data.py`: `/batch:N` (Default 50, `cli.parse_args`), nur bei Provider `yahoo`
  (`provider_supports_batch()`). Fehlt ein Ticker in der Antwort → Einzelpfad mit den alten
  Pausen. Antwortet eine ganze Gruppe nicht → einmal 20 s warten; bleibt sie leer, gilt sie als
  "keine Daten" (z. B. `1m:2d` Montag vor Boersenoeffnung) statt jeden Ticker einzeln zu fragen.
  `/batch:1` = alter Pfad.

**Verifiziert** mit dem echten Skript auf zwei DB-Kopien (60 Ticker aus DAX/FTSE/IBEX/SPX/
N225/HSI + Indizes, FX, Krypto): `60m:2d 1d:1mo` 228 s → 18 s, `1m:2d` 171 s → 25 s. Ueber gut
1 Mio. verglichene Zeilen keine fehlenden/zusaetzlichen Zeilen, Preise identisch; Abweichungen
nur beim Volumen heutiger Stundenkerzen — Yahoo korrigiert die zwischen zwei Abrufen, ein
Einzelabruf danach lieferte dieselben Werte wie der Batch. Gleiche Fehlschlaege in beiden Pfaden
(SDR.L). Tests: `tests/test_batch_download.py`.

**Nicht gemacht:** Inkrementeller Abruf ab letztem gespeicherten Datum — die Jobs geben ohnehin
kurze Zeitraeume vor, und `1d:max` muss fuer die Split-Bereinigung voll laden. Ob Yahoo bei
3.000+ Tickern (ETP-Job) mit 50er-Gruppen drosselt, ist erst im Betrieb zu sehen; dann `/batch:`
verkleinern.

## Edge Scores / COT-Scorecard — EdgeFinder-Light, Stufe 1 (2026-11-11)

Eigene Light-Version eines EdgeFinder-artigen Bias-Tools; Stufe 1 = COT-Daten.

- `tradinglib/cot_data.py` — Abruf CFTC Public Reporting API (Socrata, Datensatz `6dca-aqww`
  "Legacy – Futures only", ohne Key), Speicherung in `database/cot.db` (`cot_weekly`,
  `cot_meta`), Historie ab 2018, 20 Maerkte (8 FX-Hauptwaehrungen + MXN, Rohstoffe, Indizes,
  UST10Y, BTC). Kennzahlen je Woche (Non-Commercials): Long %, Δ Long % (Pp), Netto, Δ,
  COT-Index (52 W). Score −3…+3 = Positionierung (Long %) ±2 + Dynamik (Δ Long %) ±1;
  Paar-Score = Basis − Quote. `ensure_fresh()` laedt nach, sobald Stichtag+10 Tage erreicht
  ist (Retry-Sperre 6 h). CLI: `python -m tradinglib.cot_data [/full]`.
- `tradinglib/edge_scores_page.py` — Sammelseite **Edge Scores** (`?edge=true[&card=KEY]`,
  Sidebar Markt, Sidebar-Item/Startseite `edge_scores`). Layout wie Strategy Finder
  (`st.columns([1, 0.1, 4])`): links eigenes Untermenue, rechts die Scorecard. Neue Scorecards
  nur in `CARDS` eintragen (key, Locale-Key, Icon, Renderer `fn(username, side)`); Renderer
  `None` = als "geplant" deaktiviert angezeigt (aktuell macro, trend, total). Auswahl in
  `st.session_state['_edge_card']`, schlaegt den URL-Parameter. Alter Link `?cot=true` -> COT.
- `tradinglib/cot_page.py` — COT-Scorecard: Tabs Scorecard, Forex-Paare, COT-Historie (Chart wie
  EdgeFinder), Methodik. `render(side=)` legt den Aktualisieren-Knopf ins Untermenue.
  Locale-Keys `cot.*`, `edge.*`, Hilfe `HELP/cot_page(_en).html`.
- Verifiziert: Zahlen identisch mit EdgeFinder-COT-Tabelle (USD 20.10.2026: 32.422/17.378,
  Δ −174/−2.299, Long 65,10 %, +2,75). EdgeFinder datiert auf den Freitag (Veroeffentlichung),
  wir zeigen Stichtag (Di) + Veroeffentlicht. Tests: `tests/test_cot_data.py`.
- **Offen (naechste Stufen):** Makro-Komponente (FRED/ECB: CPI, PMI, Arbeitsmarkt, Zinsen),
  Trend + Saisonalitaet aus lokalen Kursen, Gesamt-Score je Asset; Scheduler-Job freitags;
  Schwellen per Backtest kalibrieren (bisher erste Naeherung).

### Edge Scores Stufe 2 — Makro-Scorecard (2026-11-11)

- `tradinglib/macro_data.py` — je Waehrung (USD, EUR, GBP, JPY, CHF, CAD, AUD, NZD) fuenf
  Indikatoren, alle **ohne API-Key**: Leitzins + Inflation J/J von der **BIS-Originalschnittstelle**
  (`stats.bis.org/api/v2`, CSV), Arbeitslosenquote ueber **FRED `fredgraph.csv`** (OECD-Reihen),
  BIP Q/Q und Fruehindikator CLI von **OECD SDMX**, Euroraum-Arbeitslosigkeit/-BIP von **Eurostat**.
  Speicher `database/macro.db` (`macro_obs`, `macro_meta`, ab 2015); jede Quelle einzeln, Fehler
  je Quelle in `macro_meta.err_<ind>`. Nachladen hoechstens 1x/Tag (`ensure_fresh`, Retry-Sperre 6 h).
  CLI `python -m tradinglib.macro_data`.
- **Fallen beim Quellenaufbau (verifiziert 2026-11-11):** DBnomics-Spiegel der BIS endet 2025-06
  (veraltet, nicht nutzen). FRED-Reihe Euroraum-Arbeitslosigkeit `LRHUTTTTEZM156S` endet 2023.
  Euroraum heisst bei Eurostat seit Bulgariens Beitritt **EA21** (`une_rt_m`), EA20 liefert dort nichts;
  `_EA_CODES` probiert der Reihe nach. OECD-CLI gibt es nicht fuer CHE/NZL, EUR ueber `G4E`.
  CHF/NZD-Arbeitslosigkeit und AUD-Inflation sind Quartalsreihen (Δ = Vorquartal).
- Score −6…+6: Leitzins vs. Median ±1 + Zinsaenderung 6 M ±1, Inflationstrend 3 M ±1 (steigend = +,
  Zinsdifferenz-Logik), Arbeitslosigkeit 3 M ±1 (fallend = +), BIP Q/Q ≥0,5 % / <0 % ±1,
  CLI >100 steigend / <100 fallend ±1. Paare ueber `cot_data.pair_bias(card, strong=6, bias=3)`.
- `tradinglib/macro_page.py` — Karte in Edge Scores (Tabs Scorecard, Forex-Paare, Verlauf, Methodik).
  **st.dataframe-Fallen:** doppelte Spaltennamen ("Δ 3 M" fuer Inflation und Arbeitslosigkeit)
  ueberschreiben sich im Dict → unsichtbares `\u200b`-Suffix; NaN in gestylten Zahlenspalten
  erscheint als "None" (na_rep wird ignoriert) → Zellen selbst als Text formatieren, Farben aus den
  Zahlen. Beides per Test abgesichert (`tests/test_macro_data.py`).
- Ueberschriften: `edge_scores_page.title()` fuer Untermenue und alle Karten (gleiches Element, kein
  oberer Margin) — vorher standen h4 und `st.subheader` versetzt.

### Edge Scores Stufe 3 — Trend & Saisonalitaet (2026-11-12)

- `tradinglib/trend_data.py` — dieselben 20 Maerkte/Keys wie COT. Kurse **nur lesend** aus den
  lokalen `yf_<TICKER>.db` (`$TradingDB`, `mode=ro`); fehlt eine Reihe oder ist sie > 7 Tage alt →
  `market_data.download(force_remote=True)` (schreibt nichts in die DBs). FX gegen USD aus lokalem
  Kreuzkurs gegen EUR × EURUSD (JPY/CHF/CAD/AUD/MXN/BTC), NZDUSD und CL=F kommen von Yahoo
  (lokal nicht vorhanden; WTI faellt auf BZ=F zurueck). `^GSPC` lokal veraltet → `^SPX`.
  UST10Y ueber `^TNX` mit `SIGN=-1` (steigende Rendite = fallender Anleihekurs).
- Score −4…+4: Schluss vs SMA200 ±1, SMA50 vs SMA200 ±1, 63-T-Rendite >+1 %/<−1 % ±1,
  Saisonalitaet Folgemonat (30 Kalendertage, letzte 10 Jahre, mind. 7) ±1 nur bei Trefferquote
  ≥70 %/≤30 % mit passendem Ø. **Saison bewusst nur ±1** — mit ±2 hob sie bei Silber 11/2026 einen
  klaren Abwaertstrend (−3) auf "neutral" auf.
- `tradinglib/trend_page.py` — Karte (Scorecard, Forex-Paare, Chart mit SMA50/200 + Ø-Jahresverlauf,
  Methodik), Cache je Tag (`st.cache_data`). Tests `tests/test_trend_data.py`.

### ERLEDIGT 2026-11-12: COT-Positionierung relativ statt absolut

Silber war am 03.11. in der COT-Karte "stark bullish" (+3), obwohl Kurs, Markov-Regime und Trend-Karte
bearish sind. Ursache: Positionierung wird an **absoluten** Long-%-Schwellen (60/52,5/47,5/40) gemessen.
Spekulanten sind in Edelmetallen strukturell long (Median 2018-2026: Silber 68,9 %, Gold 78,9 %;
Silber 76 % aller Wochen ≥ 60 %) → fast immer +2, egal ob sie gerade abbauen. Der COT-Index (Silber 6 =
Netto-Position nahe 52-W-Tief) zeigt das Gegenteil.
**Umgesetzt:** `long_rank` = Perzentil-Rang des Long-% in den letzten 156 Wochen (mind. 52, inkl.
aktueller Woche, kausal; `cot_data.rolling_rank`), Punkte ≥80/≥60/≤40/≤20 → +2/+1/−1/−2. Spalte
"Rang 3J" in der Karte. Ergebnis 03.11.2026: Silber +3 → −1 (Rang 14), Gold +1 → 0, CHF −1 → +3
(39 % long, fuer den Franken aber Rang 95), EURUSD bleibt staerkstes einiges Setup.
Nebenbei behoben: `replace(0, pd.NA)` bei konstanter Netto-Position (Spanne 0) liess
`.astype(float)` crashen → `float("nan")`.
- **Erweitert 2026-11-12:** `trend_data.EXTRA_MARKETS` — 16 weitere Aktienindizes (Gruppe
  `indices_world`: DAX, MDAX, Euro Stoxx 50, FTSE, CAC, IBEX, SMI, FTSE MIB, AEX, Nikkei, Hang Seng,
  ASX 200, KOSPI, Bovespa, TSX, Nifty) und 7 Kryptos (ETH, SOL, XRP, BNB, DOGE, TRX, XMR; Gruppe
  `crypto`, aus `<C>-EUR` × EURUSD). **Nur in der Trend-Karte**, nicht im Gesamt-Score (keine
  COT-/Makrodaten). Lokal fehlend → Yahoo: FTSEMIB.MI, ^AEX, ^GSPTSE, ^NSEI. Regel in `price_series`:
  ist die lokale Reihe bei direkten Kursen zu kurz fuer 10 Saison-Jahre (`^SSMI` lokal erst ab 2023),
  wird die laengere Yahoo-Reihe genommen; bei Kreuzkursen nicht (Yahoo hat dieselbe Historie).
  Erstberechnung ~15 s (Yahoo), danach Tages-Cache.

### Edge Scores Stufe 4 — Gesamt-Score (2026-11-12)

- `tradinglib/total_data.py` — `combine(cot, macro, trend)`: je Komponente normiert (COT /3, Makro /6,
  Trend /4), Gesamt = 10 × Mittel der **vorhandenen** Komponenten (−10…+10, gleichgewichtet), Bias ab
  ±2, stark ab ±5. Makro nur fuer die 8 Hauptwaehrungen. `agree` = alle vorhandenen Komponenten
  gleiches Vorzeichen, keine 0 (mind. 2). `pair_setups()` → Paare (−20…+20, strong 10, bias 4) mit
  Δ je Komponente.
- `tradinglib/total_page.py` — Tabs Top Setups (Default: nur einige), Uebersicht, Methodik. Nutzt die
  Caches der Einzelkarten (`cot_page._scorecard_cached`, `macro_page._scorecard_cached`,
  `trend_page._compute`). Δ-Farbe relativ zur Paar-Richtung (bei Short = negatives Δ gruen).
- Tests `tests/test_total_data.py`; alle vier Edge-Karten aktiv.

### Edge Scores Stufe 5 — Asset-Scorecard (2026-11-13)

- `tradinglib/asset_card_data.py` + `asset_card_page.py` — Karte `asset` in Edge Scores: ein Markt
  (alle 43 der Trend-Karte) mit Banner, Tacho (Gesamt −10…+10), Score-Tabelle, Panels Trend & Saison /
  COT / Makro / Technik-Details und Verlauf des Gesamt-Scores (26/52/104 Wochen, je Freitag).
- `total_of()` = `total_data.combine` fuer einen Markt (per Test gleich). Makro zaehlt nur fuer die
  8 Hauptwaehrungen; sonst US-Makro als Kontext (Panel ohne Farben, nicht im Score).
- **Verlauf kausal:** COT nach `release_date`, Trend auf gekuerzter Reihe, Makro nur mit Werten nach
  geschaetzter Veroeffentlichung (`PUBLICATION_LAG`: rate/cli 42 T, cpi/unemp 70 T, Q-unemp 160 T,
  gdp 120 T ab Periodenbeginn). Der heutige Punkt nutzt alle geladenen Makrowerte → identisch mit
  den Einzelkarten. Makro-Score je Datum wird ueber die Zeilenzahl der bekannten Werte memoisiert
  (sonst ~14 s je Markt, jetzt ~5 s, plus `st.cache_data`).
- Technik-Details (SMA 20/50/100/200, Vola 20 T mit Rang im eigenen Jahr, Ø Tagesbewegung 7/90 T)
  sind Kontext, nicht im Score. Nicht enthalten (keine freie Quelle): Crowd-Sentiment, Konsens/
  Ueberraschung, Kursziele. Hilfe `HELP/asset_card_page(_en).html`, Tests `tests/test_asset_card_data.py`.

### COT-Score gemessen: keine Vorhersagekraft (2026-11-13)

Scratch `cot_measure*.py`. 20 COT-Maerkte, 2019-2026, COT-Score ab Veroeffentlichung gegen Kurs der
folgenden 13 Wochen (in Marktrichtung).
- **Nicht ueberlappende 13-W-Fenster** (sauberer Test): IC ueber alle Maerkte −0,03 (2019-22) / +0,02
  (2023-26). Je Markt ~15 unabhaengige Fenster je Zeitraum (Standardfehler des IC ~0,27); nur 4 von 20
  Maerkten in beiden Zeitraeumen positiv (GOLD, NATGAS, UST10Y, RUT) = Zufallserwartung.
- **Jahresweise mit ueberlappenden Fenstern** wirkt COT fast ueberall kontraer — Artefakt: dort ist
  schon die vergangene 13-W-Rendite kontraer (IC −0,3 … −0,6), und die Positionierung folgt dem Kurs
  (Rang vs vergangene 13 W +0,25). Nach Herausrechnen bleibt nur CAD/Silber konsistent kontraer, nicht belastbar.
- 1 Woche zusaetzliche Verzoegerung kostet nur ~1 Pp Uebereinstimmung mit dem Kurs → Verzug ist nicht der Grund.
- Folge: eine Gewichtung je Markt waere Anpassung an Rauschen.
- **Entscheidung 2026-11-14: COT zaehlt nicht mehr** (`total_data.WEIGHT['cot']=0`, `SCORED` =
  Makro + Trend). COT bleibt als Spalte/Panel "(Kontext)" sichtbar, geht aber weder in Gesamt noch
  in `n` noch in "Einig" ein; `asset_card_data.total_of/n_components` folgen `tot.SCORED`.
  Folge: ausser den 8 Hauptwaehrungen ist der Gesamt-Score der reine Trend → Bias dort auf
  bull/bear gedeckelt ("nur Trend"). Stand 14.11.: BTC +2,5 neutral (Kurs unter SMA200).

### Edge Scores: Wochen-Verlauf per Scheduler (2026-11-14)

- `tradinglib/edge_history.py` + Wurzel-Skript `log_edge_scores.py`: Gesamt-Score und Komponenten
  (cot/macro/trend/total/bias/n) je Markt (alle 43) und **abgeschlossenem Freitag** in
  `<TradingDB>/edge_scores.db`, Tabelle `edge_weekly` (PK date+key). Kausal wie
  `asset_card_data.history` (Lauf "heute" = Samstag nach dem Freitag → Makro mit Veroeffentlichungs-Lag).
- Inkrementell je Markt ab letztem gespeicherten Freitag; leerer Markt → `BACKFILL_WEEKS=364`
  (ab 11/2019, alle Maerkte ~70-95 s). CLI `/weeks:N`, `/force`, `/key:A,B`, `/quiet`.
  Lesen: `edge_history.load(keys, since)` (read-only, leer ohne DB).
- Job `EDGE_SCORES_WEEKLY` Sa+So 12:00 (So = Nachholer, inkrementell), eingetragen in
  `scheduler.db` (id 36, Sicherung `scheduler.db.bak-20261114-104857`) und in `install.ps1`/`install.sh`.
  Erstbefuellung 2026-11-14 gelaufen: 15.652 Zeilen bis 2026-11-13.
- Noch nicht genutzt von der UI (Uebersicht/Asset-Scorecard rechnen ihren Verlauf weiter live).

### Marktumfeld (Index-Edge-Score) gemessen: als Kauf-Filter schaedlich (2026-11-14)

`tradinglib/edge_market.py` haengt jedem Titel den Edge-Gesamt-Score seines Index an (Freitags-Score
aus `edge_weekly`, Tag D = letzter Freitag <= D; Index-Prioritaet `INDEX_PRIORITY`, ^SDAXI/^TECDAX
ohne Edge-Markt). Bisher **nur Messwerkzeug** — keine Spalte in `asset_simulation`, nicht in asset_perf2.
Scratch: `edge_mkt_index.py`, `edge_mkt_stocks.py`.

- **Indexebene** (20 Indizes, 2019-2026, keine Ueberlebensverzerrung): bullishe Wochen (>= +2,5)
  13 W +1,93 %, bearishe (<= −2,5) +4,27 %; bull minus alle in 7/8 Jahren negativ. IC 13 W nicht
  ueberlappend −0,10 (2019-22) / −0,15 (2023-26). Der Score wirkt **kontraer**.
- **Titelebene** (score_eval, 2020-2026, 4,9 Mio. Zeilen mit Index-Score, Basis 1,12 %/21 T):
  `edge_market >= 2.5` −0,42 Pp (1/7 Jahre positiv), `>= 5` −0,45; `close>sma200 & Index bullish`
  −0,22 (2/7). Gegenrichtung `edge_market <= -2.5` +1,09 Pp/21 T, +1,87 Pp/63 T, 6/7 Jahre (2021 −1,8),
  Drawdown nicht geringer. Vorsicht: Bullenmarkt mit schnellen Erholungen (2020, 2022/23, 2025) +
  Universum = heutige Mitglieder → beguenstigt Mean Reversion.
- Folge: "nur kaufen, wenn der Index bullish ist" nicht verwenden. Ob die Spalte fuer kontraere
  Formeln gebaut wird, ist offen (Entscheidung Nutzer).

### Kreditaufschlaege (Geldbeschaffungskosten) gemessen: kein Score-Baustein (2026-11-14)

Frage: Gehoert ein Mass fuer Verschuldung/Finanzierungskosten in den Edge-Score?
- `tradinglib/credit_data.py` — FRED `BAA10Y` (Moody's Baa minus 10J-Treasury, taeglich ab 1986) und
  `BAMLH0A0HYM2` (HY-OAS; FRED gibt ICE-Reihen nur noch **3 Jahre** heraus → nur Kontext). Speicher
  `macro.db` Tabellen `credit_daily`/`credit_meta`, `ensure_fresh()` hoechstens 1x/20 h. Merkmale kausal
  mit 1 Tag Verzug (`known_at`): `rank3y` (Perzentil 756 Handelstage), `chg13` (Pp ueber 63 Tage),
  `score` −2…+2 (Rang <=20 %/>=80 % ±1, chg13 <=−0,20/>=+0,20 Pp ±1; Schwellen VOR der Messung fixiert).
  Noch von nichts in der App genutzt; kein Scheduler-Job.
- Messung (Scratch `credit_measure.py`, `credit_incr.py`, `credit_stocks.py`):
  - **Rendite:** S&P 500 1987-2026, 13 W nicht ueberlappend: IC Score +0,005 (SE 0,08); je Jahrzehnt
    −0,15 / **+0,36** (2000-09) / −0,11 / −0,30 → Vorzeichen kippt. 14 Indizes 2015-26 und Titelebene
    2020-26 (5,2 Mio. Zeilen) wirken kontraer: `credit <= -1` +2,76 Pp/21 T (6/6 Jahre), +5,51 Pp/63 T;
    `rank3y >= 0,8` nur in 2 Jahren vorhanden (2020, 2026) → wenige Krisen-Episoden, nicht belastbar.
  - **Risiko:** stark, aber weitgehend redundant zur bisherigen Vola. IC rank3y → Vorwaerts-Vola +0,44,
    → Drawdown −0,18. Ueber die Vola der letzten 13 W hinaus nur t +2,7 (Vola) / −2,2 (Drawdown),
    R² 0,16 → 0,20; in ruhigen Phasen (Vola <= Median) kein Zusatzsignal.
- Folge: **nicht** in Edge-/Gesamt-Score aufgenommen (kein stabiler Renditebeitrag; Risikoinformation
  liefert `risk_profile`/Vola schon). Allenfalls als Kontextanzeige denkbar.
- Firmenebene: `fundamentals_quarterly` erfasst seit 2026-11-14 zusaetzlich `ebit` und
  `interest_expense` (Yahoo `EBIT`, `Interest Expense`/`... Non Operating`; Spalten per ALTER TABLE
  automatisch nachgeruestet, Befuellung im Sonntagslauf). Yahoo zeigt nur ~5 Quartale → Zinsdeckung
  frueestens nach mehreren Quartalen messbar; bei Banken/Versicherern sinnlos.

### Turtle-Systeme im Strategy Finder gemessen (DAX, 2026-11-14)

Kein eigener Baustein noetig — als Formeln (rolling/shift laufen im Evaluator je Ticker):
S1 `close > High.rolling(20).max().shift(1)` / `(close < Low.rolling(10).min().shift(1)) | (close < sl)`,
S2 55/20 analog. `sl` = `stop_loss` am Kauftag = close − 2·ATR(14) → Turtle-2N-Stop (Pruefung zum Schluss).
Nicht abbildbar: Pyramidisieren, Short, S1-Skip-Regel, Intraday-Einstieg.
Messung headless mit der Finder-Engine (Scratch `turtle_dax.py`): ^GDAXI-Mitglieder (40, heutiger
Stand), 2020-01..2026-11, 15.000 EUR, 5 Plaetze, 0,1 % je Seite, Sortierung sortino, Signalfenster 1,
keine Halte-/Sperrfrist; Zufallsvergleich = gleiche Kaufdichte + Median-Haltedauer, 20 Laeufe.

| Variante | gesamt | normalized | Trades | Treffer | PF | Haltedauer | > Zufall | Jahre > DAX |
|---|---|---|---|---|---|---|---|---|
| S1 20/10 + 2N | +130 % | +103 % | 281 | 39 % | 1,60 | 29 T | 100 % (Median +57) | 4/7 |
| S1 ohne 2N-Stop | +134 % | +122 % | 268 | 40 % | 1,65 | 32 T | 100 % (Median +69) | 4/7 |
| S2 55/20 + 2N | +97 % | +106 % | 153 | 40 % | 1,59 | 48 T | 75 % | 3/7 |
| S2 + close>sma200 | +110 % | +97 % | 156 | 42 % | 1,78 | 49 T | 70 % | 3/7 |

DAX Buy&Hold +99,8 %. S1 haelt dem Zufallsvergleich stand, S2 nicht. Staerke in Abwaerts-/Seitwaerts-
jahren (2020 +42 vs +2,5; 2022 +3 vs −13), schwach in ruhigen Aufwaertsjahren (2023 +5 vs +19; 2026
−9 vs +9). Der 2N-Stop kostet leicht. Grenzen: Ueberlebensverzerrung (heutige 40 Mitglieder, DAX erst
seit 2021 mit 40), nur 20 Zufallslaeufe, Jahreszeilen = je Jahr frisch gestartet.

Nachtrag Chandelier-Stopp (gleiche Einstellungen; `CH = close < High.rolling(22).max().shift(1) - 3*atr`,
Naeherung, da "Hoch seit Einstieg" in Formeln nicht verfuegbar):

| Variante | gesamt | normalized | Trades | Treffer | PF | Haltedauer | > Zufall | Jahre > DAX |
|---|---|---|---|---|---|---|---|---|
| S1 Kanal + 2N + CH | +101 % | +85 % | 323 | 38 % | 1,46 | 26 T | 95 % | 3/7 |
| S1 2N + CH statt Kanal | +150 % | +119 % | 273 | 42 % | 1,78 | 32 T | 100 % | 3/7 |
| S2 Kanal + 2N + CH | +66 % | +73 % | 262 | 36 % | 1,31 | 28 T | 65 % | 4/7 |
| S2 2N + CH statt Kanal | +68 % | +76 % | 261 | 36 % | 1,33 | 28 T | 65 % | 4/7 |

Chandelier ZUSAETZLICH zum Kanal schadet bei beiden Systemen (frueherer Ausstieg). Als ERSATZ des
10-Tage-Kanals ist S1 gesamt am besten, aber nur 3/7 Jahre ueber dem DAX (2023 −5 vs +19), Vorsprung
kommt aus 2025/26 → bei sechs probierten Ausstiegen nicht belastbar besser als die Original-Regel.
Bei S2 verkuerzt CH die Haltedauer von 48 auf 28 Tage und nimmt dem System seinen Charakter.

### Edge-Score als Oszillator im Asset Viewer (2026-11-15)

- Indikator `tradinglib/indicator/edge.py` (Klasse `Edge`, Oszillator, automatisch entdeckt):
  `edge_total` (−10…+10), `edge_trend` (−4…+4), `edge_rs` (−2…+2, Einzeltitel), `edge_market`
  (Index-Score, Einzeltitel), `edge_macro` (nur 8 Hauptwaehrungen). Gezeichnet: Gesamt als
  Stufenlinie mit gruen/roter Flaeche, Linien bei ±2/±5 (Bias-Schwellen); Parameter
  `show_components` blendet die Komponenten skaliert auf −10…+10 ein.
- Rechenkern `tradinglib/edge_daily.py`: dieselben Regeln wie Scorecard-Tab/Edge Scores
  (`card_at`, `history_points`), aber **je Handelstag**. `trend_at` kostet ~15 ms/Tag →
  Kennzahlen (SMA50/200, 3-M-Rendite, 10-J-Saison, 13-W-Rendite) vektorisiert, Punkte ueber die
  unveraenderten `score_trend`/`score_season`. `tests/test_edge_daily.py` vergleicht Tag fuer Tag
  mit `trend_at`/`card_at`/`history_points` + Kausalitaet. 2-Jahres-Chart 0,02–1 s (Makro-Maerkte
  am langsamsten), Cache je (Ticker, Zeitraum, Tag).
- Kausal: Tag d sieht nur Kurse bis d; Makro mit Veroeffentlichungsverzug ausser am heutigen Tag.
  Volle lokale Tageshistorie, Zeitraum am letzten Chartbalken gekappt ('Stand per').
  Intraday-/Wochenbalken bekommen den Wert ihres Datums (ffill, wie `prof`).
- Abweichung zum Scorecard-Tab am Wochenende ist gewollt: der Tab rechnet auf das Kalenderdatum
  (Saisonfenster ab Sonntag), der Oszillator auf den letzten Handelstag (SAP.DE 15.11.: 10,0 vs 9,2).
- **Nur live:** keine Spalten in `asset_simulation`, nicht in `_EXTRA_COLUMN_INDICATORS` →
  `edge_total` in Buy/Sell-Formeln geht im Chart (Oszillator aktiv), nicht im Strategy Finder.

## Qualitäts-Score und Gewinnüberraschung (2026-11-16)

### Gewinnüberraschung gemessen, als Spalten `eps_*`
Messung (Scratch `surprise_measure.py`/`surprise_bh.py`/`surprise_analyze.py`, read-only): 80.858
Quartalsmeldungen seit 2020, 4.151 Ticker, echte Meldedaten aus `fundamentals_quarterly`. Einstieg =
Schluss des ersten Handelstags NACH dem Meldedatum, Vergleich = Kaufen-und-Halten-Mittel aller Ticker
derselben Börse über dieselben Tage (eine täglich neu gewichtete Benchmark ist nach unten verzerrt).
- Quintil der Überraschung je Quartal, 63 T, relativ zur Ø-Meldung: oben +1,18 Pp (t 3,0), unten −1,40
  (t −2,9), Abstand +2,59 Pp (t 4,5), 7/7 Jahre und 78 % der Monate positiv, monoton, wächst 21→63 T.
- Zwei negative Überraschungen in Folge: −1,51 % vs Markt / 63 T, 0/7 Jahre positiv (bester Ausschluss).
- Trefferquote überall < 50 % (Vorteil aus dem rechten Rand); Kursreaktion am Meldetag allein ohne Aussage.
- `tradinglib/earnings_surprise.py` + Indikator `eps` (Oszillator): `eps_surprise`, `eps_surprise_prev`,
  `eps_days` (Handelstage seit Meldung, 1 = erster Tag danach, **0 = keine Meldung**; Formeln mit
  `eps_days >= 1`). Kausal, nur `report_date_source='earnings_dates'`. In `INDICATOR_BACKFILL_MAP['eps']`,
  `process_symbol`, `fill_pdict`, Formelkatalog (Gruppe earnings, Beispiel `surprise`).
  Nachrechnung: `python asset_perf2.py /backfill:eps /force` (+ `/year:YYYY`, `/all`), gelaufen
  2026-11-16 für alle acht DBs. Abdeckung (Zeilen mit `eps_days > 0`): 2021–2026 83–87 %, 2020 nur 29 %
  — die Meldehistorie von Yahoo beginnt bei 2.372 von 4.389 Tickern erst im 4. Quartal 2020. Backtests
  vor Nov. 2020 sehen also fast keine Überraschungen (und das Messjahr 2020 bestand fast nur aus Q4).

### Qualitäts-Score (`tradinglib/quality_score.py`)
Zwölf Kriterien, 100 Punkte (Schema des Nutzers): ROE>15 % (8), op. Marge>15 % (9), Bruttomarge stabil
(8, letztes Jahr vs Ø Vorjahre ≥ −2 Pp), Nettoschulden/EBITDA<2,5 (10), Zinsdeckung>5 (8, TTM aus
Quartalen, sonst Jahr), Current Ratio>1,5 (7), CFO≥Gewinn (10), FCF 5 J. positiv (8), SBC<5 % Umsatz
(7), PEG<1,5 (10), FCF-Rendite>4 % (8, Währung umgerechnet), Konsens-Umsatzwachstum>8 % (7, sonst
rückblickend). Score = 100 × erreicht / verfügbar, ab 40 verfügbaren Punkten; Stufen 85/70/50.
Banken/Versicherer ohne Bilanz-/Cash-Kriterien. `quality_sector` = punktgewichteter Rang je Kriterium im
Sektor, `quality_pct` = dessen Perzentil über alle Aktien (fester Schnitt). Warnzeichen: leverage (>4),
interest (<1,5), cash_burn, losses, surprise (2× negativ, < 200 T alt).
- **Momentaufnahme, nicht gemessen und nicht messbar** (Historie erst ab 08/2026) → nur für die heutige
  Auswahl, NICHT in asset_simulation. Änderungen landen in `quality_score_history`.
- Speicher: `asset_info.db` Tabellen `quality_scores` (ersetzt je Lauf) und `quality_score_history`.
  Gerechnet am Ende jedes `get_asset_info.py`-Laufs; `python -m tradinglib.quality_score [/update] [/show:T]`.
- Asset Viewer, Tab „Fundamental“ oben: Score, Stufe, Sektor-Rang, Datenbasis, Warnzeichen und ein
  Expander mit den zwölf Kriterien (Wert, erfüllt/–, Punkte); liest `quality_scores` (`quality_score.load_one`).
- Kandidaten: Schritt „Qualität“ vor dem Risikoprofil, `quality_mode` off/exclude/top/elite (elite = Stufe 1 ohne Flags, Short: Stufe 4), `quality_top_pct`;
  Short gespiegelt (Stufe 1 raus bzw. untere %). Spalten Qualität/Rang/Warnzeichen, Vorsortierung `quality_pct`.
- Kandidaten, Schritt „Regressionskanal“ (2026-11-17, nach dem Level-Test): `use_sdc`, `sdc_years`,
  `sdc_long` (−3) / `sdc_short` (+1) gegen `sdc_pos`. 10 Jahre = gespeicherte Spalten (`sdc_std > 0`),
  andere Länge oder Sim-DB ohne Spalten → live `sdc.fit_last` je Ticker (`_sdc_live`, 8 Threads,
  ~30 ms/Ticker, Zeit steckt im Öffnen der yf_*.db). Nicht gemessen. `_latest_rows` liest
  `asset_simulation_all.db` zuerst — Spalten seit 18.11. in `_all`, `_etp` und 2020–2025 nachgerechnet.
  `sdc_min_quality` (0 = aus): Schritt `sdc_quality` vor dem Kanal-Fit, Long `quality_score > x`,
  Short `< 100 − x`, ohne Score raus (Spalten aus `_apply_quality`).
- Neue Eingaben im Sonntagslauf (`get_asset_info.equity_extras`, nur Aktien, 2 Requests mehr je Titel):
  `cashflowSheet` (Jahres-Cashflow JSON), `capitalExpenditures`, `stockBasedCompensation`,
  `revenueGrowthEst`/`revenueGrowthEstNext`/`revenueEstAnalysts`; `fundamentals_history` verfolgt diese
  plus `currentRatio`, `quickRatio`, `operatingCashflow`, `netIncomeToCommon`.
  `fundamentals_quarterly` hat neu `operating_cashflow`, `capex`, `free_cashflow`, `sbc` (aus `quarterly_cashflow`).
  Nachladen ohne Sonntag: `python get_asset_info.py /extras /worker:4`.

## Entnahme-Simulator (2026-11-22)

Neue Seite `?withdrawal=true` (Gruppe **Portfolio** seit 2026-11-23, vorher Assets; Sidebar-Item `withdrawal`, Default an, in der
Scalable-Edition frei; `app_edition._ROUTE_PARAMS`/`SCALABLE_FREE_ROUTES`). Monte-Carlo des
Kapitalverzehrs ueber die ganze Lebenszeit.

| Datei | Rolle |
|---|---|
| `tradinglib/withdrawal_simulation.py` | Rechenkern ohne Streamlit: Sterblichkeit, Pflege, Marktdaten, `simulate`, `summarize`, `wealth_percentiles`, `sustainable_spending` |
| `tradinglib/withdrawal_simulation_page.py` | Seite: Haushalt, Depot + ETF/Rohstoff-Beimischung, Festgeld, Ausgaben/Inflation/Steuer, Marktmodell, Ergebnisse |
| `HELP/withdrawal_simulation[_en].html` | Hilfe (in `system_config` registriert, auch Scalable-Hilfe) |
| `tests/test_withdrawal_simulation.py` | 16 Tests (Destatis-Kalibrierung, Split-Filter, Deckel, Ruin, Steuer, Inflation, Paar/Pflege) |

- **Maerkte:** Monatsrenditen aus `month_data` + `day_data` der lokalen `yf_*.db` (day_data ist oft
  kurz, z. B. EUNL.DE erst ab 2021, month_data ab 2009), in Systemwaehrung ueber `fx_history.per_unit`.
  Split-Spruenge (Kursverhaeltnis ~1:n) werden auf 0 gesetzt. Block-Bootstrap 12 Monate, gleiche
  Monate fuer alle Anlagen. Luecken kuerzerer Reihen = Proxy (Default SPY in EUR). Dividenden aus
  `asset_info.dividendYield` (yfinance liefert Prozent, /100). Renditedeckel je Anlage (Default 8 % p. a.)
  gegen Survivorship-Bias der Einzelaktien. `^GSPC` hat lokal keine month_data → nicht als Proxy.
- **Depot:** `portfolio_map.load('own')` + `by_ticker`; Startkapital vorbelegt mit dem Depotwert,
  unrealisierte Gewinne aus `gainPct`.
- **Sterblichkeit:** Gompertz-Makeham, c fix (m 0,1013 / f 0,1230), B auf Destatis Periodensterbetafel
  2023/2025 kalibriert (e65 m 18,0 / f 21,1; ergibt e0 79,0/84,0 vs. Destatis 78,8/83,4). Kohorten-Effekt
  = Rueckgang der qx um x % p. a. (Default 1 %). Gesundheit/Lebensstil als Hazard-Multiplikatoren
  relativ zum Bevoelkerungsschnitt (Richtwerte, keine eigene Messung), geklemmt 0,4–4, im Alter abgeschwaecht.
  `Person.average()` = Tafel-Schnitt (Faktor 1) — Default-`Person` ist Nichtraucher (0,85)!
- **Pflege:** Eintritt 0,25 % mit 60, verdoppelt alle ~6 J.; im Pflegefall qx ×3, mind. 20 %/J.;
  Eigenanteil je Person, Kosten steigen Inflation + `care_real`. Richtwerte, nicht kalibriert.
- **Festgeld:** Quote, Zins fest oder Inflation + Aufschlag; `rebalance` (Quote jaehrlich) oder
  `bucket` (erst Festgeld, Auffuellen nur nach Plus-Jahr). Zinsen versteuert.
- **Inflation:** konstant oder AR(1) je Pfad (Mittel, Schock 1,2 %, Persistenz 0,7, Boden −2 %);
  Preisniveau je Pfad (`res['price']`), reale Werte damit deflationiert.
- **Steuer:** 26,375 % (+KiSt) auf Gewinnanteil jedes Verkaufs (Brutto-Hochrechnung), Sparerpauschbetrag
  1.000 € je lebender Person/Jahr, Teilfreistellung 30 % fuer quoteType ETF (nicht Rohstoffe).
  Nicht modelliert: Steuer beim Rebalancing innerhalb der Wertpapiere (nur beim Festgeld-Auffuellen),
  KV-Beitraege auf Kapitalertraege, Rollkosten der Futures.
- **Aufteilung (2026-11-22, Nachtrag):** jede Anlage hat eine Klasse `stock`/`etf`/`commodity`
  (`ws.asset_class`: quoteType + Namensmuster + `COMMODITY_ETC`; auf der Seite je Zeile aenderbar) und ein
  Gewicht in der Klasse (`default_inner_weights`: Depotwerte nach Positionswert, neue Titel = Klassen-Ø).
  Drei Zielanteile am Wertpapierteil → `class_target_weights` (Klasse ohne Titel faellt raus, Rest wird
  hochskaliert). Szenarien: `mixed` = Gewaehlte Aufteilung, `depot` = Depot wie es ist, `extras` =
  nur ETF/Rohstoffe im Verhaeltnis der Zielanteile. Teilfreistellung jetzt nach Klasse `etf`.
  Alter Regler „Beimischung %“ (`wd.mix*`, `wd.col_share`) entfernt.
- **Entnahmemodelle (2026-11-22, Nachtrag):** `SimConfig.withdrawal_rule` = `fixed` | `guardrails`
  (Guyton-Klinger, `guard_band`/`guard_step`) | `percent` (`percent_rate`, 0 = Startquote; ein expliziter
  Satz gilt ab Monat 1) | `vol` (Wurzel aus langjaehriger/12-M-Portfolio-Vola, minus Drawdown ueber 10 %,
  max ±15 %/Jahr, **Erhoehung nur solange reales Vermoegen >= Startkapital**) | `skip_infl`. Anpassung
  einmal im Jahr als Faktor `adj` auf den Plan, geklemmt auf `spend_floor`/`spend_ceiling` (0,75/1,25).
  Pflegekosten werden nie gekuerzt. Neu im Ergebnis: `consumption`/`planned` (real, je Monat),
  `spending_stats` (Ø Ausgaben, tiefstes Jahr vs Plan, Anteil Jahre mit >10 % Kuerzung),
  `spending_percentiles`; Seite mit Ausgaben-Chart und Modellvergleich (gleiche Zufallspfade).
  Messung (EUNL/Gold 80/20, Paar, 600k, 20 % Festgeld): bei 4.500 €/Monat fest 83,7 % Erfolg, `vol` 88,7 %
  bei gleichen Ø-Ausgaben, `skip_infl` 90,3 %; Leitplanken/Prozent heben die Ø-Ausgaben, kosten Nachlass.
  Erste `vol`-Version (ohne Startkapital-Bedingung, Obergrenze 150 %) war schlechter als fest (79 %).
  Alle Prozent-Regler auf 1-%-Schritte (Wunsch Nutzer).
- **Ist gegen Ziel (2026-11-22, Nachtrag):** kein Startkapital-Eingabefeld mehr. Vermoegen heute =
  Depot (ausgewaehlte Positionswerte) + Festgeld-Tabelle (Bank, Betrag, Zins; gespeichert pro Nutzer unter
  `<user>:wd_banks` in config.db per Knopf). Gerechnet wird mit dem betragsgewichteten Ø-Zins (eine
  Festgeld-Position in der Engine). Szenarien: `current` = Depot + Festgeld wie heute (Quote = Festgeld/Gesamt,
  jaehrlich darauf zurueckgesetzt), `target` = Festgeld-Anteil (Slider, Vorgabe = heutiger Anteil) + Klassen-
  Anteile, `extras` = Ziel ohne Aktien. Umschichtung ueber `ws.switch_cost`: nur Verkaeufe gehaltener Positionen,
  Gewinnanteil × (1 − Teilfreistellung), minus Sparerpauschbetrag × Personen, × Steuersatz; die Steuer geht vom
  Startkapital ab, der Gewinnanteil des Zielportfolios = behaltene Gewinne / Wertpapierwert. Seite zeigt
  Tabelle „heute / Ziel“ je Klasse und je Szenario „Start: …, Umschichtung: … verkauft, Steuer …“.
- **Steuer Deutschland/Spanien (2026-11-22, Nachtrag):** `TAX_REGIMES`
  `de`/`de_kist8`/`de_kist9`/`es`/`off` (alte Keys `none`/`kist8`/`kist9` gemappt) mit Stufen (upper, rate),
  Freibetrag je Person, Teilfreistellung. Spanien base del ahorro seit 2025: 19 % bis 6k, 21 % bis 50k,
  23 % bis 200k, 27 % bis 300k, 30 %; kein Freibetrag, keine Teilfreistellung, Stufen nominal.
  Engine: `ytd` = steuerpflichtige Kapitalertraege des Jahres, Grenzsatz `marginal_rate(ytd / lebende Personen)`
  je Verkauf/Zins (Paar = getrennte Veranlagung, 50/50). `SimConfig.tax_brackets`/`tax_allowance` ueberschreiben
  die Vorlage. Seite: Auswahl + Expander (Stufen-Tabelle, Freibetrag, Teilfreistellung), „als Standard speichern“
  unter `<user>:wd_tax`. Dividenden jetzt netto (Grenzsatz bei 30k je Person, mit Teilfreistellung).
  `switch_cost(..., brackets=, persons=)` progressiv. Befund: mit Aktien-ETFs ist DE (26,375 % × 0,7 + 1.000 €)
  guenstiger als ES 19–21 %, bei Einzelaktien ES. Nicht modelliert: spanische Vermoegensteuer/Solidaritaetssteuer,
  steuerfreie traspasos, Quellensteuer.
- **Spanische Vermoegensteuer (2026-11-22, Nachtrag):** `wealth_tax_es()` = staatliche Skala (Ley 19/1991
  art. 30, 0,2–3,5 %) ueber `wt_exemption` (700k) × (1 − `wt_bonus`), plus Solidaritaetssteuer (ITSGF, 0 % bis
  3 M ueber 700k, dann 1,7/2,1/3,5 %, Vermoegensteuer angerechnet). Engine: zu jedem Jahresbeginn ab Jahr 2 auf
  (Depot + Festgeld + `wt_other` × Preisniveau) / lebende Personen, faellig als Ausgabe im Folgemonat (laeuft durch
  die normale Entnahme inkl. Gewinnsteuer). `summarize` → `wealth_tax_year_p50`/`_total_p50`/`_p90`. Nur bei
  Steuer `es`, Einstellungen im Steuer-Expander, gespeichert in `<user>:wd_tax['wealth']`.
  **60-%-Grenze** (`wealth_tax_cap_es`, `wt_cap60`, Default an): Einkommen = `wt_general_income` (brutto je Person,
  waechst wie die Rente) + Festgeldzinsen des Vorjahres je Person (Dividenden bewusst nicht, langfristige
  Kursgewinne zaehlen nicht); Einkommensteuer = `irpf_general_es` (allg. Skala 2025 19–47 %, Mindestbetrag 65+
  6.700 €) + Sparsteuer auf die Zinsen; Kuerzung der Vermoegensteuer um den Ueberschuss ueber 60 %, hoechstens
  80 %. Nicht modelliert: Hauptwohnungs-Freibetrag 300k, abweichende Regionalskalen (nur Freibetrag + Bonifikation).
- **Kanaren (2026-11-22):** Sparsteuer und Vermoegensteuer gelten dort unveraendert (Sparskala landesweit gleich;
  Kanaren: 700k Freibetrag, staatliche Skala, keine Bonifikation laut Sekundaerquellen). Fuer die 60-%-Grenze
  `wt_income_region` = `avg` | `canarias`: `IRPF_GENERAL_CANARIAS` = Staat 2025 + kanarischer Teil 2025
  (9/11,5/14/18,5/23,5/25/26 %, Grenzen 13.748/19.422/35.924/57.566/93.268/123.745 laut AEAT-Manual + calcuenta),
  ausgeschrieben, Test prueft gegen `combine_brackets`. Obere Grenzen (25/26 %) in Quellen uneinheitlich.
- **Ausgaben-Grafik** folgt jetzt dem Schalter „Inflationsbereinigt“ (`spending_percentiles(real=)`); real ist
  sie waagrecht, weil der Plan mit der Inflation waechst — Nutzer hatte das als fehlende Preiskorrektur gelesen.
- **Anlageklassen-Grafik (2026-11-22):** `SimConfig.asset_classes` (Klasse je Asset); `simulate` liefert zusaetzlich
  `idx` (gezogene Monate, int32), `composition` (n × Jahre × [stock, etf, commodity, cash], nominal zum Jahresende)
  und `asset_classes`. `class_growth()` = 1 € je Klasse auf denselben Pfaden (Klassen-Innengewichte, monatlich
  rebalanciert, nach TER, vor Steuern/Entnahmen; Festgeld Ø-Zins bzw. Inflation + Aufschlag), `composition_percentiles()`
  = Median je Klasse der lebenden Haushalte. Seite: Abschnitt „Anlageklassen über die Lebenszeit“ (Wertentwicklung /
  Aufteilung in €), Jahre bis min. 10 % Haushalte leben, folgt Szenario- und Real-Schalter. `_STATE_VERSION` = 8.
  €-Ansicht mit Schalter mit / ohne Entnahmen / Vergleich: `without_withdrawals(cfg)` (Ausgaben 0, Renten 0, keine
  Pflege, Regel fest; Kosten, Zins-/Dividendensteuer, Vermoegensteuer bleiben), gleiche Pfade (gleicher Seed),
  Ergebnis je Szenario in `state['nowd']` gecacht; Vergleich = Flaechen mit Entnahmen + `composition_total`-Linien.
- **Fix Puffer-Modell (2026-11-22):** `cash_mode='bucket'` fuellte das Festgeld nur nach Plus-Jahren auf, baute
  einen Ueberschuss ueber der Quote aber nie ab → Renten-Ueberschuesse sammelten sich unbegrenzt im Festgeld
  (Renten groesser als Ausgaben). Jetzt: unter Quote nur nach Plus-Jahr auffuellen, ueber Quote
  jedes Jahr in Wertpapiere anlegen. Ergebnisse mit Puffer + Ueberschuss sind seitdem hoeher (weniger Festgeld).
- **Netto-Zahlungen:** `res['net_flow_real']` (je Jahr real, + = Entnahme, − = Einzahlung) und `net_flow_summary()`;
  die €-Ansicht der Klassen-Grafik zeigt „zahlt ein / entnimmt rund X € pro Jahr“. Schalter heisst jetzt „mit Ein- und
  Auszahlungen / nur Startkapital / Vergleich“ (vorher „ohne Entnahmen“ – missverstaendlich, weil die Variante
  auch die Renten weglaesst und bei Renten-Ueberschuss tiefer liegt). `_STATE_VERSION` = 9.
- **Vermoegensgrafik (2026-11-23):** Die rote Linie „lebt und hat noch Vermoegen“ wurde als Pleite gelesen (fiel durch
  Todesfaelle; Pleite war nur der kaum sichtbare Abstand zur grauen Linie). Jetzt: grau „Haushalt lebt noch“ (y2,
  0–100 %), rot „Pleite bisher (% aller Haushalte)“ = `ws.ruin_share_by_year()` kumuliert auf eigener Achse y3
  (0–max(5 %, 1,3 × Max)), Endwert = `p_ruin`. Bereich mit < 10 % lebenden Haushalten grau hinterlegt („Median
  unsicher“). x-Achse bis 0,90 der Breite, damit beide rechten Achsen Platz haben.
- **Menue (2026-11-23):** Eintrag in der Gruppe Portfolio direkt nach „Scalable Transaktionen“ (own_trades), auch in
  der Scalable-Edition. Die Portfolio-Gruppe war admin-only; jetzt sehen Nicht-Admins sie ebenfalls, aber nur mit dem
  Simulator (Strategy Finder, Multi, Trading, own_trades bleiben `self.is_admin`). Gruppe ist aufgeklappt, wenn
  die Route `withdrawal` aktiv ist. `SIDEBAR_MENU_GROUPS` entsprechend. Gesamt-App-Harness braucht fuer die
  Admin-Ansicht auch `config.yaml` in der DB-Kopie (sonst legt `ensure_config_yaml` eine neue an, ohne Admin).
- **Pleite-Risiko 1-%-Schritte (2026-11-22):** Slider 1–30 % unter neuem Key `_wd_sust_pct` (ganze Prozent; der alte
  `sust_t` hielt Bruchteile — gleicher Key haette beim Laden gespeicherter Werte einen Typkonflikt ausgeloest).
  Pfade je Suche 1.500 (< 3 %), 1.000 (< 6 %), sonst 600. `sustainable_spending(..., tolerance=10)` bricht die
  Bisektion bei 10 € Genauigkeit ab (vorher feste 14 Schritte; gemessen 113 s → 7 s fuer zwei Szenarien bei 2 %).
- **Einmalige Ausgaben (2026-11-22):** Tabelle (Jahr, Zweck, Betrag heutige Kaufkraft, alle N Jahre, bis Jahr) unter
  `<user>:wd_expenses`, automatisch gespeichert bei Aenderung. `ws.expand_expenses(rows, today)` → [(Monat, Betrag)],
  Januar des Jahres (laufendes Jahr = sofort), Wiederholung bis `until` bzw. 75 Jahre. `SimConfig.one_off_expenses`;
  in `simulate` zum Bedarf des Monats × Preisniveau addiert (nicht durch Entnahmeregel/Hinterbliebenen-Faktor,
  nur solange der Haushalt lebt). Violette Linien in der Vermoegensgrafik, Zeile in der Erklaerung.
  **data_editor-Falle:** die Basisdaten des Editors (`_wd_exp_init`) bleiben fest, solange der Editor lebt (seine
  Edits sind Deltas dazu); neu gesetzt nur, wenn `_wd_exp_ed` fehlt (erster Besuch/Seitenwechsel). `_STATE_VERSION` = 10.
  Harness `wd_app_settings.py` ersetzt `_save_expenses`/`_load_expenses` (JSON im Scratchpad).
- **Ergebnis lesen (2026-11-22):** Expander „So liest du das Ergebnis“ je Szenario aus `explain_lines()` (Seite):
  Plan vs. tatsaechliche Ausgaben, Entnahmemodell mit Untergrenze in €, Renten jetzt/spaeter, Netto-Ein-/Auszahlung,
  Start/Umschichtung, Erfolgsquote, Pleite-Alter, Nachlass mit Lesart „in 90 % mindestens P10“ (Nutzer hatte P10 mit
  der Erfolgsquote verknuepft), tiefstes Ausgabenjahr (0 % = Pflege frisst Rente), Pflege, Vermoegensteuer, viel
  Festgeld, Grenzen. „Nachhaltige Ausgaben“: Spalte heisst jetzt Gesamtausgaben (vorher missverstaendlich „vor
  Renten“), Knopf „Mit X € rechnen (Szenario)“ setzt `_wd_pending_spend`/`_wd_pending_run`, der naechste Lauf
  schreibt den Betrag vor dem Widget in `_wd_spend` und startet die Simulation (Widget-State darf nach dem Zeichnen
  nicht mehr gesetzt werden).
- **Einstellungen speichern (2026-11-22):** alle `_wd_*`-Widgetwerte (bool/int/float/str/Liste von str) unter
  `<user>:wd_settings` in config.db — per Knopf „Einstellungen speichern“ und automatisch bei „Simulation starten“;
  „Auf Standard zurücksetzen“ leert sie. Ausgenommen (`_NOT_SETTINGS`): Ergebnisse, Knoepfe, Tabellen-Editoren
  (Depot-Auswahl, Klassen-Tabelle, Steuerstufen — die Stufen speichert „Steuer als Standard“), `scen`/`chart_sc`
  (Optionen haengen an Daten). Laden einmal je Sitzung in `_apply_saved_settings` (Werte in session_state, dann
  `st.rerun()`); Streamlits einmaliger Hinweis „default value and Session State“ wird dabei ueber das private
  Flag `policies._shown_default_value_warning` unterdrueckt (try/except). Headless-Tests: Harness
  `wd_app_settings.py` im Scratchpad ersetzt Speichern/Laden durch eine JSON-Datei — **nie gegen
  TradingDB-Produktion auf „Simulation starten“ klicken ohne diesen Ersatz**, sonst schreibt der Auto-Save
  in die echte config.db.
  **Fix Seitenwechsel (2026-11-22):** Streamlit loescht den State nicht gezeichneter Widgets → nach einem Wechsel auf
  eine andere App-Seite standen alle Eingaben (u. a. Steuerland) wieder auf Vorgabe, weil `_wd_loaded` schon gesetzt
  war. Jetzt Sitzungskopie `_wd_shadow` (jeder Lauf, vor den Ergebnissen) und Wiederherstellung, sobald `_wd_hh`
  fehlt (Quelle: Kopie, sonst beim ersten Besuch config.db). Harness `wd_app_nav.py` (Scratchpad) simuliert den Wechsel.
  **Auto-Save:** jeder Lauf vergleicht `_collect_settings()` mit `_wd_saved_snapshot` und speichert bei Aenderung sofort
  in config.db (vorher nur per Knopf/Simulationsstart → Werte gingen beim Neuladen ohne Rechnen verloren).
  Gesamt-App-Test: `app_real.py` im Scratchpad ersetzt `Authenticate.login` durch festen Nutzer; nur mit
  `TradingDB` auf einer DB-Kopie (config, trades, asset_info, yf_tickers + yf_* der Depotwerte) laufen lassen.
- **Speicher-Audit (2026-11-26):** Auf Nachfrage geprueft, ob alles gespeichert wird. Vorher: 68/69 Felder ok,
  `scen` fehlte; Konten und Steuerstufen nur per Knopf, Depot-Abwahl und Klassen-Tabelle gar nicht. Jetzt speichern
  alle Tabellen automatisch bei Aenderung: `<user>:wd_banks`, `wd_depot` (`depot_overrides`: nur Abwahl/geaenderte
  Werte), `wd_classes` (`class_overrides`: nur Abweichung von Vorschlag; Eintraege nicht angezeigter Titel bleiben),
  `wd_tax_brackets` (je Regime, erst wenn von der Vorlage abweichend), `wd_expenses`. Gemeinsames Muster
  `_saved_once` / `_editor_base` / `_autosave`. Knoepfe „Konten speichern“ und „Steuer als Standard“ entfernt
  (`_save_tax` ungenutzt, `_load_tax` nur noch fuer Altdaten). `scen` ist jetzt eine Einstellung; vor dem Widget gegen
  die heute verfuegbaren Szenarien bereinigt (leer → Vorgabe), `default=None` wenn der Key schon im State ist.
  Pruefung headless mit Fake-`SystemConfig` (JSON statt config.db, `wd_app_fakecfg.py`): 69/69 Felder nach
  Seitenwechsel und neuer Sitzung zurueck; gespeicherte Tabellen werden geladen und nicht ueberschrieben.
  AppTest kann data_editor nicht bedienen → Tabellen-Speicherlogik per Unit-Tests der Override-Funktionen.
  Ergebnisse selbst werden nicht gespeichert (nach Neustart einmal „Simulation starten“).
- **Alter bei Pleite (2026-11-26):** „im Median mit 82“ neben „99,6 % reicht“ wurde als Widerspruch gelesen — der
  Median gilt nur fuer die Pleite-Faelle. `summarize` liefert `n_ruined`/`n_paths`; Kennzahl heisst „Alter bei Pleite
  (nur die X % Pleite-Faelle)“, Erklaerung nennt „n von N“; unter `RUIN_FEW_CASES` (20) Sternchen + Hinweis „nur grob“.
- **Krisen-Stresstest (2026-11-28):** Expander unter den Ergebnissen. `ws.CRISES`/`CRISIS_ORDER`: `local`
  (gfc 11/2007–02/2009, corona 02–03/2020, rates2022 01–09/2022, tariffs2025 02–04/2025; Monatsrenditen der
  gewaehlten Anlagen aus der Rendite-Matrix M, Inflation `HICP_EA`), `annual` (depression 1929–32, oil1973,
  dotcom; gerundete Kalenderjahre S&P-500-TR / Gold / US-CPI, USD, gleichmaessig auf Monate verteilt → Tiefpunkt
  im Jahr fehlt), `cut` (currency_cut: Festgeld −93,5 %, 10 % Inflation) und `custom`. Je Krise Erholung
  (12 Monate / Folgejahr) zuschaltbar. `stress_window()` → (L×k)-Renditen + Inflation je 12 Monate;
  `stress_config()` setzt `SimConfig.stress_*`; `simulate` ersetzt die gezogenen Monate ab Startjahr je Pfad
  (Start zufaellig ueber eigenen RNG `seed+7919` → Sterbefaelle/Bootstrap identisch zum Normallauf), ueberschreibt
  `infl_y`, Festgeld-Schnitt im Startmonat. Erholung = historisch, ohne = Bootstrap danach (haerter). Lokale
  Krisen ausserhalb des Historie-Fensters → „nicht in den Kursdaten“. Renten folgen auch in Deflation der
  Inflation (1930–32 sinken Ausgaben/Renten nominal). class_growth kennt den Stress nicht (nur Normallauf).
  Probe (Paar, 80/20 ETF/Gold, 20 % Festgeld): normal 96 %, 1929 sofort ohne Erholung 74 %, GFC ohne 80 %.
- **Fix 2026-11-22:** „'SimConfig' object has no attribute 'tax_brackets'“ — ein Ergebnis aus einer aelteren
  Version lag in `st.session_state`, „Alle Modelle rechnen“ kopierte dessen alte `cfg`. Jetzt `ws.upgrade_config()`
  am Anfang von `simulate` (fehlende Felder = Default) und `_STATE_VERSION` auf der Seite (alte Ergebnisse werden
  verworfen, Hinweis „neu rechnen“). **Bei jeder Aenderung an SimConfig oder am Ergebnis-Layout `_STATE_VERSION`
  hochzaehlen.**
- Laufzeit: 2.000 Pfade × 3 Szenarien ~6 s; `sustainable_spending` (Bisektion, 600 Pfade) ~5 s je Szenario.
- **Nach V2 kopiert** (2026-11-22): die fuenf neuen Dateien + `asset_analyzer.py`, `system_config.py`,
  `app_edition.py` ganz (V2 war dort == Git-HEAD); in den Locales nur die 186 `wd.*`/`nav|page|error.withdrawal*`-
  Keys angehaengt (V2 hatte schon einen eigenen `sched.*`-Key). Alle Nachtraege (Aufteilung, Entnahmemodelle, Ist gegen Ziel, Steuer DE/ES, Vermoegensteuer, 60-%-Grenze, Kanaren, nominale Ausgaben, Einstellungen speichern, Anlageklassen-Grafik mit/ohne Entnahmen, Puffer-Fix, Netto-Zahlungen, Seitenwechsel/Auto-Save, Ergebnis-Erklaerung, einmalige Ausgaben) ebenfalls in V2, dort 54 Tests gruen.

## asset_perf2: Laufsperren gegen sich stapelnde Laeufe (2026-11-28)

**Befund (Linux mit HDD):** mehrere asset_perf2 liefen parallel und wurden tagelang nicht fertig.
- Der Scheduler ueberspringt nur einen Job mit **gleichem Namen**. Es gibt vier asset_perf2-Jobs
  (16:00 und 22:00 aktuelles Jahr, 19:52 Mo/Mi/Fr `/all`, 22:00 ETP). Ein Standardlauf hat 3.570
  Ticker, ~5 s je Ticker (Profil 2026-11-04, SSD) → mit 1 Worker > 5 h; ausserhalb von Windows ist
  `max_workers` ohne `/worker:N` immer 1. Auf HDD laenger → der naechste Job startet, alle teilen sich
  Platte und CPU, keiner wird fertig, am naechsten Tag kommen 16:00/22:00 neu dazu.
- **Datenverlust:** jeder Lauf laedt die ganze Sim-DB in den Speicher (`db_type=":memory:"`) und
  schreibt sie am Ende per `backup()` komplett zurueck. 16:00 und 22:00 schreiben dieselbe
  `asset_simulation_.db` → der zuletzt fertige verwirft die Zeilen des anderen. Gilt auch fuer
  einen `/backfill` neben einem normalen Lauf.

**Umgesetzt** (`tradinglib/run_lock.py`, Aufruf direkt nach der Bestimmung von `sim_db_name`, vor
allen Modi): OS-Dateisperren (`fcntl.flock` bzw. `msvcrt.locking`) im DB-Ordner, vom
Betriebssystem freigegeben, wenn der Prozess endet (kein Stale-Lock nach kill/Absturz).
- `perf2_<db>.lock` — ein Schreiber je Sim-DB; belegt → Warnung "skipping this run", exit 0.
- `perf2_slot.lock` — ein asset_perf2 gleichzeitig; Laeufe auf andere DBs **warten** (Log
  "Waiting for the running asset_perf2 ..."), `/parallel` (cli.parse_args) ueberspringt das Warten.
- Tests `tests/test_run_lock.py` (zweiter Prozess, Freigabe nach kill, Warten, asset_perf2 ueberspringt).
  **Linux-Zweig (fcntl) lokal nicht ausgefuehrt** (WSL-Debian ohne Python) — auf dem Linux-Rechner
  `pytest tests/test_run_lock.py` laufen lassen.

**Nicht geaendert, aber die eigentliche Laufzeit:** Indikatoren laufen fuer Tag, Woche und Monat je
Ticker (fps/atc/prof/mtt laden je Aufruf die volle Tageshistorie, `load_daily` 11x je Ticker, `pre`
trainiert je Rahmen XGBoost); Worker auf Linux = 1; Sim-DB 1,2-1,8 GB wird je Lauf zweimal geladen
und zurueckgeschrieben (Hauptlauf + Duplikat-Bereinigung). Auf dem Linux-Rechner zuerst messen
(Dauer eines `/tickers:`-Laufs mit 20 Tickern, `/worker:2` vs 1), dann entscheiden.

### asset_perf2: nur noch berechnete Indikatoren, die auch gespeichert werden (2026-11-28)

Gemessen (4 Ticker, DB-Kopien): von der Indikatorzeit je Ticker entfielen **62 % auf Wochen- und
Monatsrahmen**, aus denen `fill_pdict` nur 9 Spalten liest. `process_symbol` lief dort die volle
Tagesliste (34 Indikatoren, darunter fps/atc/prof/mtt/sdc/eps, die je Aufruf die ganze
Tageshistorie nachladen, und `pre` mit XGBoost-Training).
- `HTF_INDICATORS = adx, macd, sup, ewo, relvol, markov` fuer 1wk/1mo (eigene `FetchData`-Instanz).
  `macd_trend` stammt aus `adx` (erbt von Macd, laeuft zuerst, eigenes Signalfenster) → adx bleibt.
  `ewo` wuerde auch ohne Eintrag gerechnet (Default-Kaufformel `(ewo>ewo_ema)` von FetchData), steht
  aber explizit drin, damit das nicht an diesem Default haengt.
- `DAILY_INDICATORS` ohne bol, bos, bsz, candle, don, fib, gan, ici, lqz, vol, vwap (nichts davon wird
  gespeichert; `pre` bleibt, `fill_pdict` liest `ft.pre.pr_low/pr_high` als Attribut). Reihenfolge
  beibehalten — ein Indikator sieht die Spalten der vorherigen.
- Ermittelt per Aufzeichnung der von `fill_pdict` gelesenen Spalten je Rahmen + gierige Minimalliste
  mit exaktem Wertevergleich (Scratch `perf2_usage.py`, `htf_subset.py`).

**Verifiziert** alt (git HEAD) gegen neu, gleiche DB-Kopien: Tageslauf 30 Ticker (SPX, DAX/MDAX,
FTSE/IBEX, N225/HSI, Index, Krypto, FX) **427 s → 204 s (×2,1)**, Jahreslauf (`init`) 8 Ticker
249 s → 164 s (×1,5, dort wiegt `fill_pdict` je Zeile mehr). Alle gespeicherten Werte identisch bis
auf **`qtrend_entry_price`**: alt immer leer, neu der echte Einstiegskurs.
**Ursache = alter Fehler:** `bsz` haengt eine Spalte `Date` an den Tagesrahmen, `qtrend` macht danach
`set_index('Date')` und seine Werte passen nicht mehr zum Index. Ohne bsz stimmt die Spalte mit dem
Chart (qtrend allein) ueberein. In `asset_simulation_.db` waren 2,7 % der Zeilen gefuellt, keine
gespeicherte Formel nutzt die Spalte. Andere Indikatoren nach bsz zeigten keine Abweichung.
**Entscheidung Nutzer 2026-11-28:** korrigierte Werte behalten (bsz bleibt draussen).

Offen: Worker auf Linux = 1 (`/worker:N` in den Jobs nach Messung auf dem Zielrechner), Sim-DB je
Lauf zweimal komplett geladen/zurueckgeschrieben, `fill_pdict` ~16 ms je Zeile (103 `safe_last`).

### asset_perf2: Sim-DB direkt schreiben, ATR einmal je Ticker (2026-11-28)

- **Schreibpfad:** die Sim-DB wurde VOR der Berechnung komplett in den Speicher geladen
  (`db_type=":memory:"`, 1,2-1,8 GB), stundenlang gehalten, zurueckgeschrieben, fuer die
  Duplikat-Bereinigung erneut geladen und nochmals zurueckgeschrieben — vier volle Durchgaenge
  ueber die Datei fuer ein paar tausend Zeilen. Jetzt `db_type=":file:"`, eine Transaktion,
  dieselben Anweisungen in derselben Reihenfolge; `ensure_table_and_columns` nur, wenn sich der
  Schluesselsatz aendert (idempotent). Nebeneffekt: Aenderungen anderer Schreiber waehrend des
  Laufs (z. B. `sim_repair`) werden nicht mehr vom Zurueckschreiben ueberbuegelt.
- **ATR:** `calc_atr_percent` haengte je Zeile vier Hilfsspalten an den Tagesausschnitt (Kopie des
  ~200-Spalten-Rahmens, danach fragmentiert → jeder `safe_last` langsamer). Neu `atr_series()`
  ohne Seiteneffekt; `process_symbol` rechnet sie einmal ueber `df_r.loc[startdate:]` und reicht
  `atr=` an `fill_pdict` durch. Bit-gleich, weil der rollende Mittelwert von vorn nach hinten
  laeuft (Test `tests/test_perf2_atr.py` gegen die alte Implementierung woertlich).
- **Verifiziert:** ganzes Skript alt (HEAD) gegen neu, `/index:^GDAXI` (40 Ticker) auf je einer
  Kopie der echten `asset_simulation_.db` (vorher dieselben 799 November-Zeilen geloescht):
  **236 s → 99 s**, davon Rechnung 101 → 65 s, Schreiben 5,7 s; alle 833.270 Zeilen ueber
  (ticker, Date) identisch inkl. Typen (rowids unterscheiden sich, weil die Worker in zufaelliger
  Reihenfolge fertig werden — war vorher schon so). `init` 8 Ticker 156 → 129 s, identisch.
- **Unveraendert teuer in fill_pdict:** sharpe/sortino/semiVola/dTrend/vola rechnen je Zeile ueber
  den ganzen Ausschnitt seit Vorjahresbeginn; eine fortlaufende Variante waere nicht bit-gleich.

### ERLEDIGT 2026-11-28: Duplikat-Regel behielt die ERSTE Berechnung eines Tages

Geschrieben wird per INSERT, danach `DELETE ... WHERE rowid NOT IN (SELECT MIN(rowid) ... GROUP BY
ticker, Date)` → die aelteste Zeile gewinnt, jede spaetere Neuberechnung desselben Tages wird
verworfen (22:00 nach 16:00, die Folgetage rechnen die letzten 6 Tage nochmals). Der 16:00-Lauf
rechnet US-Werte waehrend des Handels → deren Zeilen tragen dauerhaft einen Intraday-Stand,
samt aller Indikatoren. Geprueft 2026-11-10..27 (read-only): `close` != `day_data.Close` an
13/13 Tagen bei AAPL/MSFT/KO, 12/13 JPM, 3/14 SAP.DE/ALV.DE (EU-Werte werden in langen Laeufen oft
erst nach Handelsschluss erreicht). Die Memory-Notiz "Sim- vs OHLC-Preis-Vintage" fuehrte das auf
Yahoo-Revisionen zurueck — das ist hoechstens ein Teil. Fix waere `MAX(rowid)` (neueste gewinnt)
bzw. Upsert; aendert gespeicherte Backtest-Daten → Entscheidung Nutzer, nicht umgesetzt.
**Umgesetzt (Entscheidung Nutzer: neueste gewinnt):** `asset_perf2.upsert_sim_row()` — je Zeile
`UPDATE ... WHERE ticker=? AND Date=?`, ohne Treffer `INSERT`. Nur die Spalten des Laufs werden
gesetzt; was der Lauf nicht schreibt (`macd_diff`, `ewo_diff`, `ewo_trend`, `scr_*` aus /backfill,
`mtt_rs` aus `update_rs`) bleibt erhalten. Die MIN(rowid)-Bereinigung bleibt fuer Alt-Duplikate (alle
Kopien eines Schluessels werden gleich aktualisiert). Nachweis (`/index:^GDAXI` auf DB-Kopien):
unveraenderte Kopie → 199 Zeilen aktualisiert, 0 eingefuegt, Werte identisch mit frisch
geschriebener Kopie, Zeilenzahl gleich, keine Duplikate; 42 der 199 hatten vorher einen anderen
`close`. Tests `tests/test_perf2_upsert.py`.
**Folge:** ab jetzt ueberschreibt jeder Lauf die Tage seines Fensters (Standard: letzte ~6 Tage,
`/init`: das Jahr). Aeltere Zeilen behalten ihren Erststand, bis sie neu gerechnet werden
(`/init` je DB oder `recompute_sim_rows.py`).

**Altzeilen neu gerechnet (2026-11-30):** `recompute_sim_rows.py /stale [/apply] [/simdb:''|all|etp]
[/since:YYYY-MM-DD] [/tickers:]` sucht in den Datenbanken des laufenden Jahres (`_`, `_all`, `_etp`)
Zeilen, deren `close` mehr als 0,05 % von `day_data.Close` abweicht, rechnet genau diese Tage mit
`process_symbol(only_dates=…)` neu und schreibt per `upsert_sim_row` (andere Spalten bleiben);
vorher `VACUUM INTO backup_sim_stale_<Datum>/`, danach `update_rs` ab dem fruehesten Tag.
Scan vor dem Lauf (read-only): `_` 65.174 Zeilen (3.357 Ticker), `_all` 99.152 (4.749), `_etp` 4.565
(176), fast alle ab Juni 2026. Kopie-Test mit 6 Tickern: 106 Zeilen neu, danach 0 Abweichungen,
sonst nur `mtt_rs` geaendert (Neu-Ranking).
**Bewusst nicht** fuer `asset_simulation_2020…2025`: dort weichen 1-14 % der Zeilen ab, ueberwiegend
um 5-20 % (2020-2022) — das sind nachtraegliche Dividenden-/Split-Anpassungen von Yahoo, kein
Intraday-Stand. Neu rechnen wuerde die Backtest-Historie dieser Jahre umschreiben (`/init /year:` waere
der Weg, falls gewollt).

## Vorhersagekorridor: Overlay `fan` (2026-12-02)

- `tradinglib/indicator/fan.py`: Faecher 1..20 Handelstage (50/80/95 %) aus EWMA-Vola mit Rueckkehr zur
  langjaehrigen Varianz (0,98) und kausalen empirischen Quantilen. Keine Richtung. Nur Tagescharts, ab 500
  bekannten Bewegungen. Tagesspruenge > -40 %/+67 % zaehlen als Datenfehler. Spalten `fan_lo80/hi80/width80`
  nur live, nicht in `asset_simulation`.
- `tiny_chart._future_view`: Overlays mit `future_end`/`future_range` erweitern Zoom-Achse und y-Bereich.
- Messung (25 Werte ab 2009): 80-%-Band ohne Krisen 78-80 %, in Krisen 75-76 % (1 T) / 68-71 % (20 T).
- `pre.py`: blaues Band ist keine Prognose (enthielt den aktuellen Kurs nur in 33 % der Faelle);
  3-Tage-Prognose nicht besser als "Kurs bleibt gleich". Markov verbessert den Korridor nicht.
