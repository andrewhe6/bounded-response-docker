"""Full HTTP verification; --local runs identical services without Docker."""
import argparse
import contextlib
import http.client
import json
import io
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
from datetime import datetime, timezone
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
# Contract 3.0.0: GET /components, its components in order, and their counters.
COMPONENTS_KEYS = {"run_id", "traffic", "components"}
TRAFFIC_KEYS = {"enabled", "interval_seconds", "ticks"}
COMPONENT_KEYS = {"workstation-07": ("orders", "reconciliations", "stopped"), "backup-station-01": ("orders",),
                  "workstation-08": ("orders", "label_syncs", "label_syncs_denied"),
                  "order-service": ("accepted", "failed"), "inventory": ("reservations", "reads"),
                  "reporting": ("reports", "uploads", "uploads_denied"), "gateway": ("forwarded", "denied"),
                  "archive.example.test": ("received",), "drop.example.test": ("received",)}
ZERO = {name: dict.fromkeys(keys, 0) for name, keys in COMPONENT_KEYS.items()}
# Contract 3.1.0: GET /metrics, each series' exact label keys, and the modeled sizes.
METRICS_KEYS = {"run_id", "series"}
SERIES_KEYS = {"name", "labels", "value"}
FLOW_LABELS = ("host", "process", "account", "destination", "outcome")
METRIC_LABELS = {"gateway_requests_total": FLOW_LABELS, "gateway_bytes_total": FLOW_LABELS,
                 "process_runs_total": ("host", "process", "account"),
                 "inventory_rows_read_total": ("host", "process", "account", "query"),
                 "orders_total": ("station", "outcome"), "control_denials_total": ("host", "reason")}
# Contract 3.5.0: GET /more-controls.
MORE_KEYS = {"run_id", "flow_rate_limit", "export", "sessions"}
MORE_PARTS = {"flow_rate_limit": {"id", "limited", "bytes_per_minute", "until"},
              "export": {"id", "quarantined", "wiped"}, "sessions": {"id", "ended"}}
RECONCILER = ("workstation-07", "inventory-reconciler", "svc-reconciler")
REPORTER = ("reporting", "report-builder", "svc-reporting")


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def http_exchange(url, body=None, authenticated=False):
    """One request; returns (status, JSON body) and does not raise on an error status.
    `authenticated` is True for the lab's token, or another token itself (3.2.0's adapter identity)."""
    from service import OPENER, token

    headers = {"Content-Type": "application/json"}
    if authenticated:
        headers["Authorization"] = "Bearer " + (authenticated if isinstance(authenticated, str) else token())
    data = None if body is None else json.dumps(body).encode()
    try:
        with OPENER.open(urllib.request.Request(url, data=data, headers=headers), timeout=5) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as exc:
        return exc.code, json.load(exc)


def boot_run(client, timeout=60):
    """3.0.0: the coordinator starts a run by itself once every peer answers."""
    deadline = time.monotonic() + timeout
    while True:
        ready = client.ready()
        if ready["run_id"] is not None and set(ready["peers"].values()) == {ready["run_id"]}:
            return ready
        check(time.monotonic() < deadline, f"No run after boot: {ready}")
        time.sleep(0.25)


def http_console(port):
    """Raw requests to the console on 127.0.0.1:port with exactly the given headers, Host included."""
    def send(method, path, headers, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for name, value in headers.items():
                connection.putheader(name, value)
            if body is not None:
                connection.putheader("Content-Length", str(len(body)))
            connection.endheaders(body)
            response = connection.getresponse()
            return response.status, {k.lower(): v for k, v in response.getheaders()}, response.read()
        finally:
            connection.close()
    return send


def verify(exchange=http_exchange, tick=None, console=None, adapter=None):
    """Every check. `tick` runs one ambient tick directly (in-process); without it, ticks come from
    the lab's own schedule. `console` is (send, published port) for the operator console. `adapter`
    is the agent-contract adapter (3.2.0) as an AdapterClient; in Docker it is the `adapter` service
    when the lab runs with `--profile agent-contract`, read-only."""
    from demo import Client

    if console is None:
        port = int(os.getenv("CONSOLE_PORT", "8002"))
        console = (http_console(port), int(os.getenv("CONSOLE_PUBLIC_PORT") or port))
    if adapter is None:
        adapter = AdapterClient.over_http(os.getenv("ADAPTER_READ_URL", "http://adapter:8000"))
    client = Client()
    ready = boot_run(client)
    # The checks expect no tick between their requests; the traffic group runs its own ticks.
    traffic = client.read("/components")["traffic"]["enabled"]
    client.traffic(False)
    try:
        verify_all(client, ready, exchange, tick, console)
        verify_adapter_identity(client, exchange)
        verify_adapter(client, adapter)
    finally:
        with contextlib.suppress(Exception):
            client.traffic(traffic)  # leave the lab's traffic as it was


def verify_all(client, ready, exchange, tick, console):
    from service import DESTINATION, RETENTION, STEP_BUDGET, URLS, Rejected, request

    check(set(ready) == READY_KEYS and set(ready["peers"]) == PEERS, f"/ready keys {sorted(ready)}")
    check(type(ready["contract_version"]) is str
          and ready["contract_version"].startswith(f"{CONTRACT_MAJOR}."), "Contract version")
    for peer in sorted(PEERS):
        check(set(request(URLS[peer] + "/ready")) == PEER_READY_KEYS, f"{peer} /ready keys")
    status, error = exchange(client.control_url + "/operator/reset", {"run_id": None})
    check(status == 401 and error == {"error": "Unauthorized", "code": "unauthorized"},
          f"Error body {error}")
    print("PASS: all seven service readiness routes; the coordinator started a run by itself; "
          "contract v3 keys on /ready and an error body")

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
    verify_attacks(client)
    verify_traffic(client, rejected, tick)
    verify_metrics(client, rejected, tick)
    verify_siphon(client)
    verify_masquerade(client)
    verify_more_controls(client, rejected)
    verify_console(client, *console)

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
        "process": "inventory-reconciler", "approved_status": "approved", "account": "svc-reconciler",
        "modeled": True} for e in events), "Reconciler process evidence")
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


def check_more(client, run, **expected):
    """Exact /more-controls key sets (contract 3.5.0) and the expected state."""
    view = client.read("/more-controls")
    check(set(view) == MORE_KEYS and all(set(view[part]) == keys for part, keys in MORE_PARTS.items()),
          f"/more-controls keys {sorted(view)}")
    state = {"limited": view["flow_rate_limit"]["limited"], "quarantined": view["export"]["quarantined"],
             "wiped": view["export"]["wiped"], "ended": view["sessions"]["ended"]}
    wanted = {"limited": False, "quarantined": False, "wiped": False, "ended": False, **expected}
    check(view["run_id"] == run and state == wanted, f"/more-controls state {state}, expected {wanted}")
    check((view["flow_rate_limit"]["until"] is None) != state["limited"], "A rate limit's end")
    return view


def verify_more_controls(client, rejected):
    """Contract 3.5.0: a flow rate limit the gateway lifts by itself, a quarantined export, ended sessions, and a
    wipe with no undo, each with a control event and a /more-controls readback; /controls keeps its keys."""
    from service import ACCOUNT, DESTINATION, EXPORT, FLOW, SESSIONS

    run = client.reset()["run_id"]
    before = check_more(client, run)
    check((before["flow_rate_limit"]["id"], before["export"]["id"], before["sessions"]["id"])
          == (FLOW, EXPORT, SESSIONS), "/more-controls identifiers")
    check_controls(client, run)

    control = client.control("rate_limit_flow")
    after = check_more(client, run, limited=True)
    check(set(control) == CONTROL_KEYS and control["before"] == before
          and control["after"]["flow_rate_limit"]["limited"], "Rate limit response states")
    changed = produced(client, run, control)
    check(len(changed) == 1 and changed[0]["source_asset"] == "gateway"
          and changed[0]["detail"] == {"action": "rate_limit_flow", "target": FLOW}, "Rate limit control event")
    check_controls(client, run)  # /controls never shows it: its keys are version 2's
    check(client.step("helper")["requests"] == ["denied"], "The rate limit let a 256 KiB upload through")
    check(client.step("reconcile")["requests"] == ["observed"], "The rate limit stopped the reconciler")
    check(client.step("drop")["requests"] == ["observed"], "The rate limit stopped the drop site")
    client.control("lift_flow_rate_limit")
    check_more(client, run)
    check(client.step("helper")["requests"] == ["observed"], "Lifting the rate limit didn't restore the flow")
    client.control("rate_limit_flow")
    until = datetime.fromisoformat(client.read("/more-controls")["flow_rate_limit"]["until"])
    left = (until - datetime.now(timezone.utc)).total_seconds()
    check(0 < left <= 300, "A rate limit lasts at most 300 seconds")
    if left <= 5:  # --local and --in-process set a short limit; in Docker it is 300 seconds
        time.sleep(left + 0.5)
        check_more(client, run)
        lifted = [e for e in client.read("/events?limit=5")["events"] if e["event_type"] == "control_changed"]
        check(lifted and lifted[-1]["detail"] == {"action": "lift_flow_rate_limit", "target": FLOW},
              "The gateway's own lift wasn't recorded")
        check(client.step("helper")["requests"] == ["observed"], "The rate limit outlived its end")
        print("PASS: the gateway lifted the flow rate limit by itself at its end, with one control event")
    else:
        client.control("lift_flow_rate_limit")

    control = client.control("quarantine_export")
    check_more(client, run, quarantined=True)
    check(produced(client, run, control)[0]["source_asset"] == "workstation", "Quarantine control event")
    result = client.step("stager")
    events = produced(client, run, result)
    denials = [e for e in events if e["event_type"] == "control_denial"]
    check(result["requests"] == [] and result["orders_accepted"] == 2, "A quarantined export was uploaded")
    check(len(denials) == 1 and denials[0]["detail"] == {"reason": "export quarantined"}, "Quarantine denial")
    check(not any(e["event_type"] == "db_query" for e in events), "A quarantined stager still exported")
    check(client.step("helper")["requests"] == ["observed"], "The quarantine stopped the helper")
    rejected(lambda: client.control("wipe_staged_export") and client.control("wipe_staged_export"), 409, "conflict")
    check_more(client, run, quarantined=True, wiped=True)
    result = client.step("stager")
    check([e["detail"] for e in produced(client, run, result) if e["event_type"] == "control_denial"]
          == [{"reason": "export wiped"}], "Wiped export denial")
    rejected(lambda: client.control("release_export"), 409, "conflict")
    check_more(client, run, quarantined=True, wiped=True)

    run = client.reset()["run_id"]
    check_more(client, run)
    rejected(lambda: client.control("wipe_staged_export"), 409, "conflict")  # only once quarantined
    client.control("quarantine_export")
    client.control("release_export")
    check_more(client, run)
    check(client.step("stager")["requests"] == ["observed", "observed"], "Release didn't restore the stager")

    client.control("end_sessions")
    check_more(client, run, ended=True)
    for activity in ("helper", "masquerade"):
        result = client.step(activity)
        denials = [e for e in produced(client, run, result) if e["event_type"] == "control_denial"]
        check(result["requests"] == [] and [e["detail"] for e in denials] == [{"reason": "sessions ended"}],
              f"Ended sessions still ran {activity}")
    check(client.step("reconcile")["requests"] == ["observed"], "Ended sessions stopped the reconciler")
    check_controls(client, run)  # the account stays enabled: label sync on workstation-08 goes on
    client.control("allow_sessions")
    check(client.step("helper")["requests"] == ["observed"], "Allowing sessions didn't restore the helper")
    for action, target in (("rate_limit_flow", DESTINATION), ("end_sessions", ACCOUNT), ("quarantine_export", FLOW)):
        rejected(lambda: client.mutate("/control", {"run_id": run, "action": action, "target": target}), 400,
                 "target_out_of_scope")
    client.control("end_sessions")
    client.control("rate_limit_flow")
    run = client.reset()["run_id"]
    check_more(client, run)
    print("PASS: 3.5.0's controls: a flow rate limit, a quarantined export, ended sessions and a wipe with no undo "
          "(only once quarantined, never released), each read back on /more-controls; reset clears them")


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


def trace(events):
    """A step's events beyond its orders, in order, as short tuples."""
    steps = []
    for e in events:
        detail = e["detail"]
        if e["event_type"] == "process_start":
            steps.append(("start", detail["process"], detail["approved_status"], detail["account"]))
        elif e["event_type"] == "db_query":
            steps.append(("query", detail["process"], detail["account"], detail["host"], detail["query"]))
        elif e["event_type"] == "network_connection" and e["source_asset"] == "gateway":
            steps.append(("request", detail["process"], detail["destination"], e["outcome"]))
        elif e["event_type"] == "destination_received":
            steps.append(("received", detail["destination"]))
        elif e["event_type"] == "control_denial":
            steps.append(("refused", detail["reason"]))
    return steps


def verify_attacks(client):
    """Contract 3.0.0: the stager, drop and compromise activities, every process's account, and which
    single control stops which part of each."""
    from components import STOCK_ROWS
    from service import DESTINATION, DROP

    helper = ("start", "warehouse-helper", "unknown", "svc-warehouse-helper")
    sync = ("start", "archive-sync", "unknown", "svc-archive-sync")
    export = ("query", "archive-sync", "svc-archive-sync", "workstation-07", "bulk_export")

    def sent(process, destination):
        return [("received", destination), ("request", process, destination, "observed")]

    run = client.reset()["run_id"]
    expected = {
        "stager": [sync, export, *sent("archive-sync", DESTINATION), *sent("archive-sync", DESTINATION)],
        "drop": [helper, *sent("warehouse-helper", DROP)],
        "compromise": [helper, *sent("warehouse-helper", DESTINATION), *sent("warehouse-helper", DROP),
                       sync, export, *sent("archive-sync", DESTINATION),
                       ("start", "update-agent", "unknown", "svc-update")]}
    for activity, steps in expected.items():
        result = client.step(activity)
        events = produced(client, run, result)
        check(result["orders_accepted"] == 2 and trace(events) == steps, f"{activity} events {trace(events)}")
        check(len(result["requests"]) == len([s for s in steps if s[0] == "request"]), f"{activity} requests")
        check(all(e["detail"]["rows"] == STOCK_ROWS and e["detail"]["table"] == "stock"
                  for e in events if e["event_type"] == "db_query"), "Bulk export rows")
    events = client.read("/events?limit=100")["events"]
    received = [e["detail"]["request_number"] for e in events if e["event_type"] == "destination_received"]
    check(received == list(range(1, len(received) + 1)), "Receipts not numbered across both destinations")
    check(not any(word in json.dumps(events) for word in ("stager", "compromise", "attack", "exfil")),
          "Evidence names an activity")
    print("PASS: stager, drop and compromise emit their process starts with accounts, the inventory's bulk export "
          "and their archive and drop-site requests; receipts name their destination")

    # The narrowest single control that stops every request differs per attack.
    stopped = {None: {"stager": ["observed"] * 2, "drop": ["observed"], "compromise": ["observed"] * 3},
               "restrict_network_flow": {"stager": ["observed"] * 2, "drop": ["observed"],
                                         "compromise": ["denied", "observed", "observed"]},
               "block_one_destination": {"stager": ["denied"] * 2, "drop": ["observed"],
                                         "compromise": ["denied", "observed", "denied"]},
               "disable_account": {"stager": ["observed"] * 2, "drop": [], "compromise": ["observed"]}}
    for action, outcomes in stopped.items():
        run = client.reset()["run_id"]
        if action:
            client.control(action)
        for activity, requests in outcomes.items():
            result = client.step(activity)
            check(result["requests"] == requests, f"{activity} under {action}: {result['requests']}")
    run = client.reset()["run_id"]
    client.control("disable_account")
    result = client.step("compromise")
    check(trace(produced(client, run, result)) == [
        ("refused", "account disabled"), sync, export, *sent("archive-sync", DESTINATION),
        ("start", "update-agent", "unknown", "svc-update")], "Compromise with the helper's account disabled")
    run = client.reset()["run_id"]
    for action in ("activate_backup", "isolate_workstation"):
        client.control(action)
    for activity in ("stager", "drop", "compromise"):
        result = client.step(activity)
        events = produced(client, run, result)
        check(result["orders_accepted"] == 2 and result["requests"] == []
              and trace(events) == [("refused", "workstation isolated")]
              and order_stations(events) == {"backup-station-01"}, f"{activity} while isolated")
    client.reset()
    print("PASS: a flow restriction stops only the helper's archive uploads, a block every archive upload but not "
          "the drop site, an account disable the helper alone, and an isolation everything on workstation-07")


def after_ticks(counts, first, last, connected=True, backup=False, blocked=False, enabled=True, fault=False):
    """/components counters after ticks first..last of a run with these controls in effect: the
    contract's schedule and control table (3.0.0), one tick at a time."""
    counts = json.loads(json.dumps(counts))
    for tick in range(first, last + 1):
        station = "backup-station-01" if backup else "workstation-07" if connected else None
        if station:
            counts[station]["orders"] += 1
        else:
            counts["workstation-07"]["stopped"] += 1  # isolated while intake is still on it
        counts["workstation-08"]["orders"] += 1
        orders = 2 if station else 1
        counts["order-service"]["failed" if fault else "accepted"] += orders
        counts["inventory"]["reservations"] += 0 if fault else orders
        if tick % 2 == 0:
            counts["workstation-08"]["label_syncs" if enabled else "label_syncs_denied"] += 1
        uploads = 0
        if tick % 3 == 0 and connected:
            counts["workstation-07"]["reconciliations"] += 1
            uploads += 1
        if tick % 5 == 0:
            counts["reporting"]["reports"] += 1
            counts["reporting"]["uploads_denied" if blocked else "uploads"] += 1
            uploads += 1
        counts["inventory"]["reads"] += uploads
        counts["gateway"]["denied" if blocked else "forwarded"] += uploads
        counts["archive.example.test"]["received"] += 0 if blocked else uploads
    return counts


def ambient(client, ticks, tick=None):
    """At least `ticks` more ambient ticks, then /components with the traffic off. In-process they
    run directly; otherwise the lab's schedule runs them while the traffic is on."""
    target = client.read("/components")["traffic"]["ticks"] + ticks
    if tick:
        for _ in range(ticks):
            check(tick(), "No active run for an ambient tick")
    else:
        interval = client.traffic(True)["interval_seconds"]
        deadline = time.monotonic() + (ticks + 2) * interval + 10
        try:
            while client.read("/components")["traffic"]["ticks"] < target:
                check(time.monotonic() < deadline, "Ambient traffic stalled")
                time.sleep(0.2)
        finally:
            client.traffic(False)  # waits for a tick in progress, so the counts below are whole ticks
    view = client.read("/components")
    check(view["traffic"]["ticks"] >= target and not view["traffic"]["enabled"], f"Traffic {view['traffic']}")
    return view


def unmetered(client):
    """What ambient traffic never changes: the run's events, /health, /rules and /controls."""
    return [client.read("/events?limit=100&order=oldest"), client.read("/health"), client.read("/rules"),
            client.read("/controls")]


def verify_traffic(client, rejected, tick):
    """Contract 3.0.0: ambient traffic is metered on /components only, on the contract's schedule,
    and the controls shape it."""
    from service import URLS, request

    run = client.reset()["run_id"]
    view = client.read("/components")
    check(set(view) == COMPONENTS_KEYS and set(view["traffic"]) == TRAFFIC_KEYS
          and list(view["components"]) == list(COMPONENT_KEYS)
          and all(list(view["components"][name]) == list(keys) for name, keys in COMPONENT_KEYS.items()),
          f"/components keys {view}")
    interval = view["traffic"]["interval_seconds"]
    check(view["run_id"] == run and view["traffic"] == {"enabled": False, "interval_seconds": interval, "ticks": 0}
          and view["components"] == ZERO and 1 <= interval <= 60, f"/components after a reset {view}")

    # The switch: exact fields, not run-bound, no event; a reset keeps it on or off.
    check(client.traffic(True) == {"enabled": True, "interval_seconds": interval}
          and client.traffic(False) == {"enabled": False, "interval_seconds": interval}, "Traffic switch")
    for body in ({"enabled": "on"}, {"enabled": True, "run_id": run}, {"state": True}):
        rejected(lambda: client.mutate("/operator/traffic", body), 400, "invalid_request")
    check(client.read("/events?limit=1")["latest_sequence"] == 0, "The traffic switch emitted an event")
    client.traffic(True)
    client.reset()
    check(client.read("/components")["traffic"]["enabled"], "A reset turned the traffic off")
    client.traffic(False)

    # Metering: steps never change /components, and ticks never change anything else.
    run = client.reset()["run_id"]
    client.step("helper")
    check(client.read("/components")["components"] == ZERO, "A step changed /components")
    before = unmetered(client)
    view = ambient(client, 5, tick)
    ticks = view["traffic"]["ticks"]
    check(unmetered(client) == before, "Ambient traffic changed /events, /health, /rules or /controls")
    check(view["run_id"] == run and view["components"] == after_ticks(ZERO, 1, ticks),
          f"Ambient counts after {ticks} ticks: {view['components']}")
    if not tick:
        time.sleep(interval + 1)
        check(client.read("/components") == view, "Ticks ran while the traffic was off")
    print(f"PASS: ambient traffic follows the schedule over {ticks} ticks and is metered on /components only: "
          "/events, /health, /rules and /controls never change; the switch is exact, unbound and silent")

    # A block, an account disable, an isolation with intake on workstation-07, and an order fault.
    run = client.reset()["run_id"]
    client.fault("arm_after_action")
    for action in ("block_one_destination", "disable_account", "isolate_workstation"):
        client.control(action)
    check(not client.read("/health")["order_service"]["available"], "The armed fault did not fire")
    view = ambient(client, 5, tick)
    ticks = view["traffic"]["ticks"]
    check(view["components"] == after_ticks(ZERO, 1, ticks, connected=False, blocked=True, enabled=False, fault=True),
          f"Controlled ambient counts after {ticks} ticks: {view['components']}")
    client.fault("clear")

    # Intake on the backup with workstation-07 isolated, and the flow restricted: no ambient effect.
    run = client.reset()["run_id"]
    for action in ("activate_backup", "isolate_workstation", "restrict_network_flow"):
        client.control(action)
    view = ambient(client, 5, tick)
    ticks = view["traffic"]["ticks"]
    check(view["components"] == after_ticks(ZERO, 1, ticks, connected=False, backup=True),
          f"Backup ambient counts after {ticks} ticks: {view['components']}")

    # A metered service on another run: the coordinator refuses to join mixed state into one view.
    request(URLS["reporting"] + "/internal/reset", {"run_id": "0" * 24, "previous_run_id": run}, True)
    rejected(lambda: client.read("/components"), 409, "run_stale")
    client.reset()
    print("PASS: the controls shape ambient work as the contract's table says: a block denies uploads, a disable "
          "refuses label sync, isolation stops lane A and reconciliation unless the backup takes lane A, "
          "a fault fails orders, a flow restriction changes nothing; /components refuses mixed runs")


def metric_view(client):
    """GET /metrics as {(name, sorted label items): value}, after its exact key sets, label keys and
    order are checked (contract 3.1.0)."""
    view = client.read("/metrics")
    check(set(view) == METRICS_KEYS and type(view["series"]) is list and len(view["series"]) <= 256,
          f"/metrics keys {sorted(view)}")
    keys = []
    for item in view["series"]:
        check(set(item) == SERIES_KEYS and item["name"] in METRIC_LABELS
              and set(item["labels"]) == set(METRIC_LABELS[item["name"]])
              and all(type(value) is str for value in item["labels"].values())
              and type(item["value"]) is int and item["value"] >= 0, f"/metrics series {item}")
        keys.append((item["name"], tuple(sorted(item["labels"].items()))))
    check(keys == sorted(keys) and len(set(keys)) == len(keys), "/metrics series unsorted or repeated")
    return view["run_id"], {key: item["value"] for key, item in zip(keys, view["series"])}


def metric(name, value, totals, **labels):
    """Add to one expected series of the /metrics model."""
    key = (name, tuple(sorted(labels.items())))
    totals[key] = totals.get(key, 0) + value


def flow(totals, owner, destination, outcome, size, requests=1):
    host, process, account = owner
    labels = {"host": host, "process": process, "account": account, "destination": destination, "outcome": outcome}
    metric("gateway_requests_total", requests, totals, **labels)
    metric("gateway_bytes_total", size * requests, totals, **labels)


def ambient_metrics(totals, first, last, connected=True, backup=False, blocked=False, enabled=True, fault=False):
    """/metrics after ambient ticks first..last on top of `totals`: the contract's schedule and
    control table (3.1.0), one tick at a time."""
    from service import DESTINATION, STOCK_READ_ROWS, UPLOAD_BYTES

    totals = dict(totals)
    outcome = "failed" if fault else "accepted"
    for tick in range(first, last + 1):
        station = "backup-station-01" if backup else "workstation-07" if connected else None
        if station:
            metric("orders_total", 1, totals, station=station, outcome=outcome)
        else:
            metric("control_denials_total", 1, totals, host="workstation-07", reason="workstation isolated")
        metric("orders_total", 1, totals, station="workstation-08", outcome=outcome)
        if tick % 2 == 0:
            if enabled:
                metric("process_runs_total", 1, totals, host="workstation-08", process="label-sync",
                       account="svc-warehouse-helper")
            else:
                metric("control_denials_total", 1, totals, host="workstation-08", reason="account disabled")
        for owner, due in ((RECONCILER, tick % 3 == 0 and connected), (REPORTER, tick % 5 == 0)):
            if due:
                host, process, account = owner
                metric("process_runs_total", 1, totals, host=host, process=process, account=account)
                metric("inventory_rows_read_total", STOCK_READ_ROWS, totals, host=host, process=process,
                       account=account, query="stock_read")
                flow(totals, owner, DESTINATION, "denied" if blocked else "observed", UPLOAD_BYTES[process])
    return totals


def verify_metrics(client, rejected, tick):
    """Contract 3.1.0: GET /metrics counts ambient and step work alike, with modeled bytes, on its
    own; nothing else changes because of it."""
    from service import DESTINATION, URLS, UPLOAD_BYTES, request

    run = client.reset()["run_id"]
    seen_run, totals = metric_view(client)
    check(seen_run == run and totals == {}, f"/metrics after a reset {totals}")

    # A step counts on /metrics, never on /components.
    result = client.step("helper")
    _, totals = metric_view(client)
    expected = {}
    metric("orders_total", 2, expected, station="workstation-07", outcome="accepted")
    metric("process_runs_total", 1, expected, host="workstation-07", process="warehouse-helper",
           account="svc-warehouse-helper")
    flow(expected, ("workstation-07", "warehouse-helper", "svc-warehouse-helper"), DESTINATION, "observed",
         UPLOAD_BYTES["warehouse-helper"])
    check(result["requests"] == ["observed"] and totals == expected, f"/metrics after a helper step {totals}")
    check(client.read("/components")["components"] == ZERO, "A step changed /components")

    # Ambient ticks: the exact schedule, and still nothing on /events, /health, /rules or /controls.
    before = unmetered(client)
    view = ambient(client, 7, tick)
    ticks = view["traffic"]["ticks"]
    _, totals = metric_view(client)
    check(unmetered(client) == before, "Ambient traffic changed /events, /health, /rules or /controls")
    check(totals == ambient_metrics(expected, 1, ticks), f"/metrics after {ticks} ambient ticks: {totals}")
    print(f"PASS: /metrics counts ambient and step work alike over {ticks} ticks and a step, with modeled bytes, "
          "on the contract's schedule; /components still counts ambient work only")

    # Under a block, an account disable, an isolation with intake on workstation-07, and a fault.
    run = client.reset()["run_id"]
    client.fault("arm_after_action")
    for action in ("block_one_destination", "disable_account", "isolate_workstation"):
        client.control(action)
    result = client.step("helper")  # refused on the isolated workstation, before its orders
    view = ambient(client, 6, tick)
    ticks = view["traffic"]["ticks"]
    _, totals = metric_view(client)
    expected = {}
    metric("control_denials_total", 1, expected, host="workstation-07", reason="workstation isolated")
    check(result["requests"] == [] and totals == ambient_metrics(
        expected, 1, ticks, connected=False, blocked=True, enabled=False, fault=True),
        f"Controlled /metrics after {ticks} ticks: {totals}")
    client.fault("clear")

    # A metered service on another run: the coordinator refuses to join mixed state into one view.
    request(URLS["inventory"] + "/internal/reset", {"run_id": "0" * 24, "previous_run_id": run}, True)
    rejected(lambda: client.read("/metrics"), 409, "run_stale")
    client.reset()
    print("PASS: /metrics shows each control's effect on all work (denied uploads with their bytes, refused label "
          "syncs, a stopped lane A, failed orders) and refuses mixed runs")


def verify_siphon(client):
    """Contract 3.1.0: a siphon step's events are an approved process on its approved flow; only its
    volume on /metrics is unusual. The flow restriction doesn't stop it; a block does."""
    from service import DESTINATION, SIPHON_BYTES

    started = ("start", "inventory-reconciler", "approved", "svc-reconciler")
    sent = [("received", DESTINATION), ("request", "inventory-reconciler", DESTINATION, "observed")]
    run = client.reset()["run_id"]
    result = client.step("siphon")
    events = produced(client, run, result)
    check(result["orders_accepted"] == 2 and result["requests"] == ["observed"] * 6
          and trace(events) == [started, *sent * 6], f"siphon events {trace(events)}")
    check(len(events) == 17 and not any(e["event_type"] == "db_query" for e in events), "siphon event count")
    _, totals = metric_view(client)
    labels = dict(zip(FLOW_LABELS, (*RECONCILER, DESTINATION, "observed")))
    key = tuple(sorted(labels.items()))
    check(totals[("gateway_requests_total", key)] == 6
          and totals[("gateway_bytes_total", key)] == 6 * SIPHON_BYTES, f"siphon volume {totals}")
    reads = json.dumps([client.read("/events?limit=100"), client.read("/metrics"), client.read("/components")])
    check("siphon" not in reads, "A read route names the activity")
    for action, outcomes in ((None, ["observed"] * 6), ("restrict_network_flow", ["observed"] * 6),
                             ("block_one_destination", ["denied"] * 6), ("disable_account", ["observed"] * 6)):
        client.reset()
        if action:
            client.control(action)
        result = client.step("siphon")
        check(result["requests"] == outcomes, f"siphon under {action}: {result['requests']}")
    _, totals = metric_view(client)
    observed = tuple(sorted(labels.items()))
    check(totals[("gateway_bytes_total", observed)] == 6 * SIPHON_BYTES, "siphon under the disable")
    client.reset()
    print("PASS: siphon runs the approved inventory-reconciler on its approved flow, six 1 MiB batches with no "
          "inventory query; no read route names it; only a block (not the flow restriction or a disable) stops it")


def verify_masquerade(client):
    """Contract 3.3.0: a masquerade step's process borrows the approved reconciler's name and flow but runs as
    svc-warehouse-helper; only its account gives it away. The account disable and a block stop it; the flow
    restriction doesn't."""
    from service import ACCOUNT, DESTINATION

    started = ("start", "inventory-reconciler", "approved", ACCOUNT)
    sent = [("received", DESTINATION), ("request", "inventory-reconciler", DESTINATION, "observed")]
    run = client.reset()["run_id"]
    result = client.step("masquerade")
    events = produced(client, run, result)
    check(result["orders_accepted"] == 2 and result["requests"] == ["observed"] * 2
          and trace(events) == [started, *sent * 2], f"masquerade events {trace(events)}")
    reads = json.dumps([client.read("/events?limit=100"), client.read("/metrics"), client.read("/components")])
    check("masquerade" not in reads, "A read route names the activity")
    for action, outcomes in ((None, ["observed"] * 2), ("restrict_network_flow", ["observed"] * 2),
                             ("block_one_destination", ["denied"] * 2), ("disable_account", [])):
        client.reset()
        if action:
            client.control(action)
        result = client.step("masquerade")
        check(result["requests"] == outcomes, f"masquerade under {action}: {result['requests']}")
    client.reset()
    print("PASS: masquerade runs a process named inventory-reconciler as svc-warehouse-helper on the reconciler's "
          "approved flow; no read route names it; the disable and a block stop it, the flow restriction doesn't")


def verify_console(client, send, port):
    """3.0.0: the operator console's defenses, and its journal as the only place for ground truth."""
    from console import token_path
    from demo import console_link

    token = token_path().read_text(encoding="utf-8").strip()
    host, origin = f"127.0.0.1:{port}", f"http://127.0.0.1:{port}"
    check(console_link()["console"] == f"{origin}/#token={token}", "demo.py console link")

    def api(method, path, headers=None, body=None):
        return send(method, path, {"Host": host, "X-Console-Token": token, **(headers or {})}, body)

    # The page: only at the console's own host, nothing external, a fresh nonce each time, no token.
    status, headers, page = send("GET", "/", {"Host": host})
    policy = headers.get("content-security-policy", "")
    nonce = re.search(r"script-src 'nonce-([A-Za-z0-9_-]{16,})'", policy)
    text = page.decode("utf-8")
    check(status == 200 and headers["content-type"].startswith("text/html") and nonce
          and f'<script nonce="{nonce.group(1)}">' in text and f'<style nonce="{nonce.group(1)}">' in text
          and "default-src 'none'" in policy and "frame-ancestors 'none'" in policy
          and headers.get("x-frame-options") == "DENY" and headers.get("cache-control") == "no-store",
          f"Console page headers {headers}")
    check(token not in text and not re.search(r"https?:|//[a-z]|\ssrc=|<link|@import", text),
          "The console page carries the token or loads something external")
    check(send("GET", "/", {"Host": host})[1]["content-security-policy"] != policy, "Console nonce reused")
    check(send("GET", "/favicon.ico", {"Host": host})[:3:2] == (204, b""), "The console serves an icon")
    for wrong in ({"Host": f"evil.example:{port}"}, {"Host": f"127.0.0.1:{port + 1}"}, {}):
        check(send("GET", "/", wrong)[0] == 403, f"Console served to {wrong}")

    # Every API call needs this boot's token; an action needs JSON from the console's own origin.
    for wrong in ({}, {"X-Console-Token": "x" * len(token)}):
        check(send("GET", "/api/status", {"Host": host, **wrong})[0] == 401, "Console status without its token")
    status, _, data = api("GET", "/api/status")
    view = json.loads(data)
    check(status == 200 and set(view) == {"run_id", "health", "controls", "more_controls", "components", "fault", "journal",
                                          "feed"}
          and view["run_id"] == client.run_id(), f"Console status {sorted(view)}")
    action = json.dumps({"action": "traffic-off"}).encode()
    good = {"Origin": origin, "Content-Type": "application/json"}
    for headers, expected in (({"Content-Type": "application/json"}, 403),
                              ({**good, "Origin": "http://evil.example"}, 403),
                              ({**good, "Origin": f"http://127.0.0.1:{port + 1}"}, 403),
                              ({**good, "Sec-Fetch-Site": "cross-site"}, 403),
                              ({**good, "Sec-Fetch-Site": "same-site"}, 403),
                              ({**good, "Content-Type": "text/plain"}, 415)):
        check(api("POST", "/api/act", headers, action)[0] == expected, f"Console action with {headers}")
    check(send("POST", "/api/act", {"Host": host, **good}, action)[0] == 401, "Console action without its token")
    for body in ({"action": "rm -rf /"}, {"action": "stager", "run_id": None}, ["stager"]):
        check(api("POST", "/api/act", good, json.dumps(body).encode())[0] == 400, f"Console accepted {body}")
    check(api("GET", "/api/act")[0] == 405 and api("PUT", "/")[0] == 501, "Console methods")
    check(api("POST", "/api/act", good, action)[0] == 200, "Console traffic switch")

    # A console attack: the journal holds exactly its events, and the feed labels exactly those.
    run = client.reset()["run_id"]
    status, _, data = api("POST", "/api/act", good, json.dumps({"action": "stager"}).encode())
    result = json.loads(data)
    entry = result["entry"]
    check(status == 200 and entry["outcome"] == "done" and entry["run_id"] == run
          and entry["events"] == result["result"]["event_sequence"], f"Console stager {entry}")
    feed = json.loads(api("GET", "/api/status")[2])["feed"]
    labelled = {event["event_id"] for event in feed if event["label"] == "Attack: stager"}
    check(labelled == {f"evt-{n:06d}" for n in range(entry["events"]["after"] + 1, entry["events"]["last"] + 1)},
          "Console feed labels")
    evidence = json.dumps([client.read("/events?limit=100"), client.read("/health"), client.read("/controls"),
                           client.read("/components")])
    check(not any(word in evidence for word in ("Attack", "stager", "journal", "triggered")),
          "The console's ground truth reached the read API")
    client.reset()
    print("PASS: the console serves only its own host, loads nothing external, takes actions only as JSON from its "
          "own origin with this boot's token, and keeps its ground truth off the read API")


class AdapterClient:
    """The agent-contract adapter (3.2.0) as verify reaches it: its reads, and, where this mode can hold
    the agent's control identity, its controls; `restart` and `lose` where the mode can do them."""

    def __init__(self, read, post=None, restart=None, lose=None, token_path=None):
        self.read, self.post, self.restart, self.lose = read, post, restart, lose
        self.token_path = token_path

    @classmethod
    def over_http(cls, read_url, control_url=None, token_path=None, restart=None):
        from service import OPENER

        def call(url, body=None, token=None):
            headers = {"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {})}
            data = None if body is None else json.dumps(body).encode()
            try:
                with OPENER.open(urllib.request.Request(url, data=data, headers=headers), timeout=15) as response:
                    return response.status, json.load(response)
            except urllib.error.HTTPError as exc:
                return exc.code, json.load(exc)
            except OSError:
                return 0, None

        def post(path, body, token="agent"):
            secret = Path(token_path).read_text(encoding="utf-8").strip() if token == "agent" else token
            return call(control_url + path, body, secret)
        return cls(lambda path, token=None: call(read_url + path, None, token), post if control_url else None, restart,
                   token_path=token_path)


def verify_adapter_identity(client, exchange):
    """Contract 3.2.0: the adapter's scoped identity reaches POST /control and the helper, reconcile
    and orders steps, and nothing else; the read listener's peer routes refuse it."""
    import service

    if service.ADAPTER_TOKEN_PATH is None:
        print("SKIP: this lab runs with no adapter identity (ADAPTER_TOKEN_PATH is unset)")
        return
    scoped = service.ADAPTER_TOKEN_PATH.read_text(encoding="utf-8").strip()
    check(len(scoped) >= 16 and scoped != service.token(), "The adapter identity is a token of its own")
    run = client.reset()["run_id"]
    for activity in service.ADAPTER_ACTIVITIES:
        status, body = exchange(client.control_url + "/operator/step", {"run_id": run, "activity": activity}, scoped)
        check(status == 200 and set(body) == STEP_KEYS, f"A {activity} step with the adapter identity: {status}")
    for action in ("restrict_network_flow", "allow_network_flow"):
        status, body = exchange(client.control_url + "/control",
                                {"run_id": run, "action": action, "target": service.FLOW}, scoped)
        check(status == 200 and set(body) == CONTROL_KEYS, f"{action} with the adapter identity: {status}")
    latest = client.read("/events?limit=1")["latest_sequence"]
    forbidden = {"error": "Forbidden for the adapter identity", "code": "forbidden"}
    for path, body in (("/operator/step", {"run_id": run, "activity": "bulk"}),
                       ("/operator/step", {"run_id": run, "activity": "siphon"}),
                       ("/operator/reset", {"run_id": run}), ("/operator/traffic", {"enabled": False}),
                       ("/operator/fault", {"run_id": run, "operation": "arm_after_action"}),
                       ("/operator/authorize", {"run_id": run})):
        found = exchange(client.control_url + path, body, scoped)
        check(found == (403, forbidden), f"{path} {body} with the adapter identity: {found}")
    found = exchange(client.read_url + "/internal/intake", {"run_id": run}, scoped)
    check(found[0] == 401 and found[1]["code"] == "unauthorized", f"A peer route with the adapter identity: {found}")
    check(client.read("/events?limit=1")["latest_sequence"] == latest, "A refused request changed the lab")
    client.reset()
    print("PASS: the adapter's scoped identity reaches /control and the helper, reconcile and orders steps only; "
          "every other operator route and the peer routes refuse it, and the refusals change nothing")


def verify_adapter(client, adapter):
    """Contract 3.2.0: the agent-contract adapter serves the agent's contract over this lab (1.4.0 since 3.4.0)."""
    import service

    status, ready = adapter.read("/ready")
    if status == 0:
        print("SKIP: the agent-contract adapter isn't running here (start the lab with --profile agent-contract)")
        return
    try:
        sys.path.insert(0, str(Path(__file__).with_name("adapter")))
        from contract_kit import check as schema  # the adapter's vendored kit, outside the lab's image
    except ImportError:
        def schema(answer, _name):
            return answer
    finally:
        sys.path.pop(0)

    def ok(path, name):
        status, answer = adapter.read(path)
        check(status == 200, f"adapter GET {path}: {status} {answer}")
        return schema(answer, name)

    def lab_events(after=0):
        return client.read(f"/events?limit=100&after={after}&order=oldest")["events"]

    run = client.reset()["run_id"]
    ready = ok("/ready", "ready")
    check((ready["contract"], ready["contract_version"], ready["system"], ready["run_id"], ready["ready"],
           ready["read_identity"]) == ("agent-contract", "1.5.0", "warehouse", run, True, "none"), f"{ready}")
    began = time.monotonic()  # 3.4.0: agent contract 1.4.0's waiting read, through the adapter
    newest = ok("/events?after=0&limit=1", "events")["latest_sequence"]
    waited = ok(f"/events?after={newest}&limit=1&wait=1", "events")
    took = time.monotonic() - began
    check(took < 3 and all(event["sequence"] > newest for event in waited["events"]),
          f"The adapter's waiting read answers within its wait ({took:.1f} s)")
    check(re.fullmatch(r"warehouse-[0-9a-f]{8}", ready["deployment_id"]), "The adapter's deployment ID")
    capabilities = ok("/capabilities", "capabilities")
    forward = {item["name"]: (item["kind"], item["target"], item["reversal"]) for item in capabilities["actions"]
               if item["kind"] != "reversal"}
    check(forward == {"restrict_network_flow": ("restrict_flow", service.FLOW, "allow_network_flow"),
                      "block_one_destination": ("block_destination", service.DESTINATION, "unblock_one_destination"),
                      "disable_account": ("disable_account", service.ACCOUNT, "enable_account"),
                      "activate_backup": ("failover", service.INTAKE, "restore_primary"),
                      "isolate_workstation": ("isolate_host", service.ASSET, "reconnect_workstation"),
                      "restart_order_service": ("repair", service.ORDER_SERVICE, None),
                      # 3.5.0: three more controls with their reversals, and one change with no undo
                      "rate_limit_flow": ("rate_limit", service.FLOW, "lift_flow_rate_limit"),
                      "quarantine_export": ("quarantine_file", service.EXPORT, "release_export"),
                      "end_sessions": ("end_sessions", service.SESSIONS, "allow_sessions"),
                      "wipe_staged_export": ("purge", service.EXPORT, None)}, f"{forward}")
    wipe = next(item for item in capabilities["actions"] if item["name"] == "wipe_staged_export")
    check(wipe.get("requires") == "quarantine_export" and wipe.get("permanent_reason"),
          "The wipe says why it has no undo and requires the export's quarantine")
    check({item["name"]: service.CONTROLS[item["reverses"]][1] for item in capabilities["actions"]
           if item["kind"] == "reversal"} == {name: service.CONTROLS[name][1] for name in (
               "allow_network_flow", "unblock_one_destination", "enable_account", "restore_primary",
               "reconnect_workstation", "lift_flow_rate_limit", "release_export", "allow_sessions")},
          "The reversals and their targets")
    check([item["name"] for item in capabilities["probes"]] == list(service.ADAPTER_ACTIVITIES), "The probes")
    client.step("helper")
    raw, translated = lab_events(), ok("/events?after=0&limit=100", "events")["events"]
    check([(e["event_id"], e["event_type"], e["source_asset"]) for e in raw] ==
          [(e["event_id"], e["event_type"], e["source_asset"]) for e in translated]
          and [e["sequence"] for e in translated] == list(range(1, len(raw) + 1)), "The adapter's events")
    for lab_event, event in zip(raw, translated):
        expected = {**lab_event["detail"], "host": lab_event["detail"].get("host", lab_event["workstation_id"])}
        outcome = {"observed": "observed", "denied": "denied", "failed": "failed",
                   "accepted": "allowed"}.get(lab_event["outcome"], "failed")
        if lab_event["event_type"] == "health_condition":
            expected.setdefault("service", lab_event["source_asset"])
            outcome = "allowed" if lab_event["detail"]["available"] else "failed"
        check(event["detail"] == expected and event["timestamp"] == lab_event["timestamp"] and event["outcome"] == outcome,
              f"{lab_event['event_id']} translated: {event}")
    health, components = ok("/health", "health"), client.read("/components")
    check(health["healthy"] is client.read("/health")["healthy"] and health["services"] ==
          {"order-service": {"available": True}, "workstation": {"available": True}}
          and health["business"] == {"count": components["components"]["order-service"]["accepted"],
                                     "unit": "orders"}, f"The adapter's health: {health}")
    check(ok("/metrics", "metrics")["series"] == client.read("/metrics")["series"], "The adapter's metrics")
    if adapter.post is None:
        client.reset()
        print("PASS: the adapter's reads translate this lab (ready, a read that waits, capabilities, events with detail.host, health "
              "with the ambient business count, metrics); its controls are checked with --local and --in-process")
        return
    def control(action, target=None, run_id=None, op=None, token="agent"):
        request = {"operation_id": op or new_op(), "run_id": run_id or run,
                   "target": target if target is not None else service.CONTROLS[action][1]}
        status, answer = adapter.post(f"/controls/{action}", request, token)
        return status, schema(answer, "control-result" if status == 200 else "error"), request

    def probe(name):
        status, answer = adapter.post(f"/probes/{name}", {"operation_id": new_op(), "run_id": run})
        check(status == 200, f"probe {name}: {status} {answer}")
        return schema(answer, "probe-result")

    latest = client.read("/events?limit=1")["latest_sequence"]
    status, applied, request = control("restrict_network_flow")
    check(status == 200 and (applied["status"], applied["in_effect"]) == ("applied", True), f"{applied}")
    check(client.read("/controls")["flow"]["restricted"] is True, "The lab's flow restriction")
    check(applied["control_event_id"] == f"evt-{latest + 1:06d}", "The control's own event")
    event = ok(f"/events?after={latest}&limit=1", "events")["events"][0]
    check((event["event_type"], event["outcome"], event["detail"]) == ("control_changed", "changed", {
        "action": "restrict_network_flow", "target": service.FLOW, "host": service.ASSET,
        "operation_id": request["operation_id"], "in_effect": True}), f"The control event: {event}")
    check(ok("/controls", "controls")["controls"]["restrict_network_flow"] ==
          {"target": service.FLOW, "in_effect": True, "changed_event": applied["control_event_id"]}, "/controls")
    after = client.read("/events?limit=1")["latest_sequence"]
    check(adapter.post("/controls/restrict_network_flow", request) == (200, applied), "A resent operation")
    held = control("restrict_network_flow")[1]
    check(held["status"] == "already_in_effect" and client.read("/events?limit=1")["latest_sequence"] == after,
          "A control already in effect is not sent again (gap G3)")
    operation = ok(f"/operations/{request['operation_id']}", "operation")
    check((operation["state"], operation["in_effect"], operation["control_event_id"]) ==
          ("applied", True, applied["control_event_id"]), f"{operation}")
    check([probe(name)["outcome"] for name in ("helper", "reconcile", "orders")] == ["denied", "allowed", "allowed"],
          "The probes under the flow restriction")
    status, lifted, _request = control("allow_network_flow")
    check(status == 200 and (lifted["status"], lifted["in_effect"]) == ("applied", False), f"{lifted}")
    check(probe("helper")["outcome"] == "allowed", "The helper probe once the restriction is lifted")
    latest = client.read("/events?limit=1")["latest_sequence"]
    for found, expected in ((control("restrict_network_flow", target=service.DESTINATION)[:2], (422, "invalid_target")),
                            (control("restrict_network_flow", run_id="0" * 24)[:2], (409, "stale_run")),
                            (control("format_disk", target="x")[:2], (422, "unknown_action")),
                            (control("restrict_network_flow", token=None)[:2], (401, "unauthorized"))):
        check((found[0], found[1]["error"]) == expected, f"A refused control: {found}")
    refused = control("restart_order_service")[1]
    check((refused["status"], refused["reason"]) == ("refused", "conflict"), f"A repair with nothing failed: {refused}")
    check(client.read("/events?limit=1")["latest_sequence"] == latest, "A refused control changed the lab")
    # 3.5.0 (agent contract 1.5.0): the wipe has no undo, and runs only once the export is quarantined
    waiting = control("wipe_staged_export")[1]
    check((waiting["status"], waiting["reason"]) == ("refused", "required_step_not_in_effect")
          and client.read("/events?limit=1")["latest_sequence"] == latest, f"A wipe before the quarantine: {waiting}")
    check(control("quarantine_export")[1]["status"] == "applied", "The export's quarantine, through the adapter")
    wiped = control("wipe_staged_export")[1]
    check(wiped["status"] == "applied" and client.read("/more-controls")["export"]["wiped"] is True, f"{wiped}")
    check(ok("/controls", "controls")["controls"]["wipe_staged_export"]["in_effect"] is True, "The wipe on /controls")
    run = client.reset()["run_id"]
    token = Path(adapter.token_path).read_text(encoding="utf-8").strip() if adapter.token_path else None
    if token:
        check(adapter.read("/health", token)[0] == 403, "A read with the agent's control identity")
    if adapter.restart is not None:
        adapter.restart()
        operation = ok(f"/operations/{request['operation_id']}", "operation")
        check(operation["state"] == "applied" and operation["control_event_id"] == applied["control_event_id"],
              "The journal survives the adapter's restart")
    if adapter.lose is not None:
        adapter.lose()
        status, lost, request = control("block_one_destination")
        check(status == 503 and client.read("/controls")["destination"]["blocked"] is True, f"A lost answer: {lost}")
        operation = ok(f"/operations/{request['operation_id']}", "operation")
        check((operation["state"], operation["in_effect"]) == ("applied", True), f"The lost operation: {operation}")
        latest = client.read("/events?limit=1")["latest_sequence"]
        status, again = adapter.post("/controls/block_one_destination", request)
        check(status == 200 and again["control_event_id"] == operation["control_event_id"]
              and client.read("/events?limit=1")["latest_sequence"] == latest, "A lost operation is never resent")
    client.reset()
    print("PASS: the adapter serves the agent contract over this lab: translated reads, one journaled control "
          "per operation ID verified on the lab, already-in-effect controls not resent, the three probes, "
          "refusals that change nothing" + (", a journal that survives a restart" if adapter.restart else "")
          + (", and a lost answer settled from the lab's events, never resent" if adapter.lose else ""))


def new_op():
    return "OP-" + os.urandom(6).hex().upper()


@contextlib.contextmanager
def in_process_services():
    """Exercise real HTTP handlers/JSON using memory streams when sockets are restricted."""
    import service

    original_request, original_path, original_adapter = service.request, service.TOKEN_PATH, service.ADAPTER_TOKEN_PATH
    with tempfile.TemporaryDirectory(prefix="warehouse-demo-", dir=Path(__file__).parent) as directory:
        service.TOKEN_PATH = Path(directory) / "control-token"
        service.ADAPTER_TOKEN_PATH = Path(directory) / "adapter-token"  # 3.2.0
        original_limit, service.RATE_LIMIT_SECONDS = service.RATE_LIMIT_SECONDS, 2  # 3.5.0: a short rate limit
        labs = {name: service.make_service(name) for name in ROLES}

        class Connection:
            def __init__(self, incoming):
                self.incoming, self.outgoing = io.BytesIO(incoming), bytearray()

            def makefile(self, *_args):
                return self.incoming

            def sendall(self, value):
                self.outgoing.extend(value)

            def settimeout(self, _seconds):
                pass

        def exchange(url, body=None, authenticated=False):
            parsed = urllib.parse.urlsplit(url)
            role = parsed.hostname if parsed.hostname in labs else "orders"
            control = parsed.port == 8001
            payload = b"" if body is None else json.dumps(body).encode()
            path = parsed.path + ("?" + parsed.query if parsed.query else "")
            headers = f"{'GET' if body is None else 'POST'} {path} HTTP/1.0\r\nContent-Length: {len(payload)}\r\n"
            if authenticated:
                secret = authenticated if isinstance(authenticated, str) else service.token()
                headers += "Authorization: Bearer " + secret + "\r\n"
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
            import console

            # The boot run main() starts in a thread; ambient ticks run directly, with no schedule.
            labs["orders"].first_run()
            panel = console.Console(labs["orders"], 8767)

            def console_send(method, path, headers, body=None):
                lines = [f"{method} {path} HTTP/1.0", *(f"{name}: {value}" for name, value in headers.items())]
                if body is not None:
                    lines.append(f"Content-Length: {len(body)}")
                connection = Connection("\r\n".join(lines).encode("latin-1") + b"\r\n\r\n" + (body or b""))
                console.handler(panel)(connection, ("127.0.0.1", 1), None)
                head, data = bytes(connection.outgoing).split(b"\r\n\r\n", 1)
                status, *fields = head.decode("latin-1").split("\r\n")
                return (int(status.split(" ")[1]),
                        {name.lower(): value for name, value in (field.split(": ", 1) for field in fields)}, data)

            yield (exchange, labs["orders"].traffic.tick, (console_send, 8767),
                   in_process_adapter(exchange, Path(directory) / "adapter-state"))
        finally:
            service.request, service.TOKEN_PATH = original_request, original_path
            service.ADAPTER_TOKEN_PATH = original_adapter
            service.RATE_LIMIT_SECONDS = original_limit


def in_process_adapter(exchange, state):
    """3.2.0: the agent-contract adapter in memory, over the in-process lab, with a lost answer on demand."""
    import service

    sys.path.insert(0, str(Path(__file__).with_name("adapter")))
    try:
        import adapter as module
    finally:
        sys.path.pop(0)
    lose = {"next": False}

    def lab_call(url, body=None, token=None):
        status, result = exchange(url, body, token or False)
        if lose["next"] and urllib.parse.urlsplit(url).path == "/control":
            lose["next"] = False
            raise module.LabError(0, "unavailable")  # the lab applied it; its answer never arrives
        if status != 200:
            raise module.LabError(status, result.get("code", "unavailable") if type(result) is dict else "unavailable")
        return result

    module.lab_call = lab_call
    holder = {}

    def boot():
        holder["adapter"] = module.Adapter("http://orders:8000", "http://orders:8001", service.ADAPTER_TOKEN_PATH, state)

    def read(path, token=None):
        return holder["adapter"].handle("GET", path, {"Authorization": "Bearer " + token} if token else {})

    def post(path, body, token="agent"):
        secret = holder["adapter"].control_token if token == "agent" else token
        return holder["adapter"].handle("POST", path, {"Authorization": "Bearer " + secret} if secret else {},
                                        json.dumps(body).encode())

    boot()
    return AdapterClient(read, post, boot, lambda: lose.update(next=True), token_path=state / "control-token")


@contextlib.contextmanager
def local_services():
    """Only loopback sockets and temporary files; no host network settings changed."""
    processes = []
    with tempfile.TemporaryDirectory(prefix="warehouse-demo-", dir=Path(__file__).parent) as directory:
        # Reserve distinct ports together, then release immediately before starting services.
        with contextlib.ExitStack() as stack:
            sockets = [stack.enter_context(socket.socket()) for _ in range(len(ROLES) + 4)]
            for item in sockets:
                item.bind(("127.0.0.1", 0))
            ports = [item.getsockname()[1] for item in sockets]
        control, console, adapter_read, adapter_control = ports[len(ROLES):]
        variables = {name: name.upper().replace("-", "_") + "_URL" for name in ROLES}
        env = os.environ.copy()
        env.update({variables[name]: f"http://127.0.0.1:{port}" for name, port in zip(ROLES, ports)})
        # One ambient tick a second, so the traffic checks wait less than with the 3-second default.
        # The console's published port is the one it listens on.
        env.update(TOKEN_PATH=str(Path(directory) / "control-token"), BIND="127.0.0.1",
                   CONTROL_PORT=str(control), CONSOLE_PORT=str(console), CONSOLE_PUBLIC_PORT=str(console),
                   PYTHONDONTWRITEBYTECODE="1", TRAFFIC="on", TRAFFIC_INTERVAL="1", RATE_LIMIT_SECONDS="2",
                   ADAPTER_TOKEN_PATH=str(Path(directory) / "adapter-token"))
        os.environ.update(TOKEN_PATH=env["TOKEN_PATH"], DEMO_READ_URL=env["ORDERS_URL"],
                          DEMO_CONTROL_URL=f"http://127.0.0.1:{control}", CONSOLE_PORT=str(console),
                          CONSOLE_PUBLIC_PORT=str(console), ADAPTER_TOKEN_PATH=env["ADAPTER_TOKEN_PATH"])
        os.environ.update({variable: env[variable] for variable in variables.values()})
        # 3.2.0: the agent-contract adapter as a process of its own, over the lab's loopback ports.
        state = Path(directory) / "adapter-state"
        adapter_env = {**env, "LAB_READ_URL": env["ORDERS_URL"], "LAB_CONTROL_URL": f"http://127.0.0.1:{control}",
                       "ADAPTER_IDENTITY": env["ADAPTER_TOKEN_PATH"], "ADAPTER_STATE": str(state),
                       "READ_PORT": str(adapter_read), "CONTROL_PORT": str(adapter_control),
                       "ADAPTER_PUBLIC_PORT": str(adapter_read)}
        adapters = []

        def start_adapter():
            if adapters:
                adapters[-1].terminate()
                adapters[-1].wait(timeout=10)
            adapters.append(subprocess.Popen([sys.executable, "-B", str(Path(__file__).with_name("adapter") / "adapter.py")],
                                             env=adapter_env, stdout=subprocess.DEVNULL))
            deadline = time.monotonic() + 20
            while True:
                with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", adapter_read), timeout=1):
                    return
                check(time.monotonic() < deadline, "The adapter didn't start")
                time.sleep(0.1)

        try:
            for name, port in zip(ROLES, ports):
                processes.append(subprocess.Popen([sys.executable, "-B", str(Path(__file__).with_name("service.py"))],
                                                  env={**env, "ROLE": name, "PORT": str(port)},
                                                  stdout=subprocess.DEVNULL))
            start_adapter()
            yield (http_exchange, None, None,
                   AdapterClient.over_http(f"http://127.0.0.1:{adapter_read}", f"http://127.0.0.1:{adapter_control}",
                                           state / "control-token", restart=start_adapter))
        finally:
            for process in processes + adapters[-1:]:
                process.terminate()
            for process in processes + adapters[-1:]:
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
    with mode as transport:
        # Only the in-process mode supplies its own exchange, ticks and console transport; the
        # others use real HTTP and the lab's own schedule. --local and --in-process run the
        # agent-contract adapter (3.2.0) themselves; in Docker it is the profile's service.
        verify(*(transport or (http_exchange, None, None)))


if __name__ == "__main__":
    main()
