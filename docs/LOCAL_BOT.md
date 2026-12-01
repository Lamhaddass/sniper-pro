# البوت المحلي — واجهة تشغيلية

دابا ما خاصكش تبقى تشغّل أوامر الاختبار باش تشوف الخدمة. فك ZIP فمجلد، وافتح **Start-Bot.cmd**. خاص Python3.11 أو أكثر يكون مثبت وفـPATH. المتصفح كيتفتح على `http://127.0.0.1:8765/`، والبرنامج كيبقى خدام حتى تضغط «إيقاف البوت» أو تسد نافذة التشغيل. ما كاين حتى اشتراك API أو تثبيت مكتبات إضافية.

## الاستعمال

1. **Demo اصطناعي:** اضغط «شغّل Demo والتحليل». غادي يبان قرار آخر شمعة، أسباب كل agent، رسم آخر60 شمعة، والمقارنة مع V0.2. البيانات مؤرخة فـ2024 وموسومة كتاريخية واصطناعية؛ ماشي سينيالات دابا.
2. **CSV ديالك:** اختار التبويب الثاني، ارفع الملف، كتب اسم الأصل والمصدر وحقوق الاستعمال، وأكد الشموع المسدودة. اضبط مدة الشمعة إذا لزم. إقرارك بالمصدر ماشي تحقق مستقل من أصالة البيانات أو الحقوق.
3. **النتائج:** الميل الصاعد/الهابط أو الامتناع كيجي مع الأسباب والأدلة. نقط الدعم ماشي نسب ربح. تقدر تفتح التقرير الكامل أو تحمل JSON ديال التحليل. الرسم فيه قيم الثمن وEMA؛ المس نقطة باش تشوفها.
4. **الجلسات:** البيانات والنتائج كيبقاو فالجهاز داخل `runtime/localbot/`. تقدر ترجع للجلسات من الواجهة حتى بعد إعادة تشغيل البرنامج. ما كيتنسخواش فـZIP ديال توزيع البرنامج.
5. **ML:** اختياري ومحلي ومطفّي افتراضياً. يقدر يمتنع على جميع السينيالات. قراءة الزخم كاتبان فتفاصيل منفصلة وكتظل خارج القرار الافتراضي.

من بعد التحليل فالهاتف/نافذة صغيرة، هبط لنتيجة القراءة أسفل لوحة الإعدادات. ما كاين لا ربط بـQuotex لا جلب مباشر للأسعار لا إرسال أوامر، ولا Telegram/cloud فهاد الإصدار.

## Input and latest-bar contract

Local upload limit:2MB UTF-8 content /5000 bars. Exact header `timestamp,open,high,low,close`. One asset, contiguous ordered completed bars, positive finite valid OHLC, explicitly UTC OPEN timestamps. Existing strict V0.2 loader is reused. Files with forming/future last candles are rejected, not silently trimmed. Timestamp correctness remains a source declaration; a forged historical time cannot be independently detected.

The browser sends decoded UTF-8 text; `input.csv` preserves that received text, and the recorded SHA-256 identifies the actual bytes parsed. This is not a promised hash of the original file's byte encoding/BOM. Bundled Demo always forces synthetic provenance and 60-second interval regardless of attempted labels.

Latest-bar analysis uses only candles through the last completed candle. Its data availability time is bar OPEN+interval. It has no future entry price or outcome. Older than max(120seconds,2intervals) is labelled historical; more recent data remains unverified. **All snapshots explicitly set actionable=false and execution_enabled=false**, regardless of direction or freshness. The UI says this is analysis only.

Latest-bar risk state is a **fresh independent100-unit virtual account**, not a broker account and not the final backtest balance. The UI discloses this. Latest optional ML is trained on a prefix ending five bars before the latest signal; all labels settle before that cutoff. The existing core module is reused unchanged. Momentum is evidence-only and cannot change the default decision.

Backtesting is separate and uses the verified original expanding-window V0.3 engine and final20% holdout. Short histories can still show a warmup/last-bar analysis; the UI honestly marks backtesting as insufficient rather than inventing a result. Users can disable backtesting to run snapshot-only. Each requested report is persisted in its own run directory with original audit JSONL/CSV/JSON/HTML.

## Running and stopping

```powershell
python -m localbot
```

For a different local port or without opening the external browser:

```powershell
python -m localbot --port 8766 --no-browser
```

For a separately chosen local storage directory, use `--data-dir "C:\path\local-session-data"`. Default storage is inside the project at runtime/localbot. This command is for a local desktop, not public hosting. Python itself is not bundled. Double-click behavior was not exercised interactively; the same Python server startup and browser interactions were exercised directly.

The Stop button ends the local HTTP server. A calculation already accepted is allowed to finish saving before process exit. Incomplete queued/running metadata from an interrupted process is marked interrupted after restart; the user can rerun. No folders are deleted by the app.

## Local service boundaries

The stdlib server binds only127.0.0.1. Explicit Host checks, same-origin POSTs and a per-start random local token protect the local session. Static paths and download routes are allowlisted; no arbitrary file browsing, broker URLs, credentials or subprocess execution are exposed. There is no CORS allowance and no network-price client. Requests use a bounded queue (one calculation executing, at most one additional waiting); over-capacity requests return busy. Request size and input limits are enforced on the server as well as the UI. Tokens and CSV contents are not logged.

HTML uses only local CSS/JS with a restrictive content policy. User-supplied labels/evidence are inserted as text rather than HTML. The local tool does not provide isolation from another user/process already able to access this computer/loopback port, and it is not intended for shared/public hosting. Saved uploads are ordinary private local files; this release adds no remote storage or telemetry.

## Verification — 2026-10-28

**86/86 tests PASS** on Windows / Python3.13.15 (64 previous +22 local-bot tests). Checks cover forced Demo provenance, upload declarations/strict config, future-bar rejection, historical/recent labels without actionable authority, ML chronological bounds, short-history honesty, original Demo backtest parity, no-overwrite reports, bounded queue, Host/Origin/token checks, safe paths/downloads, input caps, actual local HTTP jobs, restart persistence, corrupt/incomplete metadata handling and server shutdown. Tests communicate only with their own ephemeral127.0.0.1 servers; prior offline engine tests still pass.

Installed Chrome end-to-end checks exercise Demo, CSV upload, literal HTML-in-label handling, malformed/future CSV errors, ML, independent snapshot download, report link, chart selection, configuration-change notice, history reload and the actual Stop button. At1440×1100 and390×844, no page-wide overflow, page errors, unexpected console errors or external network requests. Screenshots inspected. One UI timing race during asynchronous file reading was corrected so a previous completed status cannot masquerade as a new upload result.

The original `sniper/*.py` and experimental algorithm source remain unchanged. Both prior V0.3 report audits and the momentum suite accounting/provenance audit continue to pass. Exported code is retested, manifests/ZIP integrity and canonical/export byte equality are checked; runtime uploads/jobs are excluded from deliverables.

No real-market validation, intrabar feed, guaranteed accuracy/profit, Quotex connection, live execution, Telegram delivery, remote reviewer or cloud deployment is claimed. The bot UI is operational for local CSV/Demo analysis; those separate capabilities remain pending.
