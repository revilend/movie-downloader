# movie-downloader — Telegram video bot

Sahifadagi video havolasini yuborsangiz, bot videoni o'zi "tomosha qilib"
yuklab oladi va tayyor faylni shu chatga qaytaradi.

Muhim: yozib olish **serverda** ketadi, telefoningizda emas. Shuning uchun
qo'ng'iroq yoki xabar kelishi yozuvni to'xtatmaydi, telefoningizga hech
qanday bildirishnoma ham kelmaydi.

## Qanday ishlaydi (3 bosqich)

| # | Usul | Natija |
|---|------|--------|
| 1 | `yt-dlp` | Sayt qo'llab-quvvatlansa — eng tez, asl sifat |
| 2 | Oqim (`HLS`/`DASH`) | Brauzer oqimni ochadi, `ffmpeg` manfiest va bo'laklarni birlashtiradi — asl sifat, qayta kodlashsiz |
| 3 | Real vaqtda yozish | Video `blob:` (MSE) orqali o'ynatilsa — `video.captureStream()` + `MediaRecorder` bilan webm qilib yoziladi |

3-bosqich faqat DRM bilan **himoyalanmagan** videolarda ishlaydi va video
davomiyligi qadar vaqt oladi.

## O'rnatish

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install --with-deps chromium   # brauzer + tizim kutubxonalari
cp .env.example .env
# .env ichiga BOT_TOKEN ni yozing
```

`ffmpeg` alohida o'rnatilmaydi — `imageio-ffmpeg` o'zining statik nusxasini
olib keladi.

> Ubuntu/Debian serverda `--with-deps` uchun `root` huquqi kerak. Root bo'lmasa
> tizim kutubxonalarini (`libglib2.0-0`, `libnss3`, `libgbm1` va h.k.)
> administrator o'rnatishi shart, aks holda 2- va 3-bosqichlar ishlamaydi.

## Ishga tushirish

```bash
python run.py
```

Telegramda botga `/start` yuboring va havolani tashlang.

Buyruqlar:

- `/start` — qisqa yo'riqnoma
- `/help` — yordam
- `/cancel` — joriy vazifani bekor qilish
- `/dl <havola>` — guruhda ishlatish uchun

## Sozlamalar (`.env`)

| O'zgaruvchi | Ma'nosi |
|-------------|---------|
| `BOT_TOKEN` | @BotFather dan olingan token (majburiy) |
| `TELEGRAM_API_BASE` | Lokal Bot API server manzili (ixtiyoriy) |
| `WORK_DIR` | Vaqtinchalik fayllar papkasi |
| `MAX_CONCURRENT` | Bir vaqtda nechta vazifa |
| `MAX_VIDEO_SECONDS` | Video uzunligi chegarasi (standart `14400` = 4 soat) |
| `JOB_TIMEOUT_MINUTES` | Bitta vazifa uchun umumiy vaqt (standart `180` daqiqa) |
| `MAX_UPLOAD_MB` | Yuboriladigan fayl chegarasi |
| `SNIFF_SECONDS` | Sahifani kuzatish davomiyligi |
| `ALLOW_RECORD_FALLBACK` | Real vaqtda yozishni yoqish (1/0) |
| `ALLOWED_USERS` | Faqat shu Telegram ID lar (bo'sh = hamma) |
| `SPLIT_LARGE_FILES` | 50 MB dan katta faylni bo'laklab yuborish (1/0) |
| `PORT` | Health server porti (Render beradi; bo'sh = o'chirilgan) |

## Katta fayllar (50 MB dan katta)

Telegram Bot API bitta fayl uchun 50 MB gacha ruxsat beradi. Bot buni o'zi
hal qiladi: fayl limitdan katta bo'lsa, videoni **qayta kodlamasdan**
keyframe'lar bo'ylab mustaqil `.mp4` bo'laklarga bo'lib (har biri ~47 MB),
har birini alohida video qilib yuboradi — sarlavhasida `1/3`, `2/3` va h.k.
Bo'laklarni ketma-ket qo'ysangiz, film to'liq chiqadi.

Bo'lish `ffmpeg -f segment -c copy` bilan bajariladi: sifat yo'qolmaydi va
vaqt deyarli ketmaydi. Bo'lak limitdan katta chiqsa, bot bo'lak vaqtini
o'zi kichraytirib qayta urinadi. Juda kam keyframe'li fayllarda bo'lishning
iloji yo'q — bot buni aniq xabar qiladi (u qayta kodlamaydi).

`SPLIT_LARGE_FILES=0` qilsangiz, eski xatti-harakat qaytadi (faqat
ogohlantirish ko'rsatiladi).

### Muqobil: lokal Bot API server (bitta fayl 2 GB gacha)

Bo'laklab yuborishni xohlamasangiz, **lokal Bot API server** ishlatib,
limitni 2 GB gacha oshirish mumkin:

```bash
git clone https://github.com/tdlib/telegram-bot-api
cd telegram-bot-api && mkdir build && cd build
cmake -DCMAKE_BUILD_TYPE=Release .. && cmake --build . -- -j4

./telegram-bot-api --api-id=<api_id> --api-hash=<api_hash> \
  --local --http-port=8081 --dir=/var/lib/tba
```

Keyin `.env` ga yozing:

```
TELEGRAM_API_BASE=http://127.0.0.1:8081
MAX_UPLOAD_MB=2000
```

`api_id`/`api_hash` ni <https://my.telegram.org> dan olasiz.

## Render'ga joylash

Repo ichida tayyor fayllar bor: `Dockerfile` (Python + ffmpeg + Playwright
chromium va tizim kutubxonalari) va `render.yaml` (Blueprint).

1. Render → **New → Blueprint**, GitHub reponi (`revilend/movie-downloader`)
   ulang.
2. Render `render.yaml` ni o'qiydi va `movie-downloader-bot` nomli
   **Background Worker** yaratadi (Docker, `starter` plan, frankfurt).
3. Environment bo'limida `BOT_TOKEN` ni qo'lda kiriting (blueprint da
   `sync: false`).
4. **Deploy** → loglarda `Bot ishga tushdi: @...` ko'rinsa, tayyor.

Muhim: bot doimiy ishlaydigan polling jarayoni, shuning uchun Render'da
**Background Worker** kerak — u `starter` (pullik) planda mavjud. Bepul
`web service` 15 daqiqa harakatsizlikdan keyin uxlab qoladi va bot javob
bermaydi.

Bepul web service'da sinab ko'rish uchun: servis turini `web` qiling —
Render `PORT` ni beradi, bot esa `https://<servis>/health` manzilida
`{"ok": true}` qaytaradi (`bot/health.py`). Uxlash muammosi baribir qoladi.

Render'da `MAX_UPLOAD_MB=50` qoldiring — katta filmni bot o'zi bo'laklaydi.

## Serverda doimiy ishlatish (systemd)

```ini
# /etc/systemd/system/movie-bot.service
[Unit]
Description=Movie Telegram bot
After=network-online.target
Wants=network-online.target

[Service]
User=botuser
WorkingDirectory=/opt/movie-downloader
EnvironmentFile=/opt/movie-downloader/.env
ExecStart=/opt/movie-downloader/.venv/bin/python run.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now movie-bot
journalctl -u movie-bot -f
```

## Tekshiruvlar

```bash
python -m unittest discover -s tests -t .
```

Testlar tarmoqsiz: URL tekshiruvi, fayl nomi va `ffmpeg` bilan HLS oqimini
yuklash (test videoni o'zi yaratadi).

## Cheklovlar

- DRM (Widevine / PlayReady / FairPlay) bilan shifrlangan video **olinmaydi** —
  bunday holatda bot buni aniq xabar qiladi.
- Faqat obuna bilan ochiladigan yopiq sahifalar o'tmaydi.
- `MAX_VIDEO_SECONDS` (standart 4 soat) dan uzun video shu joyda kesiladi —
  yt-dlp bosqichida esa rad etiladi. To'liq 3 soatlik film uchun bu yetarli.
- Disk: video avval butun holda yuklanadi, keyin bo'laklanadi, ya'ni fayl
  hajmi ~2 barobar joy egallaydi. Render'ning vaqtinchalik diski kichik,
  shuning uchun juda katta (masalan 2 soatlik 4K) filmlar sig'masligi mumkin —
  bunday holatda kattaroq plan yoki kamroq sifat kerak.
- Faqat o'zingizga tegishli yoki sayt ruxsat bergan kontentni yuklang;
  mualliflik huquqi va sayt qoidalariga rioya qilish — foydalanuvchi
  zimmasida.
