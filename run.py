import os

# Ensure the persistent volume directory exists before anything touches SQLite.
os.makedirs("/data", exist_ok=True)

from app import create_app

app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    app.run(host="0.0.0.0", port=port)
