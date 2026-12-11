"""Live-proof driver for the ``!run`` direct tool invocation.

Drives the WS as the dock does with the pure-stdlib client: the ``!run`` line is
parsed CLIENT-side by the product parser and sent as a structured
``dev-tool-invoke``, while any other message routes to chat. Needs the live
daemon; validated offline against the stub first, so a driver bug burns no cycle."""

from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from plugin.net import trid3nt_client as tc  # noqa: E402
from trid3nt.credentials.auth_handshake import configured_access_token  # noqa: E402
from plugin.net.run_invocation import parse_run_invocation  # noqa: E402

URL = os.environ.get("TRID3NT_AGENT_URL", "ws://127.0.0.1:8765")


def _drain_until_turn_complete(client, deadline_s=180.0):
    events = []
    deadline = time.monotonic() + deadline_s
    while time.monotonic() < deadline:
        ev = client.next_event(timeout=1.0)
        if ev is None:
            continue
        events.append(ev)
        if ev.kind == "turn-complete":
            return events
    return events


def _summarize(label, events):
    print(f"\n===== {label} =====")
    for ev in events:
        if ev.kind == "tool-io":
            d = ev.data
            print(
                f"  [tool-io] tool={d.get('tool_name')} "
                f"args={str(d.get('raw_args'))[:160]} "
                f"resp={str(d.get('function_response'))[:200]} "
                f"is_error={d.get('is_error')}"
            )
        elif ev.kind == "pipeline":
            steps = ev.data.get("steps") or []
            for s in steps:
                print(f"  [pipeline] {s.tool_name} -> {s.state}")
        elif ev.kind == "session-state":
            layers = ev.data.get("layers") or []
            print(f"  [session-state] layers={[l.layer_id for l in layers]}")
        elif ev.kind == "error":
            print(
                f"  [error] code={ev.data.get('error_code')} "
                f"msg={str(ev.data.get('message'))[:200]}"
            )
        elif ev.kind == "chunk":
            if ev.data.get("delta"):
                print(f"  [chunk] {ev.data['delta'][:120]}")
        elif ev.kind == "turn-complete":
            print("  [turn-complete]")
    kinds = [e.kind for e in events]
    print(f"  kinds={kinds}")


def _run(client, line):
    inv = parse_run_invocation(line)
    if inv is None:
        # Not a !run -> chat path (routing immunity proof).
        print(f"\n(chat) {line!r} -> parse_run_invocation None -> send_chat")
        client.send_chat(line)
    elif inv.error is not None:
        print(f"\n(local error) {line!r}: {inv.error.splitlines()[0]}")
        return []
    elif inv.help:
        print(f"\n(help) {line!r} -> local usage, nothing sent")
        return []
    else:
        print(f"\n(!run) {line!r} -> dev-tool-invoke name={inv.name} args={inv.args}")
        client.send_dev_tool_invoke(inv.name, inv.args, raw_text=line)
    return _drain_until_turn_complete(client)


def main() -> int:
    client = tc.AgentClient(URL, token=configured_access_token())
    try:
        uid = client.connect()
        print(f"connected user={uid} url={URL}")
        case_id = client.create_case("!run live proof")
        print(f"case={case_id}")

        # Proof 1: a tool returning envelope content (geocode).
        _summarize(
            "PROOF 1  !run geocode_location(query=...)",
            _run(client, '!run geocode_location(query="Boulder, Colorado")'),
        )
        # Proof 2: a fetch that publishes + materializes a layer.
        _summarize(
            "PROOF 2  !run usgs.three_dep.one_3_arcsec(bbox=..., source=3dep)",
            _run(
                client,
                "!run usgs.three_dep.one_3_arcsec(bbox=[-105.30, 39.99, -105.20, 40.05], source=\"3dep\")",
            ),
        )
        # Proof 3: the typed unknown-tool error.
        _summarize(
            "PROOF 3  !run nonsense_tool()",
            _run(client, "!run nonsense_tool()"),
        )
        # Proof 4: a mid-sentence !run flows to the LLM chat path normally.
        _summarize(
            "PROOF 4  mid-sentence !run -> chat/LLM path",
            _run(client, "briefly, what does the !run prefix do here?"),
        )
        return 0
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
