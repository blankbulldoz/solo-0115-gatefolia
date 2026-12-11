import argparse
import logging
from pathlib import Path

from .server import Desk
from .vault import Vault


def main():
    parser = argparse.ArgumentParser(description="启动光闸谱交接工位")
    parser.add_argument("--port", type=int, default=18515)
    parser.add_argument("--database", type=Path, default=Path("var/gatefolia.sqlite3"))
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING)
    args.database.parent.mkdir(parents=True, exist_ok=True)
    with Desk(("127.0.0.1", args.port), Vault(args.database)) as server:
        print(f"光闸谱工作台  http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
