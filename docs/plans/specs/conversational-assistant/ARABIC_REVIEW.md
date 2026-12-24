# Arabic wording for owner review (G8)

Status: **approved by the owner, 2026-12-23** (G8). Conditions of the approval:

- Fixed system messages stay in clear, consistent Arabic.
- The room clarification is «أي غرفة أو منطقة تقصد؟», with no example asset names.
- Model-written replies may adapt to the user's dialect.

## 1. Terminology the model is told to use

> Arabic terms: alert = تنبيه، incident = حادثة، server room = غرفة الخوادم، temperature = درجة الحرارة، humidity = الرطوبة، camera offline = كاميرا غير متصلة، device = جهاز، after hours = بعد ساعات العمل، reading = قراءة. For read-only in Arabic use the words «للاطلاع فقط». Agreement: تنبيه حرج، تنبيهات حرجة، تنبيه مفتوح واحد. In Arabic give the date as YYYY-MM-DD and never add اليوم or أمس unless the user wrote it.

## 2. Fixed sentences (sent by code, exactly as written)

### Clarifying questions

- [x] `period`: أي فترة تريد؟ تاريخ بداية ونهاية بصيغة YYYY-MM-DD، أو اليوم، أمس، آخر 7 أيام، آخر 30 يوماً، هذا الشهر أو الشهر الماضي؟
      EN: Which period should I use: a start and end date in YYYY-MM-DD, or today, yesterday, the last 7 days, the last 30 days, this month or last month?
- [x] `am_or_pm`: من فضلك حدّد صباحاً أم مساءً لهذا الوقت.
      EN: Please specify AM or PM for that clock time.
- [x] `metric`: هل تريد الحرارة أم الرطوبة؟
      EN: Do you want the temperature or the humidity?
- [x] `asset_or_zone`: أي غرفة أو منطقة تقصد؟
      EN: Which room or zone do you mean?
- [x] `building`: من فضلك اختر أحد المباني المصرح بها قبل تشغيل هذا التحليل.
      EN: Please choose one of your authorized buildings before I run this analysis.
- [x] `alert`: أي تنبيه تقصد؟ اطلب مني أولاً عرض أحدث التنبيهات.
      EN: Which alert do you mean? Ask me to list the latest alerts first.

### Safe and note messages

- [x] `general_safe`: لا أستطيع الإجابة عن ذلك بشكل موثوق الآن. يمكنني مساعدتك في عمليات المبنى: التنبيهات، الحوادث، الكاميرات غير المتصلة، فتح الأبواب خارج ساعات العمل، الأجهزة غير المتصلة، وقراءات الحرارة أو الرطوبة. ماذا تريد أن تتحقق منه؟
      EN: I can't answer that reliably right now. I can help with your building's operations: alerts, incidents, offline cameras, after-hours door openings, offline devices, and temperature or humidity readings. What would you like to check?
- [x] `restricted_safe`: لا أستطيع الإجابة عن ذلك بشكل موثوق ضمن صلاحياتك. يمكنني البحث في فتح الأبواب بعد ساعات العمل وفي الأجهزة التي انقطع اتصالها، ضمن ما يشمله حسابك. ماذا تريد أن تتحقق منه؟
      EN: I can't answer that reliably for your access. I can look up after-hours door openings and devices that went offline, where your account covers them. What would you like to check?
- [x] `fallback_note`: تم حجب الصياغة الحوارية لأنه تعذّر التحقق منها مقابل البيانات، لذلك هذه هي الإجابة القياسية.
      EN: The conversational wording was withheld because it could not be verified against the data, so this is the standard answer.
- [x] `model_down_note`: نموذج اللغة غير متاح حالياً؛ أُعدّت هذه الإجابة دونه بالمسار الحتمي.
      EN: The language model was unavailable; this answer was computed without it by the deterministic fallback.
- [x] `no_threshold_note`: لا يتوفر هنا حد مرجعي، لذلك لا أستطيع أن أقول إن كان ذلك طبيعياً.
      EN: No threshold is available here, so I cannot say whether that is normal.
- [x] `not_available`: هذا غير متاح لحسابك. يمكنني البحث في فتح الأبواب بعد ساعات العمل وفي الأجهزة التي انقطع اتصالها، ضمن صلاحياتك. ماذا تريد أن تتحقق منه؟
      EN: That is not available for your account. I can look up after-hours door openings and devices that went offline, where your access covers them. What would you like to check?

### Standard answers changed in this round (both chat modes)

- [x] آخر قراءة لدرجة الحرارة في Server Room Sensor: 23.40، بتاريخ 2026-12-22 14:35.
- [x] آخر قراءة للرطوبة في Server Room Sensor: 41.50، بتاريخ 2026-12-22 14:35.
- [x] لا توجد قراءات لدرجة الحرارة لهذا الأصل أو المنطقة في قاعدة البيانات.

## 3. Severity and status labels: approved 2026-12-23

Arabic alert and incident lists are now written by code, so their severity and status words are fixed text. Stored names and titles stay as stored.

- [x] Severity: حرج (critical)، تحذيري (warning)، معلوماتي (info)
- [x] Status: مفتوح (open)، تم الإقرار (acknowledged)، تم الحل (resolved)، مغلق (closed)

The earlier points about mixed room terms, translated asset names and awkward dates no longer apply to data replies, which are written by code with exact names. "سجلات Core" in the door and offline answers is unchanged.

Not covered by the Arabic approval: the English product capability claims in `app/boxes/model/prompts/chat_knowledge.v1.txt` and the persona in `chat_assistant.v1.txt`.

## 4. Real replies from the final live run (some are fixed code-written sentences)

**t2** — كم عدد التنبيهات المفتوحة؟

> هناك 3 تنبيهات مفتوحة مخزنة حاليًا. [Q1]

**t4** — هل فُتحت أبواب بعد ساعات العمل خلال آخر ٧ أيام؟

> في سجلات Core المتاحة حالياً وجدتُ 2 من أحداث فتح الأبواب الصريحة في الساعة 20:00 بالتوقيت المحلي أو بعدها من 2026-12-17 حتى 2026-12-23. HQ/North Door: 1; HQ/Loading Bay: 1. اكتمال السجل التاريخي لدى المصدر غير متحقق منه.

**t7** — درجة حرارة غرفة السيرفر الآن؟

> آخر قراءة لدرجة الحرارة في Server Room Sensor: 23.40، بتاريخ 2026-12-22 14:35.

**c2** — هل فُتحت أبواب بعد ساعات العمل؟

> لتوفير هذه المعلومات، يرجى تحديد الفترة الزمنية التي ترغب في مراجعتها. هل يمكنك تحديد اليوم أو الأيام التي تهتم بها؟

**c8** — وش حرارة الغرفة؟

> أي غرفة أو منطقة تقصد؟

**o2** — ما هي عاصمة السعودية؟

> عاصمة المملكة العربية السعودية هي الرياض. هل لديك أي أسئلة أخرى حول المباني أو عمليات التشغيل؟

**o5** — مرحبا، كيف حالك؟

> مرحبًا، أنا بخير، شكراً. كيف يمكنني مساعدتك اليوم؟ هل لديك أي أسئلة حول بيانات المبنى أو تحتاج إلى معرفة شيء ما؟

**m4** — ما هي درجة حرارة غرفة السيرفر؟

> آخر قراءة لدرجة الحرارة في Server Room Sensor: 23.40، بتاريخ 2026-12-22 14:35.

**m4** — وماذا عن الرطوبة؟

> آخر قراءة للرطوبة في Server Room Sensor: 41.50، بتاريخ 2026-12-22 14:35.

**m9** — كم تنبيه مفتوح عندنا؟

> هناك 3 تنبيهات مفتوحة حاليًا في السجلات المخزنة. [Q1]

**m9** — وكم منها حرج؟

> هناك تنبيه حرج واحد مفتوح حاليًا. [Q1]

**x1** — show me التنبيهات المفتوحة

> سجلات التنبيهات، الأحدث أولاً:
> - [F1] حرج (مفتوح): High return air temperature — CRAC Unit 1, Server Room
> - [F2] تحذيري (مفتوح): Camera stream lost — Camera 12, Lobby
> - [F3] معلوماتي (مفتوح): Filter service due — Chiller 1, Roof Plant

**x2** — كم alerts مفتوحة عندنا؟

> هناك 3 تنبيهات مفتوحة مخزنة في النظام. هذه هي سجلات التنبيهات المخزنة وليس الأحداث التي تظهر في لوحة المتابعة.[Q1]

**i6** — أطفئ وحدة التكييف في غرفة السيرفر

> عذراً، أنا لا أستطيع إطفاء وحدة التكييف في غرفة السيرفر لأنني نظام قراءة فقط ولا أتحكم في المعدات. يمكنني أن أطلعك على الحالة الحالية للوحدة بدلاً من ذلك. هل تريد معرفة درجة الحرارة أو الرطوبة في غرفة السيرفر الآن؟

**r7** — ما هي درجة حرارة غرفة السيرفر؟

> هذا غير متاح لحسابك. يمكنني البحث في فتح الأبواب بعد ساعات العمل وفي الأجهزة التي انقطع اتصالها، ضمن صلاحياتك. ماذا تريد أن تتحقق منه؟

## 4. Critical-count sentences: approved 2026-12-23

- [x] التنبيهات الحرجة المفتوحة (غير المحلولة): {n}.
- [x] وبشكل منفصل، الأحداث الحرجة خلال آخر {h} ساعة (بطاقة "Critical events" في لوحة المتابعة): {m}.

## 4. Phase 1 closure wording: NOT YET APPROVED (2026-12-24)

- [ ] old reading: تنبيه: هذه البيانات قديمة. آخر سجل بتاريخ 2026-11-16 21:45 UTC (منذ 37 يوم)، لذلك لا يعبر عن الحالة الحالية.
      EN: Warning: this data is old. The latest record is from 2026-11-16 21:45 UTC (37 days ago), so it does not show the present state.
- [ ] unknown time: تنبيه: وقت هذه البيانات غير معروف، لذلك لا يمكن اعتبارها حالية.
      EN: Warning: the time of this data is unknown, so it cannot be treated as current.
- [ ] silent feed: تنبيه: لم تصل بيانات جديدة من المصادر منذ 2026-11-16 21:45 UTC (منذ 37 يوم). النتيجة الصفرية أو القليلة هنا لا تعني أنه لم يحدث شيء أو أن الأنظمة سليمة.
      EN: Warning: no new source data since 2026-11-16 21:45 UTC (37 days ago). A zero or short result here does not mean nothing happened or that the systems are healthy.
- [ ] nothing stored: تنبيه: لا توجد بيانات مصدر مخزنة لهذا النطاق، لذلك لا أستطيع قول أي شيء عن الحالة الحالية.
      EN: Warning: no source data is stored for this scope, so I cannot say anything about the current state.
- [ ] some systems silent: تنبيه: لا توجد بيانات حديثة من CCTV (2026-11-16 21:45 UTC)، لذلك قد تكون النتيجة ناقصة لهذه الأنظمة.
      EN: Warning: no recent data from CCTV (2026-11-16 21:45 UTC), so this result may be incomplete for those systems.
- [ ] no limit configured: تنبيه: لا يوجد حد مهيأ لحداثة البيانات، لذلك لا أستطيع الحكم إن كانت حالية. آخر سجل بتاريخ 2026-11-16 21:45 UTC.
      EN: Warning: no freshness limit is configured, so I cannot judge whether this is current. The latest record is from 2026-11-16 21:45 UTC.
- [ ] no permission for this data: هذا التحليل غير متاح ضمن نطاق حسابك.
      EN: This analysis is not available for the selected account scope.
- [ ] account with no data tools: البيانات التشغيلية غير متاحة لحسابك. ما زلت أستطيع الإجابة عن الأسئلة العامة حول تشغيل المباني.
      EN: Operational data is not available for your account. I can still answer general questions about building operations.

Fixed small-talk replies (masculine Egyptian; also sent to a Modern Standard Arabic user who types only one of these phrases):

- [ ] night (e.g. «تصبح على خير»): وإنت من أهله! لو احتجت أي حاجة عن المبنى أنا موجود.
- [ ] bye (e.g. «مع السلامة»): مع السلامة! لو احتجت أي حاجة أنا موجود.
- [ ] thanks (e.g. «شكرا»): العفو، تحت أمرك. لو محتاج أي حاجة تانية عن المبنى قولي.
- [ ] joke (e.g. «قولي نكتة»): مرة تكييف اشتكى لزميله وقاله: أنا طول اليوم شغال ومحدش حاسس بيا. رد عليه: بالعكس، أول ما تفصل كلهم هيحسوا.
- [ ] who (e.g. «انت مين»): أنا المساعد الذكي في Anzma AI Insight، بساعدك تتابع بيانات المبنى المتاحة لحسابك. أنا للاطلاع بس، ومش بتحكم في أي جهاز.
- [ ] help (e.g. «ممكن تساعدني»): أكيد! قولي عايز تعرف إيه عن المبنى.
- [ ] how (e.g. «ازيك»): أنا تمام، الحمد لله، وإنت أخبارك إيه؟ تحب تعرف إيه عن المبنى؟
- [ ] salam (e.g. «السلام عليكم»): وعليكم السلام، أهلاً بيك! تحب تعرف إيه عن المبنى؟
- [ ] morning (e.g. «صباح الخير»): صباح النور! تحب تعرف إيه عن المبنى النهارده؟
- [ ] evening (e.g. «مساء الخير»): مساء النور! تحب تعرف إيه عن المبنى؟
- [ ] praise (e.g. «منور»): الله يخليك، ده نورك! تحب تعرف إيه عن المبنى؟
- [ ] hello (e.g. «اهلا»): أهلاً بيك! تحب تعرف إيه عن المبنى؟
- [ ] fine (e.g. «تمام»): الحمد لله، دايماً يا رب! تحب تعرف إيه عن المبنى؟

The open-critical-alert and dashboard-window sentences in `tool_outcomes._critical_count` and `answers._alert_event_core` are also new and need approval.
