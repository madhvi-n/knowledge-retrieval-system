"""Ingestion worker. Reads the JobQueue from milestone 4; for now it only idles."""

import time


def main() -> None:
    print("worker started; no jobs defined yet", flush=True)
    while True:
        time.sleep(30)


if __name__ == "__main__":
    main()
