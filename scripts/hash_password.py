"""Make a password hash for ADMIN_PASSWORD_HASH.

Keeping only the hash in the environment means the real admin password is
never stored in a config file or an environment variable on the server.

    python scripts/hash_password.py
"""

import getpass
import sys

from werkzeug.security import generate_password_hash


def main():
    password = getpass.getpass("رمز جدید ادمین (نمایش داده نمی‌شود): ")
    if len(password) < 4:
        sys.exit("رمز باید حداقل ۱۰ نویسه باشد.")
    if password != getpass.getpass("تکرار رمز: "):
        sys.exit("دو رمز یکسان نیستند.")
    value = generate_password_hash(password)
    print("\nاین مقدار را به‌جای ADMIN_PASSWORD تنظیم کنید (داخل تک‌کوتیشن، چون علامت $ دارد):\n")
    print(f"  Linux/macOS : export ADMIN_PASSWORD_HASH='{value}'")
    print(f"  PowerShell  : $env:ADMIN_PASSWORD_HASH = '{value}'")


if __name__ == "__main__":
    main()
