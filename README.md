# Telegram bot va Redis rate limiting

PowerShell'da loyiha papkasidan ishga tushiring.

```powershell
docker compose up -d
Copy-Item .env.example .env
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

`.env` fayliga BotFather bergan `BOT_TOKEN` va administratorlarning vergul bilan ajratilgan Telegram ID raqamlarini `ADMIN_IDS` maydoniga yozing. Mavjud Redis xizmatidan foydalansangiz, Docker qadamini tashlab, `REDIS_URL` orqali ulaning. Docker konfiguratsiyasi Redis ma’lumotlarini AOF va doimiy disk hajmiga yozadi.

```powershell
.\.venv\Scripts\python.exe bot.py
```

## Buyruqlar va limitlar

| Buyruq yoki xabar | Limit |
| --- | --- |
| `/start` | 10 soniyada 2 ta |
| `/profile` | 10 soniyada 3 ta |
| `/search` | 60 soniyada 5 ta |
| `/order` | 60 soniyada 2 ta |
| Oddiy xabarlar | 10 soniyada 5 ta |
| `/help` va `/stats` | Har biri 10 soniyada 5 ta |

Har bir Telegram ID va buyruq uchun sirpanuvchi vaqt oynasi hisoblanadi. Rad etilgan so‘rov oynani uzaytirmaydi. Xabarda keyingi so‘rov qabul qilinishigacha qolgan vaqt butun soniyagacha yuqoriga yaxlitlab ko‘rsatiladi.

`/search lap` katalogdagi Laptop mahsulotini topadi. `/order Laptop` Redis’da namuna buyurtmasini saqlaydi.

`/stats` jami qabul qilingan, limitdan oshgan va blok sababli rad etilgan so‘rovlar sonini ko‘rsatadi. Oxirgi 100 so‘rovni `/stats 1` dan `/stats 10` gacha ko‘rish mumkin. Tarixda vaqt, amal va natija saqlanadi.

## Administrator

- `/setlimit 123456789 /search 8` shu foydalanuvchiga 60 soniyada 8 ta qidiruvga ruxsat beradi. Oddiy xabarlar uchun `message` yozing. `0` standart limitni tiklaydi.
- `/block 123456789` foydalanuvchini 5 daqiqaga bloklaydi.
- `/stats user 123456789 2` tanlangan foydalanuvchi tarixining ikkinchi sahifasini ko‘rsatadi.

## Tekshirish

Integratsiya testlari Telegram tokenisiz ishlaydi. Ular haqiqiy Redis’ga ulanadi hamda test uchun yaratilgan kalitlarni yakunda tozalaydi.

```powershell
$env:TEST_REDIS_URL = "redis://localhost:6379/0"
.\.venv\Scripts\python.exe -m unittest -v test_bot
```
