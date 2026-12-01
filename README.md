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

صفحات ورود، بارگذاری و آمار زیر مسیر `/admin` در دسترس‌اند. محافظت CSRF فعال است و تلاش‌های ورود به پنج درخواست در دقیقه محدود شده‌اند. فایل Excel نمونه در صفحه بارگذاری قابل دریافت است. Bootstrap RTL از CDN بارگذاری می‌شود و فونت وزیرمتن و مجوز آن به‌صورت محلی در `app/static/fonts` قرار دارند.

برای rate limit مشترک در چند پردازه یا نمونه، `RATELIMIT_STORAGE_URI` را به یک ذخیره‌ساز مشترک مانند Redis تنظیم کنید.

آزمون‌ها:

```powershell
python -m pytest -q
```
