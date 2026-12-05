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
| `MAX_VIDEO_SECONDS` | Video uzunligi chegarasi |
| `MAX_UPLOAD_MB` | Yuboriladigan fayl chegarasi |
| `SNIFF_SECONDS` | Sahifani kuzatish davomiyligi |
| `ALLOW_RECORD_FALLBACK` | Real vaqtda yozishni yoqish (1/0) |
| `ALLOWED_USERS` | Faqat shu Telegram ID lar (bo'sh = hamma) |

## Katta fayllar (50 MB dan katta)

Oddiy Telegram Bot API 50 MB gacha fayl yuboradi. Kattaroq fayl uchun
**lokal Bot API server** kerak (u 2 GB gacha qabul qiladi):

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
- `MAX_VIDEO_SECONDS` dan uzun videolar yuklanmaydi.
- Faqat o'zingizga tegishli yoki sayt ruxsat bergan kontentni yuklang;
  mualliflik huquqi va sayt qoidalariga rioya qilish — foydalanuvchi
  zimmasida.
