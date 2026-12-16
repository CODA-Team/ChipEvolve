"""Offline SDK smoke test using synthetic metrics. No credentials or service."""

import hashlib
import json
from pathlib import Path

from eda_ai_client import EdaAiClient, FactSession

HERE = Path(__file__).resolve().parent
RECEIPT = "2e517f4947070fdddebed1e2c181c22842bea64585d8763a309f3bbfbc50a87f"


def main():
    session = FactSession(EdaAiClient(), {"chip": "tutorial-finish"})
    packet = json.loads((HERE / "example-proof.json").read_text())
    result = session.replay(packet, receipt=RECEIPT)
    source = (HERE / "example-metrics.json").read_bytes()
    digest = hashlib.sha256(source).hexdigest()
    raw = json.loads(source)["metrics"]
    for name, proof in session.proof(RECEIPT)["data"]["proof"].items():
        if proof["sources"][0]["sha256"] != digest:
            raise ValueError("original file changed")
        value = raw[proof["raw_key"]]
        expected = min(value, 0) if name == "WNS" else value
        if result["answer"][name]["value"] != expected:
            raise ValueError("unsupported metric " + name)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
