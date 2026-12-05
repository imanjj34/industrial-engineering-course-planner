# انتخاب واحد

## راه‌اندازی پنل مدیریت

پیش از اجرای برنامه، متغیرهای محیطی مدیر و کلید نشست را تنظیم کنید:

```powershell
$env:SECRET_KEY = "a-long-random-secret"
$env:ADMIN_USERNAME = "admin"
$env:ADMIN_PASSWORD = "change-this-password"
flask --app app run
```

رمز اولیه هنگام ساخت برنامه با Werkzeug هش می‌شود و مقدار متنی آن نگه‌داری نمی‌شود. به‌جای `ADMIN_PASSWORD` می‌توان هش Werkzeug را در `ADMIN_PASSWORD_HASH` قرار داد. بارگذاری فایل‌های `.xlsx` به‌طور پیش‌فرض به ۵ مگابایت محدود است؛ برای تغییر آن مقدار `MAX_UPLOAD_SIZE` را بر حسب بایت تنظیم کنید. در محیط عملیاتی HTTPS، `SESSION_COOKIE_SECURE=true` را نیز فعال کنید.

صفحات ورود، بارگذاری و آمار زیر مسیر `/admin` در دسترس‌اند. محافظت CSRF فعال است و تلاش‌های ورود به پنج درخواست در دقیقه محدود شده‌اند. فایل Excel نمونه در صفحه بارگذاری قابل دریافت است. Bootstrap RTL (`app/static/vendor`) و فونت وزیرمتن (`app/static/fonts`) به‌صورت محلی ارائه می‌شوند و هیچ منبع خارجی (CDN) استفاده نمی‌شود.

برای rate limit مشترک در چند پردازه یا نمونه، `RATELIMIT_STORAGE_URI` را به یک ذخیره‌ساز مشترک مانند Redis تنظیم کنید.

## ورود دانشجو

ورود دانشجو از صفحهٔ اصلی با کد ۸ تا ۱۲ رقمی (لاتین یا فارسی) انجام می‌شود و تلاش‌های ورود به پنج درخواست در دقیقه محدود است. نشست از کوکی امضاشدهٔ Flask با تنظیمات HttpOnly و SameSite استفاده می‌کند؛ برای محیط عملیاتی HTTPS، `SESSION_COOKIE_SECURE=true` را فعال کنید.

پس از ورود، دانشجو مشخص می‌کند ترمی را گذرانده یا نه. در صورت گذراندن ترم، معدل ترم قبل (۰ تا ۲۰) و درس‌های گذرانده را ثبت می‌کند. فقط کد دانشجویی، معدل و کد درس‌های گذرانده ذخیره می‌شوند. درس‌ها با ستون اختیاری «ترم» در شیت «دروس» گروه‌بندی می‌شوند؛ مقدار آن باید عدد صحیح مثبت باشد. فایل‌های قبلی بدون این ستون همچنان قابل ورودند و درس‌های فاقد ترم با عنوان «ترم نامشخص» نمایش داده می‌شوند.

در صفحهٔ اطلاعات تحصیلی، فایل PDF «کارنامه دانشجو» یا «نتیجه ثبت‌نام مقدماتی» را می‌توان برای پیش‌نمایش قابل‌ویرایش بارگذاری کرد. PDF فقط در حافظه پردازش می‌شود؛ پس از تأیید، برای کارنامه فقط معدل و کد درس‌های گذرانده و برای پیش‌ثبت‌نام فقط کد درس‌ها ذخیره می‌شود. نام، نمره‌های درس‌به‌درس، کد ملی و محتوای فایل ذخیره نمی‌شوند. فایل «کارنامه کلی» پذیرفته نیست. ثبت دستی اطلاعات همچنان در دسترس است.

هنگام اجرای برنامه روی پایگاه‌دادهٔ مرحلهٔ ۲، اگر جدول `courses` وجود داشته باشد ستون اختیاری `term_number` به‌صورت افزایشی اضافه می‌شود و داده‌های فعلی حفظ می‌شوند.

## دروس قابل اخذ

پس از ورود، صفحهٔ «دروس قابل اخذ» فهرست درس‌ها را بر اساس پیش‌نیازهای گذرانده‌شده نشان می‌دهد، درس‌های پیش‌ثبت‌نام‌شده را در ابتدای فهرست مشخص می‌کند و علت غیرقابل‌اخذ بودن سایر درس‌ها را می‌آورد. سقف واحد با معدل قبلی تعیین می‌شود: کمتر از ۱۲، ۱۴ واحد؛ از ۱۲ تا کمتر از ۱۷، ۲۰ واحد؛ و از ۱۷ به بالا، ۲۴ واحد. معدل نامشخص سقف ۲۰ واحد دارد. انتخاب‌ها با بررسی زنجیرهٔ هم‌نیازها نهایی می‌شوند و عبور از سقف واحد هشدار داده می‌شود.

آزمون‌ها:

```powershell
python -m pytest -q
```

## برنامه‌ریز انتخاب واحد

صفحهٔ `/planner` برای درس‌های قابل اخذ، انتخاب گروه و استاد ترجیحی هر درس را فراهم می‌کند. پیش‌نویس برنامه برای دانشجو ذخیره می‌شود؛ تداخل ساعت کلاس‌ها و امتحان‌ها فقط هشدار است و انتخاب را مسدود نمی‌کند. جدول هفتگی شنبه تا پنجشنبه و صفحهٔ چاپ راست‌چین با فونت فارسی در دسترس است؛ از دکمهٔ «چاپ یا ذخیرهٔ PDF» برای چاپ یا ذخیرهٔ برنامه به‌صورت PDF استفاده کنید.

## راه‌اندازی محلی

Python 3.10 یا جدیدتر نصب کنید، محیط مجازی بسازید و وابستگی‌ها را نصب کنید:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:SECRET_KEY = python -c "import secrets; print(secrets.token_hex(32))"
$env:ADMIN_USERNAME = "admin"
$env:ADMIN_PASSWORD = "یک-رمز-قوی-و-منحصربه‌فرد"
python -m scripts.init_database
python -m flask --app app run
```

در Linux یا macOS، فعال‌سازی محیط مجازی با `source .venv/bin/activate` انجام می‌شود. در صورت نیاز می‌توانید از `.env.example` به‌عنوان فهرست متغیرها استفاده کنید؛ Flask این فایل نمونه را خودکار بارگذاری نمی‌کند. فایل `.env` را در Git ثبت نکنید. اسکریپت `scripts.init_database` جدول‌های پایگاه‌داده را بدون حذف داده‌های موجود می‌سازد. برنامهٔ محلی روی `http://127.0.0.1:5000` در دسترس است.

## استقرار روی VPS اوبونتو

فایل‌های این مرحله فرض می‌کنند برنامه در `/opt/selection-app` و دامنه در `example.com` قرار دارد. پیش از اجرا، دامنه را به IP سرور وصل کنید و در فایل‌های نمونه مسیرها و نام دامنه را در صورت تغییر یکسان‌سازی کنید.

### نصب برنامه و تنظیم پایگاه‌داده

روی Ubuntu 22.04 یا جدیدتر بسته‌های سیستم را نصب کنید؛ SQLite CLI برای اسکریپت بکاپ لازم است:

```bash
sudo apt update
sudo apt install -y python3-venv python3-pip nginx sqlite3 certbot python3-certbot-nginx
sudo useradd --system --no-create-home --shell /usr/sbin/nologin selection-app
sudo install -d -o root -g root -m 0755 /opt/selection-app
```

کد پروژه را در `/opt/selection-app` قرار دهید. سپس از همان پوشه:

```bash
sudo python3 -m venv /opt/selection-app/.venv
sudo /opt/selection-app/.venv/bin/pip install -r /opt/selection-app/requirements.txt
sudo install -d -o root -g root -m 0700 /etc/selection-app
sudo install -m 0600 .env.example /etc/selection-app/selection-app.env
sudoedit /etc/selection-app/selection-app.env
```

در فایل محیطی، `SECRET_KEY` و رمز مدیر را با مقادیر تصادفی و قوی عوض کنید؛ برای ساخت کلید می‌توانید `python3 -c 'import secrets; print(secrets.token_hex(32))'` را اجرا کنید. `DATABASE_URL` را روی مسیر مطلق سرور تنظیم کنید:

```dotenv
DATABASE_URL=sqlite:////var/lib/selection-app/app.db
SESSION_COOKIE_SECURE=true
```

دایرکتوری داده و بکاپ را بسازید و مالکیت آن‌ها را تنظیم کنید. سپس اسکیمای اولیه را با همان مسیر پایگاه‌دادهٔ سرویس بسازید:

```bash
sudo install -d -o selection-app -g www-data -m 0750 /var/lib/selection-app
sudo install -d -o selection-app -g www-data -m 0700 /var/backups/selection-app
sudo -u selection-app env DATABASE_URL=sqlite:////var/lib/selection-app/app.db \
  /opt/selection-app/.venv/bin/python -m scripts.init_database
```

مالکیت کد و فایل‌های پیکربندی را به root بدهید تا پردازهٔ برنامه فقط آن‌ها را بخواند:

```bash
sudo chown -R root:root /opt/selection-app
sudo chmod 0600 /etc/selection-app/selection-app.env
```

### راه‌اندازی Gunicorn و Nginx

واحدهای systemd را نصب و سرویس را فعال کنید:

```bash
sudo install -m 0644 deploy/systemd/selection-app.service /etc/systemd/system/
sudo install -m 0644 deploy/systemd/selection-app-backup.service /etc/systemd/system/
sudo install -m 0644 deploy/systemd/selection-app-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now selection-app.service
```

کانفیگ Nginx را نصب کنید، `server_name` را با دامنهٔ واقعی جایگزین کنید، سپس آن را فعال کنید:

```bash
sudo install -m 0644 deploy/nginx/selection-app.conf /etc/nginx/sites-available/selection-app
sudoedit /etc/nginx/sites-available/selection-app
sudo ln -s /etc/nginx/sites-available/selection-app /etc/nginx/sites-enabled/selection-app
sudo nginx -t
sudo systemctl reload nginx
```

Nginx سقف درخواست را به ۵ مگابایت (همان مقدار `MAX_UPLOAD_SIZE` برنامه) محدود می‌کند. قالب لاگ سفارشی فقط فرادادهٔ درخواست را ثبت می‌کند و بدنهٔ درخواست را شامل نمی‌شود؛ `$request_body` را به قالب لاگ اضافه نکنید.

پس از اطمینان از اینکه DNS دامنه به VPS اشاره می‌کند و پورت‌های 80 و 443 باز هستند، گواهی HTTPS را بگیرید:

```bash
sudo certbot --nginx -d example.com
```

در صورت نمایش پرسش تغییر مسیر، انتقال HTTP به HTTPS را انتخاب کنید. Certbot تنظیم HTTPS را به Nginx اضافه می‌کند؛ `SESSION_COOKIE_SECURE=true` در فایل محیطی نیز کوکی نشست را فقط روی HTTPS ارسال می‌کند. وضعیت سرویس را با `sudo systemctl status selection-app` و گزارش آن را با `sudo journalctl -u selection-app` بررسی کنید.

### بکاپ روزانهٔ SQLite

`scripts/backup_sqlite.sh` از دستور SQLite online backup استفاده می‌کند تا نسخهٔ سازگار از پایگاه‌دادهٔ در حال اجرا بسازد، صحت آن را بررسی کند و فقط ۱۴ بکاپ روزانهٔ آخر را نگه دارد. مسیرهای پیش‌فرض اسکریپت با مسیرهای سرویس یکی هستند. زمان اجرای روزانه در `deploy/systemd/selection-app-backup.timer` ساعت ۰۲:۰۰ به وقت سرور است:

```bash
sudo systemctl enable --now selection-app-backup.timer
systemctl list-timers selection-app-backup.timer
```

برای اجرای آزمایشی بکاپ:

```bash
sudo systemctl start selection-app-backup.service
sudo systemctl status selection-app-backup.service
```

بکاپ‌ها روی همان VPS در `/var/backups/selection-app` ذخیره می‌شوند؛ برای بازیابی پس از خرابی سرور، نسخه‌ای از بکاپ‌ها را جداگانه و امن به مقصد دیگری منتقل کنید. اگر مسیر پایگاه‌داده یا بکاپ را تغییر دادید، آن را در فایل محیطی و واحد `selection-app-backup.service` نیز به‌روزرسانی کنید.

## قالب Excel ترم (نسخه فعلی)

شیت‌های الزامی: «دروس»، «وابستگی‌ها»، «ارائه‌ها». شیت‌های اختیاری: «امتحان‌ها»، «شرایط‌خاص»، «معادل‌ها».

- **ارائه‌ها:** هر گروه می‌تواند چند ردیف (چند جلسه) داشته باشد؛ ستون‌های اختیاری: هفته (زوج/فرد)، نوع جلسه، مکان، جنسیت.
- **امتحان‌ها:** تاریخ شمسی مثل `1405/10/24`؛ ردیف‌هایی که گروهشان در «ارائه‌ها» نیست نادیده گرفته و گزارش می‌شوند.
- **شرایط‌خاص:** `min_units` یا `min_term` با الزام «الزامی» (مانع اخذ) یا «ترجیحی» (فقط توصیه).
- **معادل‌ها:** کد قدیمی یا ترکیبی با `+` که گذراندنش یعنی درس فعلی گذرانده شده است. کدهای کارنامه که در فهرست ترم نیستند فقط از این راه شمرده می‌شوند.
- هر آپلود جدید، کل کاتالوگ ترم را جایگزین می‌کند (تراکنشی).

## ارتقای دیتابیس قدیمی

ستون‌های جدید خودکار اضافه می‌شوند و جدول‌های جدید با `db.create_all()` ساخته می‌شوند؛ نیازی به حذف دیتابیس نیست.

## تست با فایل‌های واقعی گلستان

فایل‌های واقعی شامل اطلاعات شخصی‌اند و commit نمی‌شوند. برای تست محلی:
`GOLESTAN_SAMPLE_DIR=/path/to/pdfs python -m pytest -q`
