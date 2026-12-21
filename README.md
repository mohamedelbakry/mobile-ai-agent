# أجنتك الخاص — Mobile AI Agent

[![tests](https://github.com/mohamedelbakry/mobile-ai-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/mohamedelbakry/mobile-ai-agent/actions/workflows/tests.yml)

أجنت ببيئة وأدوات حقيقية، مش بوت شات. بيشتغل على سيرفر أو على موبايلك، وبتكلمه من تيليجرام.
الموديل بيشتغل في حلقة: يطلب أداة، يشوف النتيجة، يقرر الخطوة اللي بعدها، لحد ما يخلص الطلب.

- بيئة لينكس فيها شل وملفات — الأجنت بينفذ أوامر ويكتب ملفات جوه مجلد شغل لوحده
- ويب — بيجيب صفحات ويبحث، وفيه متصفح حقيقي اختياري (Playwright)
- واجهة تيليجرام — من الموبايل، بدون ما تفتح لابتوب
- مجاني — موديل بطبقة مجانية (Groq أو Gemini) واستضافة مجانية
- ملكك — الكود كله هنا، تعدل فيه زي ما تحب

---

## 1. إيه اللي بيقدر يعمل

| الأداة | بتعمل إيه |
| --- | --- |
| `shell` | تنفيذ أي أمر لينكس جوه مجلد الشغل (python, git, curl, أي حاجة) |
| `write_file` | إنشاء أو تعديل ملف نصي |
| `read_file` | قراءة ملف |
| `list_files` | عرض محتويات مجلد |
| `http_fetch` | جلب صفحة أو API وتحويل الـ HTML لنص |
| `web_search` | بحث ويب (DuckDuckGo) وترجيع لينكات وملخصات |
| `browser` | فتح صفحة في Chromium حقيقي (اختياري، بيحتاج تثبيت زيادة) |

مثال من الشات:

> **أنت:** اعمل ملف اسمه todo.md فيه 3 حاجات مطلوبة مني النهاردة
> **الأجنت:** ⚙ write_file(todo.md) → كتبت الملف، فيه 3 عناصر.

---

## 2. التشغيل في 10 دقايق

محتاج حاجتين بس: **مفتاح موديل مجاني** و**توكن بوت تيليجرام**. الاتنين بيتعملوا من الموبايل.

### الخطوة 1: مفتاح الموديل (مجاني)

**Groq** (الأسرع، وده الافتراضي):

1. افتح <https://console.groq.com> من المتصفح
2. سجّل دخول بـ Google أو GitHub (مجاني)
3. من القائمة: **API Keys** → **Create API Key** → سميه أي اسم → **Copy**
4. المفتاح بيبدأ بـ `gsk_` — احفظه في مكان آمن، مش بيظهر تاني

**أو Gemini** (بديل مجاني):

1. افتح <https://aistudio.google.com/apikey>
2. **Create API key** → انسخه
3. في الإعدادات: `MODEL_PROVIDER=gemini`

### الخطوة 2: بوت تيليجرام

1. افتح تيليجرام وابحث عن **@BotFather**
2. ابعتله `/newbot`
3. يديك اسم (أي اسم) ثم يوزرنيم لازم ينتهي بـ `bot`، مثال: `mohamed_agent_bot`
4. بيرد عليك بتوكن شكله: `7123456789:AAH...` — انسخه

### الخطوة 3: شغّله

في ملف `.env` (انسخه من `.env.example`) حط الاتنين:

```bash
cp .env.example .env
```

```env
MODEL_PROVIDER=groq
MODEL_API_KEY=gsk_xxxxxxxxxxxxxxxx
TELEGRAM_BOT_TOKEN=7123456789:AAHxxxxxxxxxxxxxxxx
```

وبعدها:

```bash
pip install -r requirements.txt
python -m app
```

أول ما تبعتله رسالة، البوت بيقفل على حسابك انت لوحده. أي حد تاني بيترفض.

---

## 3. يشغل فين؟

### أ) على الموبايل نفسه (Termux) — أسرع طريقة، من غير أي حساب زيادة

على أندرويد: نزّل **Termux** من F-Droid (مش من Play Store، النسخة دي أقدم)، وبعدين:

```bash
pkg update && pkg install python git nano -y
git clone https://github.com/mohamedelbakry/mobile-ai-agent.git
cd mobile-ai-agent
pip install -r requirements.txt
cp .env.example .env
nano .env          # حط المفتاح والتوكن، احفظ بـ Ctrl+O ثم Enter ثم Ctrl+X
python -m app
```

نصايح عشان يفضل شغال:

- `termux-wake-lock` عشان النظام ما يقتلوش
- من إعدادات الأندرويد: وقّف تحسين البطارية لتطبيق Termux
- لو قفلت Termux بيتوقف — سيب الشاشة على الشات أو استخدم سيرفر للدوام

### ب) على سيرفر مجاني دائم (Hugging Face Spaces)

1. اعمل حساب على <https://huggingface.co> (مجاني)
2. **New Space** → اختار **Docker** → **Blank**
3. ارفع ملفات المشروع (أو اربط الريبو)
4. في **Settings → Variables and secrets** ضيف سرّين: `MODEL_API_KEY` و `TELEGRAM_BOT_TOKEN`
5. الـ Space هيعمل build لوحده، والبوت يشتغل

المشروع فيه سيرفر صحة صغير بيشتغل لما `PORT` موجود، عشان المنصات دي ما تقفلوش.
ملاحظة: الـ Spaces المجانية بتنام بعد فترة خمول — ترجّعها من تطبيق Hugging Face.

في حالة الـ Space، ضيف في أول `README.md`:

```yaml
---
title: Mobile AI Agent
sdk: docker
app_port: 7860
---
```

### ج) على أي سيرفر أو جهاز بـ Docker

```bash
docker compose up -d --build
docker compose logs -f
```

أو:

```bash
docker build -t mobile-ai-agent .
docker run -d --env-file .env -v "$PWD/data:/data" --name agent mobile-ai-agent
```

### د) على جهازك من غير تيليجرام (للتجربة)

```bash
python -m app --cli
```

---

## 4. إزاي تتأكد إنه شغال

```bash
python -m app --check      # بيختبر المفتاح والموديل ويرجع رد
python -m app --tools      # بيعرض الأدوات المتاحة
python scripts/smoke_test.py   # تجربة كاملة: الموديل يكتب ملف ويقراه
python -m unittest discover -s tests -t .   # 44 اختبار للمشروع كله
```

الاختبارات ما بتحتاجش إنترنت ولا مفتاح: فيها موديل وهمي وتيليجرام وهمي.

---

## 5. الأمان

- **المفاتيح في `.env` بس.** `.env` متسجل في `.gitignore` وعمره ما يترفع على جيت هاب.
- **الشل ما بيشوفش الأسرار.** كل أمر بيتنفذ ببيئة منظفة: `MODEL_API_KEY` و`TELEGRAM_BOT_TOKEN` مش موجودين فيه، فالموديل ما يقدرش يقرأهم ولا يبعتهم.
- **المسارات محصورة.** أي مسار بره مجلد الشغل بيترفض (`../` أو `/etc/passwd`).
- **البوت مقفول على حسابك.** أول واحد يكلمه بيتقفل عليه. لو عايز تحدد انت مين: `TELEGRAM_ALLOWED_USER_IDS=123456789` (تجيب الـ id بـ `/whoami`). لو غيّرت رأيك: امسح `data/owner.json`.
- **الجلسة محدودة.** `MAX_STEPS` بيمنع أي حلقة مفتوحة، و`SHELL_TIMEOUT` بيقتل الأوامر اللي بتعلّق.

اللي لازم تعرفه: الحاوية والأجنت بيشتغلوا بنفس صلاحيات المستخدم اللي شغّلهم، والشل عنده إنترنت.
ده **حاجز** مش **سجن**: شغّله في Docker أو سيرفر مخصص، مش على جهاز فيه ملفاتك المهمة.

---

## 6. الحدود بصراحة

- **الرفض بييجي من الموديل، مش من الكود.** لو الموديل رفض حاجة، ده قراره هو. الموديلات المفتوحة (Llama, Qwen, GPT-OSS) بترفض أقل من الموديلات المقفولة، لكن **مفيش حاجة بتضمن صفر رفض** — لا أنا ولا غيري.
- **ما عندوش وصول لفلوسك.** لا بنك، لا كروت، لا محافظ. هو شل وملفات وويب في الحاوية بتاعته، وخلاص.
- **الطبقة المجانية ليها حدود.** ممكن تلاقي `429` أو بطء. لو ده حصل، استنى أو غيّر الموديل.
- **أسماء الموديلات بتتغير.** لو جالك `model not found`، خد الاسم الحالي من صفحة المزود وحطه في `MODEL_NAME`.
- **الذاكرة بسيطة.** آخر 40 رسالة لكل شات. مفيش ذاكرة طويلة المدى.

---

## 7. إزاي تضيف أداة

في `app/tools.py`، جوه `build_tools`:

```python
tools.add(
    Tool(
        "get_weather",
        "Return the current weather for a city.",
        _obj({"city": {"type": "string"}}, ["city"]),
        lambda city: requests.get(
            f"https://wttr.in/{city}?format=3", timeout=20
        ).text,
    )
)
```

خلاص. الموديل هيشوفها من غير أي تعديل تاني.

---

## 8. شكل المشروع

```
app/
  config.py        الإعدادات ومزودين الموديل
  llm.py           عميل OpenAI-compatible مع إعادة المحاولة
  sandbox.py       مجلد الشغل: مسارات آمنة + تنفيذ أوامر ببيئة منظفة
  tools.py         الأدوات + تعريفها للموديل
  agent.py         الحلقة: موديل ← أدوات ← موديل ← رد
  sessions.py      ذاكرة كل شات
  telegram_bot.py  بوت تيليجرام (long polling، من غير webhook)
  health.py        سيرفر صحة للمنصات اللي بتطلب بورت
  cli.py           واجهة الترمنال
  __main__.py      نقطة التشغيل
tests/             44 اختبار (موديل وتيليجرام وهميين)
scripts/smoke_test.py
Dockerfile, docker-compose.yml
```

---

## 9. مشاكل شائعة

| المشكلة | السبب والحل |
| --- | --- |
| `401` أو `invalid api key` | المفتاح غلط أو فيه مسافة زيادة في `.env` |
| `model not found` أو `404` | اسم الموديل اتغير — حدّث `MODEL_NAME` من صفحة المزود |
| `429` | طبقة مجانية وصلت حدها — استنى شوية |
| البوت ساكت | التوكن غلط، أو نسخة تانية شغالة بنفس التوكن (تيليجرام بيسمح بواحد بس يقرأ) |
| `belongs to someone else` | البوت متقفل على id تاني — امسح `data/owner.json` وابدأ من جديد |
| الردود بتتقطع | `MAX_STEPS` صغير — كبّره لو المهمة طويلة |
| المتصفح مش شغال | `pip install playwright && python -m playwright install --with-deps chromium` |

---

## الترخيص

MIT — استخدمه وعدّل فيه براحتك.
