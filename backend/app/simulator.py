"""Send live shop traffic: python -m app.simulator --fault payment"""

import argparse
import time
from datetime import UTC, datetime

import httpx

from app.demo import Shop
from app.seed import DEMO_KEY


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--key", default=DEMO_KEY)
    parser.add_argument("--fault", choices=["none", "payment", "redis"], default="payment")
    parser.add_argument("--fault-after", type=float, default=20, help="seconds until the fault starts")
    parser.add_argument("--fault-for", type=float, default=25, help="seconds the fault lasts")
    parser.add_argument("--seconds", type=float, default=0, help="stop after this long, 0 = never")
    args = parser.parse_args()
    client = httpx.Client(headers={"Authorization": f"Bearer {args.key}"}, timeout=15)
    began, seed = time.monotonic(), 0
    print("Sending events. Press Ctrl+C to stop.")
    try:
        while not args.seconds or time.monotonic() - began < args.seconds:
            elapsed, seed = time.monotonic() - began, seed + 1
            shop = Shop(datetime.now(UTC), seed)
            faulty = args.fault_after <= elapsed < args.fault_after + args.fault_for
            shop.order(
                0,
                redis_down=faulty and args.fault == "redis",
                provider_ms=1700 if faulty and args.fault == "payment" else None,
            )
            answer = client.post(f"{args.url}/api/v1/ingest/events", json={"events": shop.events})
            if answer.is_error:
                print(answer.status_code, answer.text[:200])
            time.sleep(1)
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    main()
