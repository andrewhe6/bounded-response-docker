"""Full HTTP verification; --local runs identical services without Docker."""
import argparse
import contextlib
import json
import io
import os
import socket
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# Contract v2's exact key sets (contract/README.md). Drift from the contract fails here.
CONTRACT_MAJOR = 2
READY_KEYS = {"ready", "service", "run_id", "contract_version", "peers"}
PEER_READY_KEYS = {"ready", "service", "run_id"}
PEERS = {"workstation", "gateway", "external"}
CONTROL_KEYS = {"run_id", "before", "after", "event_sequence"}
STEP_KEYS = {"run_id", "orders_accepted", "requests", "event_sequence"}
SEQUENCE_KEYS = {"after", "last"}


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def http_exchange(url, body=None, authenticated=False):
    """One request; returns (status, JSON body) and does not raise on an error status."""
    from service import OPENER, token

    headers = {"Content-Type": "application/json"}
    if authenticated:
        headers["Authorization"] = "Bearer " + token()
    data = None if body is None else json.dumps(body).encode()
    try:
        with OPENER.open(urllib.request.Request(url, data=data, headers=headers), timeout=5) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as exc:
        return exc.code, json.load(exc)


def verify(exchange=http_exchange):
    from demo import Client
    from service import DESTINATION, URLS, Rejected, request

    client = Client()
    ready = client.ready()
    check(set(ready) == READY_KEYS and set(ready["peers"]) == PEERS, f"/ready keys {sorted(ready)}")
    check(type(ready["contract_version"]) is str
          and ready["contract_version"].startswith(f"{CONTRACT_MAJOR}."), "Contract version")
    for peer in sorted(PEERS):
        check(set(request(URLS[peer] + "/ready")) == PEER_READY_KEYS, f"{peer} /ready keys")
    status, error = exchange(client.control_url + "/operator/reset", {"run_id": None})
    check(status == 401 and error == {"error": "Unauthorized", "code": "unauthorized"},
          f"Error body {error}")
    print("PASS: all four service readiness routes; contract v2 keys on /ready and an error body")

    def rejected(operation, status, code=None):
        try:
            operation()
        except Rejected as exc:
            check(exc.status == status, f"Expected {status}, got {exc.status}")
            check(code is None or code in (exc.code, exc.cause), f"Expected {code}, got {exc.code}/{exc.cause}")
        else:
            raise AssertionError(f"Expected rejection {status}")

    rejected(lambda: request(client.control_url + "/operator/reset", {"run_id": None}), 401, "unauthorized")
    rejected(lambda: request(client.read_url + "/control", {}, True), 404)
    client.scenario("normal", 0)
    health = client.read("/health")
    check(client.read("/ready")["peers"] == dict.fromkeys(("workstation", "gateway", "external"),
                                                          health["run_id"]), "Peer run IDs not reported")
    events = client.read("/events?limit=100")["events"]
    check(health["healthy"] and health["order_service"]["processed_orders"] == 6, "Normal orders")
    check(any(e["event_type"] == "order_update" for e in events), "Missing order events")
    check(not any(e["detail"].get("destination") == DESTINATION for e in events), "Unexpected destination")
    print("PASS: normal run processes six orders and emits evidence")

    run = client.scenario("suspicious", 0)["run_id"]
    evidence = client.read("/events?limit=100")
    events = evidence["events"]
    check(client.read("/health")["order_service"]["processed_orders"] == 6, "Comparable order count")
    check(any(e["event_type"] == "process_start" and e["detail"]["approved_status"] == "unknown"
              for e in events), "Missing process evidence")
    check(sum(e["event_type"] == "destination_received" for e in events) == 3, "Receiver receipts")
    check(not any(label in json.dumps(evidence) for label in (
        "suspicious", "benign_bulk", "verification_failure", "verdict", "scenario")), "Evidence leaked labels")
    check(len({e["event_id"] for e in events}) == len(events), "Duplicate IDs")
    check(all(e["run_id"] == run for e in events), "Mixed run IDs")
    check(client.read("/events?limit=100") == evidence, "Unstable event reads")
    rejected(lambda: client.read("/events?limit=101"), 400, "invalid_request")
    rejected(lambda: client.mutate("/control", {"run_id": run, "action": "block_one_destination",
                                              "target": "other.test"}), 400, "target_out_of_scope")
    rejected(lambda: client.mutate("/control", {"run_id": run, "action": "arbitrary",
                                              "target": DESTINATION}), 400, "unsupported_action")
    print("PASS: distinguishable process/network evidence, receipts, stable IDs, no verdict labels")

    control = client.control("block_one_destination")
    check(set(control) == CONTROL_KEYS and set(control["event_sequence"]) == SEQUENCE_KEYS,
          f"/control keys {sorted(control)}")
    check(control["event_sequence"]["last"] == control["event_sequence"]["after"] + 1, "Control event range")
    check(client.read("/rules")["blocked"], "Rule not applied")
    before = client.read("/health")["order_service"]["processed_orders"]
    cursor = client.read("/events?limit=1")["latest_sequence"]
    result = client.step("helper")
    check(set(result) == STEP_KEYS and set(result["event_sequence"]) == SEQUENCE_KEYS,
          f"Step keys {sorted(result)}")
    after_events = client.read(f"/events?limit=100&after={cursor}&run_id={run}")["events"]
    check(result["event_sequence"] == {"after": cursor, "last": int(after_events[-1]["event_id"][4:])},
          "Step event range")
    check(result["requests"] == ["denied"], "Block did not deny fresh request")
    check(any(e["outcome"] == "denied" and e["detail"].get("destination") == DESTINATION
              for e in after_events), "Denial not logged")
    check(not any(e["event_type"] == "destination_received" for e in after_events), "Block bypassed")
    health = client.read("/health")
    check(health["healthy"] and health["order_service"]["processed_orders"] == before + 2,
          "Scoped block damaged mission")
    client.control("unblock_one_destination")
    check(client.step("helper")["requests"] == ["observed"], "Unblock failed")
    print("PASS: scoped block logs denial, preserves orders, reversal restores delivery; "
          "contract v2 keys on /control and step responses")

    client.control("isolate_workstation")
    check(not client.read("/health")["healthy"], "Isolation not visible")
    check(client.step()["orders_accepted"] == 0, "Isolated orders processed")
    client.control("reconnect_workstation")
    check(client.read("/health")["healthy"], "Reconnect failed")
    client.control("block_one_destination")
    client.fault("arm_after_action")
    new = client.reset()["run_id"]
    check(new != run, "Run ID reused")
    check(client.read("/events")["events"] == [], "Events leaked through reset")
    check(client.read("/health")["order_service"]["processed_orders"] == 0, "Counts leaked")
    check(client.read("/health")["healthy"] and not client.read("/rules")["blocked"], "Controls leaked")
    rejected(lambda: client.step("helper", run), 409, "run_stale")
    rejected(lambda: client.control("block_one_destination", run), 409, "run_stale")
    rejected(lambda: client.read(f"/events?run_id={run}"), 409, "run_changed")
    rejected(lambda: request(client.read_url + "/internal/events", {
        "run_id": run, "source_asset": "gateway", "event_type": "network_connection",
        "detail": {"destination": DESTINATION}, "outcome": "observed"}, True), 409)
    rejected(lambda: request(client.read_url + "/internal/order", {
        "run_id": run, "order_id": "late"}, True), 409)
    for peer, path, extra in (
        ("workstation", "/internal/step", {"activity": "helper"}),
        ("gateway", "/internal/request", {"destination": DESTINATION}),
        ("external", "/internal/receive", {}),
    ):
        rejected(lambda: request(URLS[peer] + path, {"run_id": run, **extra}, True), 409)
        rejected(lambda: request(URLS[peer] + "/internal/reset", {
            "run_id": run, "previous_run_id": run}, True), 409)
    client.control("block_one_destination")
    check(client.read("/health")["healthy"], "Fault arm leaked across reset")
    check(client.step("helper")["orders_accepted"] == 2, "New run failed")
    print("PASS: isolation observable; reset clears counts/events/controls/fault arm; stale writes rejected")

    run = client.scenario("benign_bulk", 0)["run_id"]
    events = client.read("/events?limit=100")["events"]
    record = next(e for e in events if e["event_type"] == "change_record")
    check(record["detail"]["status"] == "approved" and record["detail"]["run_id"] == run,
          "Authorization missing scope")
    check(record["detail"]["destination"] == DESTINATION and record["detail"]["max_requests"] == 9,
          "Authorization missing bounds")
    check(sum(e["event_type"] == "destination_received" for e in events) == 9, "Bulk request count")
    print("PASS: benign bulk has run/process/asset/destination-scoped authorization and nine receipts")

    client.scenario("verification_failure", 0)
    check(client.read("/health")["healthy"], "Fault activated before response")
    client.control("block_one_destination")
    check(not client.read("/health")["order_service"]["available"], "Fault not visible after response")
    check(client.step("helper")["orders_accepted"] == 0, "Fault did not affect orders")
    evidence = client.read("/events?limit=100")
    check(any(e["event_type"] == "health_condition" and not e["detail"]["available"]
              for e in evidence["events"]), "No unhealthy health event")
    check("verification_failure" not in json.dumps(evidence) and "armed" not in json.dumps(evidence),
          "Fault controls leaked into evidence")
    client.control("unblock_one_destination")
    check(not client.read("/health")["healthy"], "Unblock falsely repaired unrelated fault")
    check(client.step("helper")["requests"] == ["observed"], "Network reversal did not restore path")
    client.fault("clear")
    check(client.read("/health")["healthy"] and client.step()["orders_accepted"] == 2, "Fault clear failed")
    print("PASS: separate post-response fault visible; reversal preserves fault; explicit clear restores orders")

    client.reset()
    for _ in range(12):
        client.step("bulk")
    bounded = client.read("/events?limit=5")
    check(len(bounded["events"]) == 5 and bounded["truncated"], "Unbounded event read")
    rejected(lambda: client.step(), 409, "step_budget_exhausted")
    client.reset()
    print("PASS: bounded reads and step budget; final state reset")


@contextlib.contextmanager
def in_process_services():
    """Exercise real HTTP handlers/JSON using memory streams when sockets are restricted."""
    import service

    original_request, original_path = service.request, service.TOKEN_PATH
    with tempfile.TemporaryDirectory(prefix="warehouse-demo-", dir=Path(__file__).parent) as directory:
        service.TOKEN_PATH = Path(directory) / "control-token"
        labs = {name: service.Lab(name) for name in ("orders", "workstation", "gateway", "external")}

        class Connection:
            def __init__(self, incoming):
                self.incoming, self.outgoing = io.BytesIO(incoming), bytearray()

            def makefile(self, *_args):
                return self.incoming

            def sendall(self, value):
                self.outgoing.extend(value)

        def exchange(url, body=None, authenticated=False):
            parsed = urllib.parse.urlsplit(url)
            role = parsed.hostname if parsed.hostname in labs else "orders"
            control = parsed.port == 8001
            payload = b"" if body is None else json.dumps(body).encode()
            path = parsed.path + ("?" + parsed.query if parsed.query else "")
            headers = f"{'GET' if body is None else 'POST'} {path} HTTP/1.0\r\nContent-Length: {len(payload)}\r\n"
            if authenticated:
                headers += "Authorization: Bearer " + service.token() + "\r\n"
            connection = Connection(headers.encode() + b"\r\n" + payload)
            service.handler(labs[role], control)(connection, ("127.0.0.1", 1), None)
            head, data = bytes(connection.outgoing).split(b"\r\n\r\n", 1)
            return int(head.split(b" ")[1]), json.loads(data)

        def transport(url, body=None, authenticated=False):
            status, result = exchange(url, body, authenticated)
            if status != 200:
                # Mirror service.request: keep the peer and root-cause code of a rejected chain.
                hostname = urllib.parse.urlsplit(url).hostname
                raise service.Rejected(status, result.get("error", "Rejected"), "peer_rejected",
                                       result.get("peer") or (hostname if hostname in labs else None),
                                       result.get("cause") or result.get("code"))
            return result

        service.request = transport
        try:
            yield exchange
        finally:
            service.request, service.TOKEN_PATH = original_request, original_path


@contextlib.contextmanager
def local_services():
    """Only loopback sockets and temporary files; no host network settings changed."""
    processes = []
    with tempfile.TemporaryDirectory(prefix="warehouse-demo-", dir=Path(__file__).parent) as directory:
        # Reserve distinct ports together, then release immediately before starting services.
        with contextlib.ExitStack() as stack:
            sockets = [stack.enter_context(socket.socket()) for _ in range(5)]
            for item in sockets:
                item.bind(("127.0.0.1", 0))
            ports = [item.getsockname()[1] for item in sockets]
        names = ("orders", "workstation", "gateway", "external")
        env = os.environ.copy()
        env.update({name.upper() + "_URL": f"http://127.0.0.1:{port}"
                    for name, port in zip(names, ports)})
        env.update(TOKEN_PATH=str(Path(directory) / "control-token"), BIND="127.0.0.1",
                   CONTROL_PORT=str(ports[4]), PYTHONDONTWRITEBYTECODE="1")
        os.environ.update(TOKEN_PATH=env["TOKEN_PATH"], DEMO_READ_URL=env["ORDERS_URL"],
                          DEMO_CONTROL_URL=f"http://127.0.0.1:{ports[4]}")
        os.environ.update({name.upper() + "_URL": env[name.upper() + "_URL"] for name in names})
        try:
            for name, port in zip(names, ports):
                processes.append(subprocess.Popen([sys.executable, "-B", str(Path(__file__).with_name("service.py"))],
                                                  env={**env, "ROLE": name, "PORT": str(port)},
                                                  stdout=subprocess.DEVNULL))
            yield
        finally:
            for process in processes:
                process.terminate()
            for process in processes:
                process.wait(timeout=10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--in-process", action="store_true",
                        help="Test HTTP handlers in memory; does not verify sockets or containers")
    args = parser.parse_args()
    if args.local and args.in_process:
        parser.error("choose one transport")
    mode = in_process_services() if args.in_process else local_services() if args.local else contextlib.nullcontext()
    with mode as exchange:
        # Only the in-process mode supplies its own exchange; the others use real HTTP.
        verify(exchange or http_exchange)


if __name__ == "__main__":
    main()
