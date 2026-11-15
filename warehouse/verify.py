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

# Contract v3's exact key sets (contract/README.md). Drift from the contract fails here.
CONTRACT_MAJOR = 3
READY_KEYS = {"ready", "service", "run_id", "contract_version", "peers"}
PEER_READY_KEYS = {"ready", "service", "run_id"}
PEERS = {"workstation", "workstation-08", "gateway", "external", "inventory", "reporting"}
ROLES = ("orders", "workstation", "workstation-08", "gateway", "external", "inventory", "reporting")
CONTROL_KEYS = {"run_id", "before", "after", "event_sequence"}
STEP_KEYS = {"run_id", "orders_accepted", "requests", "event_sequence"}
SEQUENCE_KEYS = {"after", "last"}
# Contract 2.1.0: GET /controls.
CONTROLS_KEYS = {"run_id", "destination", "flow", "account", "workstation", "order_intake"}
CONTROLS_PARTS = {"destination": {"name", "blocked"}, "flow": {"id", "restricted"},
                  "account": {"id", "enabled"}, "workstation": {"id", "connected"},
                  "order_intake": {"active"}}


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
    from service import DESTINATION, RETENTION, STEP_BUDGET, URLS, Rejected, request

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
    print("PASS: all seven service readiness routes; contract v3 keys on /ready and an error body")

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
    check(client.read("/ready")["peers"] == dict.fromkeys(PEERS, health["run_id"]), "Peer run IDs not reported")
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
          "contract v3 keys on /control and step responses")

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
        ("workstation-08", "/internal/account", {"enabled": False}),
        ("gateway", "/internal/request", {"destination": DESTINATION}),
        ("external", "/internal/receive", {}),
        ("inventory", "/internal/reserve", {}),
        ("reporting", "/internal/ambient", {}),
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

    verify_restart(client, rejected)
    verify_paging(client)

    verify_flow_and_controls(client, rejected)
    verify_account_disable(client, rejected)
    verify_backup_intake(client, rejected)

    client.reset()
    for _ in range(STEP_BUDGET):
        client.step()
    bounded = client.read("/events?limit=5")
    check(len(bounded["events"]) == 5 and bounded["truncated"], "Unbounded event read")
    check(bounded["retention_limit"] == RETENTION, "Retention limit")
    rejected(lambda: client.step(), 409, "step_budget_exhausted")
    check(client.read("/health")["order_service"]["processed_orders"] == 2 * STEP_BUDGET, "Order budget")
    client.reset()
    print(f"PASS: bounded reads and the {STEP_BUDGET}-step budget; final state reset")


def verify_restart(client, rejected):
    """Contract 2.2.0: restart_order_service repairs a failed order service, and only a failed one."""
    run = client.reset()["run_id"]
    client.step()
    rejected(lambda: client.control("restart_order_service"), 409, "conflict")
    client.fault("arm_after_action")
    client.control("restrict_network_flow")
    check(not client.read("/health")["healthy"], "Fault not visible after the control")
    client.control("allow_network_flow")
    restarted = client.control("restart_order_service")
    check(set(restarted) == CONTROL_KEYS and restarted["run_id"] == run, "Restart response keys")
    check(restarted["before"] == {"run_id": run, "available": False, "processed_orders": 2}
          and restarted["after"] == {"run_id": run, "available": True, "processed_orders": 2},
          f"Restart before/after {restarted['before']} {restarted['after']}")
    events = produced(client, run, restarted)
    check([(e["source_asset"], e["event_type"], e["detail"]) for e in events] == [
        ("order-service", "control_changed", {"action": "restart_order_service", "target": "order-service"}),
        ("order-service", "health_condition", {"available": True})], f"Restart events {events}")
    check(client.read("/health")["healthy"] and client.step()["orders_accepted"] == 2, "Restart did not repair")
    rejected(lambda: client.control("restart_order_service"), 409, "conflict")
    check_controls(client, run)
    print("PASS: restart_order_service repairs a failed order service, is refused while it runs, "
          "and changes no other control")


def verify_paging(client):
    """Contract 2.2.0: order=oldest pages forward through a run longer than one read."""
    from service import Rejected

    run = client.reset()["run_id"]
    for _ in range(15):
        client.step("bulk")
    tail = client.read("/events?limit=100")
    check(tail["truncated"] and tail["latest_sequence"] > 100, "Run too short to page")
    pages, after = [], 0
    while True:
        page = client.read(f"/events?limit=100&after={after}&order=oldest&run_id={run}")
        pages += page["events"]
        if not page["truncated"]:
            break
        after = int(page["events"][-1]["event_id"][4:])
    check([e["event_id"] for e in pages] == [f"evt-{i:06d}" for i in range(1, tail["latest_sequence"] + 1)],
          "Pages do not cover the run in order")
    check(pages[-100:] == tail["events"], "Pages disagree with the tail")
    try:
        client.read("/events?limit=100&order=newest")
        check(False, "Unknown order accepted")
    except Rejected as exc:
        check(exc.status == 400, "Unknown order status")
    client.reset()
    print("PASS: order=oldest pages forward through the whole run; the default stays the tail")


def produced(client, run, result):
    """The events a step or control produced, read back by its event_sequence."""
    sequence = result["event_sequence"]
    events = client.read(f"/events?limit=100&after={sequence['after']}&run_id={run}")["events"]
    return [e for e in events if int(e["event_id"][4:]) <= sequence["last"]]


def check_controls(client, run, **expected):
    """Exact /controls key sets (contract 2.1.0) and the expected state."""
    view = client.read("/controls")
    check(set(view) == CONTROLS_KEYS and all(set(view[part]) == keys for part, keys in CONTROLS_PARTS.items()),
          f"/controls keys {sorted(view)}")
    state = {"blocked": view["destination"]["blocked"], "restricted": view["flow"]["restricted"],
             "enabled": view["account"]["enabled"], "connected": view["workstation"]["connected"],
             "intake": view["order_intake"]["active"]}
    wanted = {"blocked": False, "restricted": False, "enabled": True, "connected": True,
              "intake": "workstation-07", **expected}
    check(view["run_id"] == run and state == wanted, f"/controls state {state}, expected {wanted}")
    return view


def verify_flow_and_controls(client, rejected):
    from service import DESTINATION, FLOW, URLS, request

    run = client.reset()["run_id"]
    before = check_controls(client, run)
    check((before["destination"]["name"], before["flow"]["id"], before["account"]["id"],
           before["workstation"]["id"]) == (DESTINATION, FLOW, "svc-warehouse-helper", "workstation-07"),
          "/controls identifiers")
    check(client.step("helper")["requests"] == ["observed"], "Helper path closed before any control")

    control = client.control("restrict_network_flow")
    check(set(control) == CONTROL_KEYS and control["before"] == before, "Restrict response before-state")
    after = check_controls(client, run, restricted=True)
    check(control["after"] == after, "Restrict response after-state")
    changed = produced(client, run, control)
    check(len(changed) == 1 and changed[0]["source_asset"] == "gateway"
          and changed[0]["detail"] == {"action": "restrict_network_flow", "target": FLOW}, "Restrict control event")
    check(not client.read("/rules")["blocked"], "Flow restriction changed the destination rule")

    orders = client.read("/health")["order_service"]["processed_orders"]
    denied = client.step("helper")
    events = produced(client, run, denied)
    check(denied["requests"] == ["denied"] and denied["orders_accepted"] == 2, "Restricted helper request")
    check(any(e["source_asset"] == "gateway" and e["outcome"] == "denied"
              and e["detail"]["process"] == "warehouse-helper" for e in events), "Helper denial not logged")
    check(not any(e["event_type"] == "destination_received" for e in events), "Restriction bypassed")

    reconciled = client.step("reconcile")
    events = produced(client, run, reconciled)
    check(reconciled["requests"] == ["observed"] and reconciled["orders_accepted"] == 2,
          "Restriction stopped the approved process")
    check(any(e["event_type"] == "process_start" and e["detail"] == {
        "process": "inventory-reconciler", "approved_status": "approved", "modeled": True} for e in events),
        "Reconciler process evidence")
    check(any(e["source_asset"] == "gateway" and e["outcome"] == "observed"
              and e["detail"]["process"] == "inventory-reconciler" for e in events), "Reconciler request not named")
    check(sum(e["event_type"] == "destination_received" for e in events) == 1, "Reconciler receipt")
    health = client.read("/health")
    check(health["healthy"] and health["order_service"]["processed_orders"] == orders + 4,
          "Flow restriction damaged mission")

    client.control("block_one_destination")
    check_controls(client, run, restricted=True, blocked=True)
    check(client.step("reconcile")["requests"] == ["denied"], "Destination block spared a process")
    client.control("unblock_one_destination")
    client.control("allow_network_flow")
    check_controls(client, run)
    check(client.step("helper")["requests"] == ["observed"], "Allow did not restore the flow")
    rejected(lambda: client.mutate("/control", {"run_id": run, "action": "restrict_network_flow",
                                              "target": DESTINATION}), 400, "target_out_of_scope")

    # A peer on another run: the coordinator refuses to join mixed state into one view.
    other = "0" * 24
    request(URLS["gateway"] + "/internal/reset", {"run_id": other, "previous_run_id": run}, True)
    rejected(lambda: client.read("/controls"), 409, "run_stale")
    check(client.read("/ready")["peers"]["gateway"] == other, "Peer run not visible")
    run = client.reset()["run_id"]
    check_controls(client, run)
    evidence = json.dumps([client.read("/controls"), client.read("/events?limit=100")])
    check(not any(word in evidence for word in ("armed", "fault", "scenario", "verdict")),
          "/controls leaked operator state")
    print("PASS: flow restriction denies warehouse-helper and forwards inventory-reconciler; a block denies both; "
          "/controls reports every control with contract 2.1 keys and refuses mixed runs")


def verify_account_disable(client, rejected):
    from service import ACCOUNT, DESTINATION

    run = client.reset()["run_id"]
    before = check_controls(client, run)
    control = client.control("disable_account")
    after = check_controls(client, run, enabled=False)
    check(set(control) == CONTROL_KEYS and (control["before"], control["after"]) == (before, after),
          "Disable response states")
    changed = produced(client, run, control)
    check(len(changed) == 1 and changed[0]["source_asset"] == "workstation"
          and changed[0]["detail"] == {"action": "disable_account", "target": ACCOUNT}, "Disable control event")

    for activity in ("helper", "bulk"):
        orders = client.read("/health")["order_service"]["processed_orders"]
        result = client.step(activity)
        events = produced(client, run, result)
        check(result["orders_accepted"] == 2 and result["requests"] == [], f"Disabled {activity} step")
        denials = [e for e in events if e["event_type"] == "control_denial"]
        check(len(denials) == 1 and denials[0]["detail"] == {"reason": "account disabled"}
              and denials[0]["outcome"] == "denied", "Account denial not logged once")
        check(not any(e["event_type"] in ("process_start", "destination_received")
                      or e["source_asset"] == "gateway" for e in events), "Disabled account still acted")
        health = client.read("/health")
        check(health["healthy"] and health["order_service"]["processed_orders"] == orders + 2,
              "Account disable damaged mission")
    check(client.step("reconcile")["requests"] == ["observed"], "Account disable stopped the approved process")
    check(client.step("orders")["orders_accepted"] == 2, "Account disable stopped orders")

    client.control("enable_account")
    check_controls(client, run)
    check(client.step("helper")["requests"] == ["observed"], "Enable did not restore the helper")
    rejected(lambda: client.mutate("/control", {"run_id": run, "action": "disable_account",
                                              "target": DESTINATION}), 400, "target_out_of_scope")
    client.control("disable_account")
    run = client.reset()["run_id"]
    check_controls(client, run)
    print("PASS: account disable refuses helper and bulk activity with one logged denial and no request; "
          "orders and reconcile continue; enable and reset restore it")


def order_stations(events):
    return {e["source_asset"] for e in events
            if e["event_type"] == "network_connection" and e["detail"]["destination"] == "order-service"}


def verify_backup_intake(client, rejected):
    from service import BACKUP, INTAKE

    run = client.reset()["run_id"]
    before = check_controls(client, run)
    control = client.control("activate_backup")
    after = check_controls(client, run, intake=BACKUP)
    check(set(control) == CONTROL_KEYS and (control["before"], control["after"]) == (before, after),
          "Backup response states")
    changed = produced(client, run, control)
    check(len(changed) == 1 and changed[0]["detail"] == {"action": "activate_backup", "target": INTAKE},
          "Backup control event")
    result = client.step("orders")
    check(result["orders_accepted"] == 2 and order_stations(produced(client, run, result)) == {BACKUP},
          "Orders did not come from the backup")

    client.control("isolate_workstation")
    check_controls(client, run, intake=BACKUP, connected=False)
    health = client.read("/health")
    check(health["healthy"] and not health["workstation"]["connected"] and not health["workstation"]["healthy"],
          "Backup intake does not keep the mission healthy while isolated")
    orders = health["order_service"]["processed_orders"]
    result = client.step("orders")
    check(result["orders_accepted"] == 2 and order_stations(produced(client, run, result)) == {BACKUP},
          "Isolated run lost backup orders")
    for activity in ("helper", "reconcile"):
        result = client.step(activity)
        events = produced(client, run, result)
        check(result["orders_accepted"] == 2 and result["requests"] == [], f"Isolated {activity} step")
        check([e["detail"] for e in events if e["event_type"] == "control_denial"]
              == [{"reason": "workstation isolated"}], "Isolation denial not logged once")
        check(not any(e["source_asset"] == "gateway" for e in events), "Isolated workstation still sent")
    check(client.read("/health")["order_service"]["processed_orders"] == orders + 6, "Backup orders not counted")
    rejected(lambda: client.control("restore_primary"), 409, "conflict")
    check_controls(client, run, intake=BACKUP, connected=False)

    client.control("reconnect_workstation")
    client.control("restore_primary")
    check_controls(client, run)
    result = client.step("orders")
    check(order_stations(produced(client, run, result)) == {"workstation-07"}, "Restore did not return intake")
    run = client.reset()["run_id"]
    client.fault("arm_after_action")
    client.control("activate_backup")
    check(client.read("/health")["healthy"], "Armed fault fired on activate_backup")
    client.control("restrict_network_flow")
    check(not client.read("/health")["order_service"]["available"], "Armed fault did not fire on a forward control")
    run = client.reset()["run_id"]
    check_controls(client, run)
    check(client.read("/health")["healthy"], "Reset left the fault or a control")
    print("PASS: backup intake keeps orders flowing while workstation-07 is isolated; restore is refused while "
          "isolated; the armed fault skips activate_backup; reset clears every 2.1 control")


@contextlib.contextmanager
def in_process_services():
    """Exercise real HTTP handlers/JSON using memory streams when sockets are restricted."""
    import service

    original_request, original_path = service.request, service.TOKEN_PATH
    with tempfile.TemporaryDirectory(prefix="warehouse-demo-", dir=Path(__file__).parent) as directory:
        service.TOKEN_PATH = Path(directory) / "control-token"
        labs = {name: service.make_service(name) for name in ROLES}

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
            sockets = [stack.enter_context(socket.socket()) for _ in range(len(ROLES) + 1)]
            for item in sockets:
                item.bind(("127.0.0.1", 0))
            ports = [item.getsockname()[1] for item in sockets]
        variables = {name: name.upper().replace("-", "_") + "_URL" for name in ROLES}
        env = os.environ.copy()
        env.update({variables[name]: f"http://127.0.0.1:{port}" for name, port in zip(ROLES, ports)})
        env.update(TOKEN_PATH=str(Path(directory) / "control-token"), BIND="127.0.0.1",
                   CONTROL_PORT=str(ports[-1]), PYTHONDONTWRITEBYTECODE="1")
        os.environ.update(TOKEN_PATH=env["TOKEN_PATH"], DEMO_READ_URL=env["ORDERS_URL"],
                          DEMO_CONTROL_URL=f"http://127.0.0.1:{ports[-1]}")
        os.environ.update({variable: env[variable] for variable in variables.values()})
        try:
            for name, port in zip(ROLES, ports):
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
