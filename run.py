import os
from yahalagao.server import create_app

if __name__ == "__main__":
    app = create_app()
    port = int(os.environ.get("PORT", 8000))
    print(f"\n  Yahalagao demo running at http://127.0.0.1:{port}  (local only)\n")
    app.run(host="127.0.0.1", port=port, threaded=True)
