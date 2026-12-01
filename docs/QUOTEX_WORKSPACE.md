# مساحة Quotex داخل التطبيق — 2026-10-28

**تحديث لاحق:** مسار RSI على Demo تحقق فعلياً، وزادت أوامر الإعدادات والتطبيق وفتح قائمة المؤشرات بالأيقونات المعروفة. شوف [الدليل الحالي ونتائج التحقق](INDICATOR_WORKSPACE.md). التفاصيل التالية كتحتافظ بسجل النسخة الأولى وحدود اختبارها؛ خلاصة التحقق الجديدة كتقدّم عليها. قراءة الشموع الآلية ما زالت غير مربوطة.

## كيفاش تفتحها

1. شغّل Start-Bot.cmd وافتح البوت المحلي. اضغط **فتح مساحة Quotex**.
2. كتفتح نافذة Desktop: البوت فاليمين وQuotex فاليسار. اضغط **فتح Quotex** فالجهة العليا. الموقع الرسمي تفتح فعلاً فهاد البيئة؛ الحساب والشارت مازال ما تحققوش.
3. دخل للحساب بيدك وسط صفحة الموقع، واختار Demo بنفسك. البرنامج ما كيقراش الباسورد ولا كيدخلو ولا كيستخرج جلسة من متصفح آخر.
4. **قراءة الواجهة** كترجع غير عناصر المؤشرات الظاهرة اللي قدر المساعد يتعرف عليها. **لقطة محلية (تجريبي)** كيحاول التقاط الصورة محلياً. فهاد البيئة اللقطة خرجات فارغة/غير متاحة، لذلك كيمتنع وما كيحفظش صورة فارغة كأنها نجاح. تحليل الصور الآلي ماشي مفعل.
5. قبل أوامر المؤشرات، علّم بأنك تأكدت من اختيار Demo. جرّب طلب واحد واضح، وراجع النتيجة الظاهرة. عند الغموض أو عنصر غير معروف، المساعد كيمتنع بلا تغيير.

الأوامر المحدودة: `فتح المؤشرات`، `زيد RSI`، `زيد EMA`، `زيد MACD`، `زيد ATR`، و`الفترة 14` إذا كانت خانة فترة مؤشر معروفة ومفتوحة. الفترة من2 حتى200. من الأفضل فتح قائمة المؤشرات أولاً، ثم اختيار المؤشر، ثم فتح إعداداته يدوياً قبل طلب تغيير الفترة.

**تغيير خانة الفترة ماشي دليل أنها تطبقات فالشارت.** إذا كان زر حفظ/تطبيق، كتراجعو وتأكد النتيجة يدوياً؛ المساعد ما كيكليكش أزرار عامة ومبهمة. ما كاين حتى أمر لشراء، بيع، إيداع، سحب أو تنفيذ صفقات.

## شنو خدام وشنو باقي

خدام: مكان المتصفح داخل نافذة التطبيق، صفحة الموقع الرسمية، البوت حداها، الدخول اليدوي، قراءة عناصر UI المعروفة، رفض اللقطة الفارغة بوضوح، وقواعد أوامر المؤشرات مع حالة وأدلة لكل طلب. الاستجابة ما كتقولش أن المؤشر تطبّق حتى إذا غير ترسلات نقرة.

**باقي غير متحقق:** شارت Quotex داخل حساب Demo، أسماء وأزرار المؤشرات الحقيقية فالحساب، تطبيق إعداداتها، والقدرة على استعمال بيانات أسعارها. ما دخلنا حتى حساب وما تجرّبات حتى عملية.

**ماشي مفعل:** تحليل الصور آلياً بنموذج رؤية، استخراج تاريخ شموع دقيق من pixels، ولا بث أسعار إلى EMA/RSI/ML agents. هاد agents ديال الإشارات باقين كيخدمو على CSV. وجود الشارت فنافذة التطبيق أو حفظ صورته ما كيعنيش أنهم ولاو كيشوفو ويفهمو كل حركة تلقائياً. هاد التمييز باين فالواجهة وAPI.

## Architecture and permissions

Electron45.1.0 uses independent native [WebContentsView panels](https://www.electronjs.org/docs/latest/api/web-contents-view), rather than a page attempting to read a cross-origin iframe. This follows the documented [native embedding option](https://www.electronjs.org/docs/latest/tutorial/web-embeds). No frame headers, HTTPS checks, same-origin protections, browser security flags, CAPTCHA, platform access blocks or quote endpoints are bypassed.

The local bot and remote site have separate web contents. All renderers have nodeIntegration=false, contextIsolation=true and sandbox=true. Remote site pages have no preload or workspace IPC access. Only the trusted local shell can invoke narrow IPC actions; sender and sender-frame URL are checked. Navigation allows only the exact official quotex.com/qxbroker.com hosts over HTTPS; extra ports, credential-containing URLs and external destinations are rejected. Popups are denied. This also means external OAuth login/popups are not supported by this version; login must work manually within the allowed page.

The broker browser has its own persistent profile under runtime/localbot/workspace/browser-profile. Normal browser authentication storage stays there; code does not read/export cookies, browser tokens, storage or passwords. Profiles, captures, actions and all other runtime user data are excluded from ZIPs and Git. Login/OTP forms and detected access-block pages cause observation/capture to abstain. Permissions are not enabled for remote pages. Profiles are local files, not an isolation guarantee against other software/users already able to access the device.

The UI observer returns only recognized visible indicator/menu/period metadata and a chart-surface-present flag. It explicitly returns can_read_candles=false. The controller uses exact allowlisted indicator labels and explicit bounded grammar. It chooses no ambiguous control, reads no login input values, modifies only a uniquely labelled period field within a recognized indicator settings dialog, and never interprets arbitrary instructions or executes user-supplied JavaScript. Unrecognized localizations or a changed Quotex UI will abstain rather than be guessed.

Local action logs contain timestamp, requested bounded operation, result, selected UI evidence, adapter source SHA-256 and Electron version. Any valid captures are saved locally with IDs/checksums and are never sent to a remote AI service. Empty/unpainted frames are rejected; this runtime currently reports capture_unavailable. No paid/free API access is assumed. This native browser is not an official Quotex API or permission to scrape/store/reuse quote history; that remains unverified. Automated trade execution remains outside scope.

## Installation and provenance

The full Windows download includes the official Electron45.1.0 win32-x64 runtime, its MIT license and Chromium third-party notices. Python3.11+ is still required for the bot. Node/npm are not required for the full runtime bundle.

For source-only delivery: install Node.js22.12+ and run Setup-Desktop.cmd once. This executes npm ci from the pinned lockfile and the vendor install-electron script. Internet access is needed for that setup; a runtime download can be large. The CSV bot works without the desktop runtime.

Selected npm version/license/integrity were checked from npm metadata. The vendor script did not complete its download in this environment; the official release archive was downloaded through standard HTTPS and verified against the checksum shipped in the pinned npm package before extraction. Runtime URL:
`https://github.com/electron/electron/releases/download/v45.1.0/electron-v45.1.0-win32-x64.zip`

Archive SHA-256: `55eaba17abff7b5bba6c3bbc85068967379024fe742fe9c7fdba9118922ccbe2` (158224448bytes). No unofficial mirror, binary patch or security-flag workaround was used. npm audit reported0 known dependency advisories for the selected dependency tree at this run; that is not a security certification of the application/runtime/site.

## Verification and limits

- **90/90 Python tests PASS**, including session-protected launcher routing, no arbitrary executable/URL arguments, missing-runtime handling, process reuse and previous86 local-bot checks.
- **3/3 Node policy tests PASS:** exact destinations, local-origin validation, bounded indicator commands, and rejection of trade/login/script requests.
- Browser fixture tests verify menu/RSI/period interaction, amount unchanged and zero trade clicks, ambiguity abstention, no password value in results, and blocked-site abstention. These are **LOCAL FIXTURE tests, not Quotex results**.
- The actual Electron main process, preload, IPC and three native web contents were tested together with all broker HTTPS deliberately served by an explicitly labelled local test fixture in a separate test profile. Manual Demo confirmation, observation, menu, RSI, period field update, trade-request rejection, explicit capture-unavailable handling, auth capture block and isolated renderer preferences PASS. A pixel-valid native capture was not established; no blank frame is counted as success. No genuine account or quote source was used in that test.
- Playwright's Electron debugger handshake did not complete with this runtime; native integration was verified directly with Electron's own SDK harness. Child GPU warnings appeared during one fixture exit; the native harness completed successfully. They do not establish real-site compatibility. Native page capture also produced empty/unpainted frames in this environment; retries and content checks now report capture_unavailable rather than recording fake capture success.
- A separate one-shot **real public official-homepage navigation**, without interception, reached `https://quotex.com/es` in the embedded browser. It returned page_loaded_unverified and no recognized indicator controls. The Windows application screenshot was inspected and showed the real public homepage next to the bot. No login, account creation, Demo chart access, order or real-site indicator operation was attempted. The site's automatic language selection is not a user preference or a verified adapter locale.
- Direct HTTP HEAD probing earlier returned403 for quotex.com and DNS failure for qxbroker.com in this environment. Normal native browser navigation later loaded the public homepage. This does not establish that all pages, sessions or quote feeds are reachable.
- BrowserWindow.capturePage did not include native child panels in its image. Whole-window visual verification used the Computer Use capture of the actual Windows app. Native fixture screenshots must not be mistaken for full composite screenshots or actual Quotex evidence.
- Original strategy/experiment sources and prior report audits remain unchanged and verified. All staged source/portable downloads are byte checked; code/runtime manifests and ZIP hashes are provided. No user profiles, cookies or captures are included in release archives.

The remaining account/chart check needs the user to log in manually and select Demo. Actual automatic signal analysis from Quotex prices, visual AI, generalized natural-language indicator control, Telegram and hosting remain pending. There is no claimed win rate or profitability.

## Navigation status correction — 2026-10-28

A user-supplied screenshot showed an actual chart labelled CUENTA DEMO inside the workspace, together with a loading status and navigation_not_allowlisted warning. This establishes a visible Demo-labelled chart at that moment; it does not establish machine-readable prices, recognized indicator controls, or successful agent analysis. The screenshot's asset was labelled OTC; no external price equivalence or source license is inferred.

The previous UI mixed blocked outgoing-navigation warnings with current-page observation failures. It also used did-start-loading for the top-level status, allowing subframe activity to affect that status. The fix separates warnings from operation results, tracks main-frame navigation using Electron's structured event details, restores the previous committed-page status when an outgoing navigation is prevented, and marks a successful main-frame commit ready without waiting for every subresource. The allowlist remains unchanged. The event shapes follow the [official webContents documentation](https://www.electronjs.org/docs/latest/api/web-contents).

Observation evidence and navigation diagnostics expose only origins, frame category and view category; paths, query strings, fragments and credentials are excluded. A warning does not itself establish why the user's particular navigation was attempted. Its exact origin and recognized indicator controls still require a fresh observation after reopening the updated workspace. A visible chart is not OHLC data. Unknown controls/localizations still abstain.

Verification after the correction: 90 Python tests and 6 Node tests pass. The actual native main/preload/IPC fixture also verifies that a blocked outgoing link remains blocked, the current approved page can still be observed, subframe navigation does not change the main-page loading status, secrets in the test URL are excluded, and the shell displays a separate warning without overwriting successful observation. No trades are clicked; native capture remains capture_unavailable in this environment. These tests use an explicitly local fixture, not the user's live account.

The live authenticated window was left open. Close only the SNIPER workspace window and reopen it from the local bot to load the correction; the existing local profile is retained. Then press قراءة الواجهة and inspect الأدلة والحالة الدقيقة. Confirm Demo manually before issuing any indicator request. Real-site observation, actual indicator application and numeric candle ingestion remain pending.
