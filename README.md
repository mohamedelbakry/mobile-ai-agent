# أجنتك الخاص — Mobile AI Agent

[![tests](https://github.com/mohamedelbakry/mobile-ai-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/mohamedelbakry/mobile-ai-agent/actions/workflows/tests.yml)

أجنت ببيئة وأدوات، مش بوت شات. الموديل بيشتغل في حلقة: يطلب أداة، يشوف النتيجة، يقرر الخطوة اللي بعدها، لحد ما يخلص الطلب. بتكلمه من تيليجرام، من موبايلك.

- أدوات ملفات — قراءة وكتابة وعرض، كلها محصورة في مجلد شغل واحد
- ويب — جلب صفحات و APIs وبحث (ومتصفح حقيقي اختياري بـ Playwright)
- شل — **مقفول افتراضياً**، بيتفتح بمفتاح في الإعدادات (اقرا قسم الأمان قبل ما تفتحه)
- واجهة تيليجرام — من الموبايل، بدون webhook وبدون بورت مفتوح
- مجاني — موديل بطبقة مجانية (Groq أو Gemini)

## الحالة — اقرا ده الأول

ده **نموذج محلي (prototype)**، مش خدمة جاهزة ولا مؤمّنة:

- **ما اتعملش نداء حقيقي للموديل.** الكود اتختبر على موديل وهمي (mock)، مش على Groq ولا Gemini. أول ما تحط مفتاحك، `python -m app --check` بيقولك النتيجة.
- **الـ Dockerfile عمره ما اتبنى ولا اتشغل.** مكتوب بس مش متجرب.
- **بوت تيليجرام اتختبر على API وهمي**، مش على توكن حقيقي.
- فيه **54 اختبار** ناجحين على Python 3.10 و 3.12 (على GitHub Actions)، وكلهم بيشتغلوا من غير إنترنت ولا مفاتيح.

يعني: الأساس سليم ومختبَر، واللي ناقص هو التشغيل الحقيقي بمفاتيحك. لو حصل خطأ في أول تشغيل، ده متوقع ومش مفاجأة.

---

## 1. إيه اللي بيقدر يعمل

| الأداة | بتعمل إيه |
| --- | --- |
| `write_file` | إنشاء أو تعديل ملف نصي |
| `read_file` | قراءة ملف |
| `list_files` | عرض محتويات مجلد |
| `http_fetch` | جلب صفحة أو API وتحويل الـ HTML لنص |
| `web_search` | بحث ويب (DuckDuckGo) وترجيع لينكات وملخصات |
| `browser` | فتح صفحة في Chromium حقيقي (اختياري، بيحتاج تثبيت زيادة) |
| `shell` | تنفيذ أوامر لينكس — **مقفول افتراضياً**، شوف `ENABLE_SHELL` تحت |
| `remember` / `recall` / `forget` | ذاكرة دائمة: حقائق بتتحفظ في ملف SQLite وبتفضل بعد أي restart |
| `github_repos` / `github_file` / `github_issues` | قراءة حساب جيت هاب بتاعك (توكن `GITHUB_TOKEN`) |
| `gmail_search` / `gmail_read` | قراءة إيميلاتك، بحث وفتح رسالة بس — مفيش إرسال (`GMAIL_*`) |

**الملفات اللي بتبعتلها للبوت**: PDF بيتقرا نصه، الرسائل الصوتية بتتفرّغ نص بـ Whisper على نفس مفتاح الموديل (Groq بيوفره مجاناً)، والصور بتتحفظ وبيتقوله بصراحة إن الموديل الحالي مش بيشوف صور. أي حاجة مش قادر يقراها بيرد بجملة مفهومة، مش بيسكت.

مثال:

> **أنت:** اعمل ملف اسمه todo.md فيه 3 حاجات مطلوبة مني النهاردة
> **الأجنت:** ⚙ write_file(todo.md) → كتبت الملف، فيه 3 عناصر.

---

## 2. التشغيل في 10 دقايق

محتاج 3 حاجات، كلها من الموبايل وببلاش: **مفتاح موديل**، **توكن بوت**، و**الـ id بتاعك في تيليجرام**.

### الخطوة 1: مفتاح الموديل (مجاني)

**Groq** (الافتراضي):

1. افتح <https://console.groq.com>
2. سجّل دخول بـ Google أو GitHub
3. **API Keys** → **Create API Key** → **Copy**
4. المفتاح بيبدأ بـ `gsk_`

**أو Gemini**: <https://aistudio.google.com/apikey> ثم `MODEL_PROVIDER=gemini`.

**أو الاتنين مع بعض** (المستحسن): سيب `MODEL_PROVIDER=groq` وحط كمان
`GEMINI_API_KEY`. ساعتها عندك سلسلة موديلات:

- **السؤال القصير** بيروح للموديل الصغير السريع (أسرع رد وأرخص في التوكنز).
- **الشغل التقيل** (أدوات، سياق طويل، صورة) بيروح للموديل الأقوى.
- **لو مزوّد رجّع 429 أو 503 أو أي خطأ**، الطلب بيتنقل تلقائي للمزوّد اللي بعده
  بدل ما يبوظ. كل مزوّد في السلسلة بيتكلم نفس البروتوكول، فإضافة مفتاح تاني
  (`CEREBRAS_API_KEY`, `OPENROUTER_API_KEY`, `COHERE_API_KEY`) بتوسّع السلسلة
  من غير أي كود جديد.

**الملفات**: أي ملف تبعته بيتحفظ نسخة منه في قاعدة البيانات، فلو السيرفر عمل
restart الملف بيرجع لوحده لما حد يطلبه. آخر 40 ملف، وحد أقصى 4 ميجا للملف.

**الوقت**: أي طلب ليه حد زمني (150 ثانية) وبيقف لوحده ويقول إنه وقف،
فمش ممكن طلب واحد بطيء يخلّي باقي رسايلك من غير رد. والصفحة بتقول «لسه شغال...»
بعدد الثواني بدل ما تفضل سرحانة.

**الدخول**: مفيش مفتاح في اللينك ولا في التطبيق. الصفحة بتطلب كود 6 أرقام
بيصلح 10 دقايق، الكود بيتوافق عليه مرة واحدة على السيرفر
(`python -m app --approve-code 123456`)، وبعدها الجهاز بياخد توكن طويل
متخزّن كـ hash بس، في كوكي HttpOnly. تقدر تشوف الأجهزة
(`python -m app --devices`) وتلغي أي واحد (`--revoke-device ID`).

**الصوت**: فيه أداة `say` بتحوّل أي كلام لملف صوت حقيقي وبتبعتله فويس نوت
على تيليجرام (Gemini TTS الأول، ولو مشغول Groq Orpheus). المدة بتتقري من الملف
نفسه قبل ما يقول إنه نجح.

**الصور**: بتتقري بـ Gemini الأول (بيقرا عنوان الشارت والخطوط والألوان صح)،
ولو Gemini مشغول بيرجع لـ Groq. الصورة اللي مش واضحة بيرد يقول مش شايفها كويس،
مش بيخترع.

### الخطوة 2: بوت تيليجرام

1. في تيليجرام ابحث عن **@BotFather**
2. ابعتله `/newbot`
3. اسم، ثم يوزرنيم لازم ينتهي بـ `bot`
4. انسخ التوكن اللي شكله `7123456789:AAH...`

### الخطوة 3: الـ id بتاعك

1. حط التوكن في `.env` (من غير `TELEGRAM_OWNER_ID`)
2. شغّل `python -m app` — هيقولك إنه مش هيشتغل من غير owner id
3. ابعت للبوت أي رسالة: هيرد عليك بـ **رقمك** وبيقولهالك بس، ومش هيعمل حاجة تانية
4. حط الرقم في `.env`:
   ```env
   TELEGRAM_OWNER_ID=123456789
   ```
5. شغّل تاني. أي حد تاني يراسله، البوت يرفضه ويرجّعله رقمه هو.

البوت **بيقفل على المالك** ومش بيدّي الملكية لأول واحد يكلمه.

### الملف النهائي

```bash
cp .env.example .env
```

```env
MODEL_PROVIDER=groq
MODEL_API_KEY=gsk_xxxxxxxxxxxxxxxx
TELEGRAM_BOT_TOKEN=7123456789:AAHxxxxxxxxxxxxxxxx
TELEGRAM_OWNER_ID=123456789
ENABLE_SHELL=false
```

```bash
pip install -r requirements.txt
python -m app
```

**مهم:** خلي مفاتيحك في `.env` بتاعك بس، ومتبعتهمش في أي شات ولا ترفعهم على جيت هاب. `.env` متسجل في `.gitignore`، ولو مفتاح اتكشف يوم، اعمله revoke من عند المزود على طول.

### الذاكرة وحساباتك

- **الذاكرة**: ملف SQLite في `MEMORY_PATH` (افتراضي `./data/memory.db`)، أو قاعدة libSQL مستضافة (Turso) لو ظبطت `TURSO_DATABASE_URL` و `TURSO_AUTH_TOKEN`. على استضافة الديسك بتاعها مؤقت، الملف بيعيش مع restart العملية وبيضيع مع الـredeploy؛ قاعدة Turso بتعيش مع الاتنين. نفس الـSQL في الحالتين. الأجنت بيحفظ حقائق قصيرة بأداة `remember`، وبيبحث بـ `recall`، وبيمسح بـ `forget`. في أول كل محادثة بيتحط قدام الموديل من 4 لـ 8 حقائق بس، بحد أقصى 1200 حرف، عشان الذاكرة ما تاكلش الـ context. لو المسار مش دائم (زي Render المجاني) الذاكرة بتضيع مع كل restart — حطها على disk دائم لو عندك.
- **جيت هاب**: `GITHUB_TOKEN` بتوكن قراءة بس (fine-grained: Contents و Issues قراءة). أدوات قراءة: المستودعات، ملف، issues، و issue واحد.
- **جيميل**: `GMAIL_CLIENT_ID` و `GMAIL_CLIENT_SECRET` و `GMAIL_REFRESH_TOKEN`. قراءة وبحث بس، مفيش إرسال ولا مسح.

---

## 3. يشغل فين؟

### أ) على الموبايل نفسه (Termux) — أسرع طريقة

Termux من F-Droid (مش Play Store):

```bash
pkg update && pkg install python git nano -y
git clone https://github.com/mohamedelbakry/mobile-ai-agent.git
cd mobile-ai-agent
pip install -r requirements.txt
cp .env.example .env
nano .env
python -m app
```

`termux-wake-lock` عشان النظام ما يقتلوش، ووقّف تحسين البطارية لـ Termux. لو قفلت التطبيق بيتوقف.

### ب) على استضافة مجانية دائمة (Render)

Hugging Face Spaces بقت محتاجة خطة مدفوعة (PRO) عشان تشغل Docker، فـ Render أنسب حاجة مجانية بلا كارت:

1. حساب مجاني على <https://render.com>
2. **New → Web Service → Public Git repository** والصق `https://github.com/mohamedelbakry/mobile-ai-agent`
3. Instance type: **Free**، Language: **Docker**
4. **Environment** — الحاجات دي بالظبط:

   ```env
   MODEL_PROVIDER=groq
   MODEL_API_KEY=gsk_...
   TELEGRAM_BOT_TOKEN=...
   TELEGRAM_OWNER_ID=...
   ENABLE_SHELL=false
   ENABLE_BROWSER=false
   DATA_DIR=/data
   ```

5. Deploy، ولما يخلص افتح `https://<اسم-الخدمة>.onrender.com/` — لازم يرد `Agent is up`.

الخدمة المجانية بتتوقف بعد 15 دقيقة من غير طلبات داخلة، والبوت بيعمل طلبات خارجة بس. عشان كده المشروع بيبعت ping لنفسه كل 10 دقايق (`SELF_PING_URL`، أو `RENDER_EXTERNAL_URL` اللي Render بيحطها لوحده). من غير الـ ping البوت بيموت بعد ربع ساعة.

ولو `TELEGRAM_BOT_TOKEN` لسه مش متظبط، العملية بتفضل شغالة و`/` بيرد `waiting for Telegram credentials`: مش بتقع ومش بتعمل restart loop، والبوت مش بيشتغل لحد ما المالك يتظبط.

الملفات على Render مؤقتة — أي ملف الأجنت بيكتبه بيضيع مع كل restart.

### ج) Docker على أي سيرفر

```bash
docker compose up -d --build
docker compose logs -f
```

### د) من غير تيليجرام (ترمنال)

```bash
python -m app --cli
```

---

## 4. إزاي تتأكد إنه شغال

```bash
python -m app --check     # اختبار المفتاح والموديل
python -m app --tools     # الأدوات المفعّلة
python -m unittest discover -s tests -t .   # 54 اختبار، من غير إنترنت ولا مفاتيح
```

---

## 5. الأمان — اقرا ده

**مفيش sandbox هنا.** اللي موجود حاجتين، وكل واحدة ليها حدودها:

1. **أدوات الملفات محصورة في مجلد واحد.** أي مسار بره مجلد الشغل بيترفض (`../` أو `/etc/passwd`). ده بيمنع الأداة إنها تتوه في الجهاز، بس ده مش عزل: العملية نفسها شايفة الملفات اللي المستخدم شايفها.
2. **الشل مقفول افتراضياً.** لما تفتحه (`ENABLE_SHELL=true`)، الأمر بيشتغل **بصلاحيات نفس العملية اللي شغّالة** — يعني بيقدر يقرأ أي ملف العملية تقدر تقراه، ويوصل للنت. البيئة بتنضف (المفتاح والتوكن مش ظاهرين فيه)، بس ده مش حماية.

**العزل الحقيقي هو الحاوية أو السيرفر.** لو عايز تشغّل الشل، شغّل المشروع كله في Docker أو VM مخصص ومفيهوش حاجة مهمة. ما تشغلوش على جهازك الأساسي بشل مفتوح.

كمان:

- **البوت بيقفل على `TELEGRAM_OWNER_ID`.** من غيره مش بيشتغل خالص. الغريب بياخد رقمه وخلاص.
- `MAX_STEPS` بيمنع أي حلقة مفتوحة، و`SHELL_TIMEOUT` بيقتل الأوامر اللي بتعلّق.
- مفيش أي وصول لبنك أو كروت أو حسابات محتاجة تسجيل دخول.

---

## 6. الحدود بصراحة

- **الرفض بييجي من الموديل، مش من الكود.** الموديلات المفتوحة بترفض أقل، لكن مفيش حاجة بتضمن صفر رفض.
- **ما عندوش وصول لفلوسك.** لا بنك ولا كروت.
- **الطبقة المجانية ليها حدود** (`429`، بطء)، وأسماء الموديلات بتتغير — لو جالك `model not found` حدّث `MODEL_NAME`.
- **الذاكرة بسيطة**: آخر 40 رسالة لكل شات.
- **الـ Dockerfile متجربش**، والبوت متختبرش على توكن حقيقي (شوف قسم الحالة).

---

## 7. إزاي تضيف أداة

في `app/tools.py`، جوه `build_tools`:

```python
tools.add(
    Tool(
        "get_weather",
        "Return the current weather for a city.",
        _obj({"city": {"type": "string"}}, ["city"]),
        lambda city: requests.get(f"https://wttr.in/{city}?format=3", timeout=20).text,
    )
)
```

---

## 8. شكل المشروع

```
app/
  config.py        الإعدادات ومزودين الموديل
  llm.py           عميل OpenAI-compatible مع إعادة المحاولة
  workspace.py     مجلد الشغل: مسارات محصورة + تنفيذ أوامر ببيئة منظفة
  tools.py         الأدوات + تعريفها للموديل
  agent.py         الحلقة: موديل ← أدوات ← موديل ← رد
  sessions.py      ذاكرة كل شات
  telegram_bot.py  بوت تيليجرام (long polling، ملكية مقفولة على المالك)
  health.py        سيرفر صحة + ping للنفس (للاستضافة المجانية)
  cli.py           واجهة الترمنال
  __main__.py      نقطة التشغيل
tests/             54 اختبار (موديل وتيليجرام وموقع وهميين)
scripts/smoke_test.py
Dockerfile, docker-compose.yml, .github/workflows/tests.yml
```

---

## 9. مشاكل شائعة

| المشكلة | الحل |
| --- | --- |
| `TELEGRAM_OWNER_ID is empty` | حط رقمك في `.env` (البوت بيرجّعه لك لما تكلمه) |
| البوت بيرد "This bot is private" | الرقم اللي بتكلمه بيه مش هو المالك |
| `401` / `invalid api key` | المفتاح غلط أو فيه مسافة زيادة |
| `model not found` | الاسم اتغير — حدّث `MODEL_NAME` |
| `429` | الطبقة المجانية وصلت حدها — استنى |
| البوت ساكت | التوكن غلط، أو نسخة تانية شغالة بنفس التوكن |
| المتصفح مش شغال | `pip install playwright && python -m playwright install --with-deps chromium` |
| الشل مش موجود في الأدوات | `ENABLE_SHELL=true` — واقرا قسم الأمان الأول |

---

## الترخيص

MIT

### The shell tool, and what it is not

`ENABLE_SHELL=true` gives the agent a real `/bin/sh` on the host. Three things
are true at once, and it is worth reading all of them:

* Commands run in the workspace directory with a whitelisted environment
  (`PATH`, `LANG`, `HOME`, ...), so `env` in a command shows no secrets.
* A guard refuses commands that reach for the process environment - `/proc`,
  `printenv`, `environ`, `ps eww` - or that name one of the agent's secret
  variables. This raises the bar against a command written from an injected
  instruction. **It is not a sandbox.** A determined command can still read the
  host's environment, because the shell runs as the same user as the agent.
* The only real boundary is the container and the fact that only the owner can
  talk to the bot. Treat every key on the host as reachable by the agent, and
  rotate them if you ever suspect one leaked.
