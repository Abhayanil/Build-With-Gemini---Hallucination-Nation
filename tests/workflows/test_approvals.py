"""Sign-off: a plan that needs it runs only after the user's yes and an approver's decision.

There is no sign-in, so the identities here are placeholders. These tests pin down what
the code does enforce (the order of events, the roles, one decision per plan) and that
approving is not reachable over HTTP.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from workflow_rig import KNOWLEDGE, Rig

from voice_agent.config import Settings
from voice_agent.ticketing import SqliteTicketStore
from voice_agent.workflows import build_plan_engine, build_workflow_router
from voice_agent.workflows.approvals import run as approvals_cli
from voice_agent.workflows.backends import OUTBOX, RMAS
from voice_agent.workflows.engine import DECISIONS, ApprovalError
from voice_agent.workflows.roles import (
    DEMO_APPROVER,
    Actor,
    approval_reason,
    demo_requester,
    may_approve,
)

REFUND = {"serial": "P12-700118", "reason": "unwanted", "sealed_box": False}
DOA = {"serial": "P12-700118", "reason": "doa", "box_and_accessories_kept": True}
FREE_VISIT = {"serial": "P12-483915", "fault_code": "E-204", "symptom": "battery overheating"}


@pytest.fixture
def rig() -> Rig:
    return Rig()


def waiting(rig: Rig) -> str:
    """A refund the user has said yes to, now waiting for an approver."""
    plan_id = rig.ready("rma", REFUND)["plan_id"]
    outcome = rig.engine.execute(plan_id, confirmation="yes, go ahead")
    assert outcome["status"] == "pending_approval"
    return plan_id


def nothing_written(rig: Rig) -> bool:
    return rig.tickets.list_tickets() == [] and rig.count(RMAS) == rig.count(OUTBOX) == 0


# -- which plans need sign-off ---------------------------------------------------------


@pytest.mark.parametrize(
    ("workflow", "slots", "role", "needed"),
    [
        ("rma", {"_decision": "refund"}, "field_engineer", True),
        ("rma", {"_decision": "refund"}, "support_agent", True),
        ("rma", {"_decision": "refund"}, "dispatcher", True),
        ("rma", {"_decision": "refund"}, "supervisor", False),
        ("rma", {"_decision": "replace"}, "field_engineer", False),
        ("consumables_reorder", {"_total_inr": 20_001}, "field_engineer", True),
        ("consumables_reorder", {"_total_inr": 20_000}, "field_engineer", False),
        ("consumables_reorder", {"_total_inr": 90_000}, "support_agent", False),
        ("consumables_reorder", {"_total_inr": 90_000}, "dispatcher", False),
        ("fault_to_visit", {"_chargeable_inr": 50_000}, "field_engineer", False),
    ],
)
def test_the_role_table(workflow: str, slots: dict[str, Any], role: str, needed: bool) -> None:
    reason = approval_reason(workflow, slots, Actor(id="x", role=role))

    assert (reason is not None) is needed


def test_an_unknown_role_is_an_error_not_a_default() -> None:
    with pytest.raises(ValueError, match="unknown role"):
        Actor(id="x", role="admin")


def test_only_a_supervisor_other_than_the_requester_may_decide() -> None:
    assert may_approve(DEMO_APPROVER, "demo-user") is None
    assert "only a supervisor" in may_approve(Actor(id="d", role="dispatcher"), "demo-user")
    assert "cannot be approved by the person" in may_approve(DEMO_APPROVER, "demo-supervisor")


def test_the_demo_identities_are_marked_as_not_verified() -> None:
    assert demo_requester().as_record() == {
        "id": "demo-user",
        "role": "field_engineer",
        "verified": False,
    }
    assert DEMO_APPROVER.verified is False


# -- the state machine -----------------------------------------------------------------


def test_the_user_hears_that_approval_is_needed_before_saying_yes(rig: Rig) -> None:
    view = rig.ready("rma", REFUND)

    assert view["approval"] == {
        "required": True,
        "reason": "a refund needs supervisor approval",
        "approver_role": "supervisor",
    }
    assert view["card"]["approval"] == view["approval"]
    assert view["readback"].endswith("This needs supervisor approval first.")
    assert view["card"]["readback"] == view["readback"]
    assert rig.engine.get(view["plan_id"])["actor"]["id"] == "demo-user"


def test_after_the_yes_the_plan_waits_and_nothing_is_written(rig: Rig) -> None:
    plan_id = rig.ready("rma", REFUND)["plan_id"]

    outcome = rig.engine.execute(plan_id, confirmation="haan, kar do")

    assert outcome == {
        "plan_id": plan_id,
        "status": "pending_approval",
        "results": [],
        "say": (
            "This needs supervisor approval, so nothing has been done yet. I have sent it "
            f"for approval; the reference is {plan_id}."
        ),
    }
    assert nothing_written(rig)
    assert rig.events(plan_id) == ["proposed", "confirmed", "approval_requested"]
    assert rig.engine.status(plan_id)["status"] == "pending_approval"
    (listed,) = rig.engine.pending_approvals()
    assert listed["plan_id"] == plan_id and listed["reason"] == "a refund needs supervisor approval"
    assert listed["requested_by"]["verified"] is False


def test_executing_a_waiting_plan_again_never_runs_it(rig: Rig) -> None:
    plan_id = waiting(rig)

    for _ in range(3):
        assert rig.engine.execute(plan_id, confirmation="yes")["status"] == "pending_approval"

    assert nothing_written(rig) and rig.events(plan_id).count("confirmed") == 1


def test_a_waiting_plan_cannot_be_changed(rig: Rig) -> None:
    plan_id = waiting(rig)
    before = rig.engine.get(plan_id)["hash"]

    other = rig.engine.propose("rma", {**REFUND, "sealed_box": True}, session_id="s1")
    again = rig.engine.propose("rma", {"sealed_box": True}, session_id="s1", plan_id=plan_id)

    # Both start new plans; the one with the approver stays exactly as the user agreed it.
    assert other["plan_id"] != plan_id and again["plan_id"] != plan_id
    stored = rig.engine.get(plan_id)
    assert stored["hash"] == before and stored["slots"]["sealed_box"] is False


def test_approval_runs_the_plan_and_the_audit_log_names_both_people(rig: Rig) -> None:
    plan_id = waiting(rig)

    outcome = rig.engine.approve(plan_id, approver=DEMO_APPROVER, note="customer called twice")

    assert outcome["status"] == "done" and rig.count(RMAS) == 1
    assert rig.engine.pending_approvals() == []
    events = rig.engine.audit.events(plan_id)
    names = [event["event"] for event in events]
    assert names[:5] == ["proposed", "confirmed", "approval_requested", "approved", "step_attempt"]
    assert names.index("approved") < names.index("step_done")
    proposed, confirmed, requested, approved = events[:4]
    assert (proposed["actor"], proposed["role"]) == ("demo-user", "field_engineer")
    assert proposed["approval_needed"] == "a refund needs supervisor approval"
    assert confirmed["confirm_utterance"] == "yes, go ahead"
    assert requested["request_hash"] == approved["request_hash"] == proposed["request_hash"]
    assert (approved["actor"], approved["role"]) == ("demo-supervisor", "supervisor")
    assert approved["identity_verified"] is False and approved["detail"] == "customer called twice"
    assert rig.engine.audit.verify(plan_id)
    stored = rig.engine.get(plan_id)["approval"]
    assert stored["state"] == "approved" and stored["decided_by"]["id"] == "demo-supervisor"


def test_a_decline_ends_the_plan_and_writes_nothing(rig: Rig) -> None:
    plan_id = waiting(rig)

    outcome = rig.engine.decline(plan_id, approver=DEMO_APPROVER, reason="outside policy")

    assert outcome["status"] == "declined" and nothing_written(rig)
    assert outcome["say"] == (
        "The supervisor did not approve this, so nothing was done. Reason: outside policy."
    )
    assert rig.events(plan_id)[-1] == "declined"
    # It stays declined: neither the requester nor an approver can run it now.
    assert rig.engine.execute(plan_id, confirmation="yes")["status"] == "declined"
    with pytest.raises(ApprovalError, match="not waiting for approval"):
        rig.engine.approve(plan_id, approver=DEMO_APPROVER)
    assert nothing_written(rig)


@pytest.mark.parametrize("slots", [REFUND, DOA])
def test_approval_cannot_stand_in_for_the_users_yes(rig: Rig, slots: dict[str, Any]) -> None:
    """A plan that was read back but never confirmed is not waiting for approval."""
    plan_id = rig.ready("rma", slots)["plan_id"]

    with pytest.raises(ApprovalError, match="not waiting for approval"):
        rig.engine.approve(plan_id, approver=DEMO_APPROVER)

    assert nothing_written(rig) and rig.engine.get(plan_id)["status"] == "awaiting_confirmation"
    assert rig.store.get(DECISIONS, plan_id) is None


def test_a_plan_still_collecting_or_refused_or_unknown_cannot_be_approved(rig: Rig) -> None:
    collecting = rig.engine.propose("rma", {"reason": "unwanted"}, session_id="s1")
    refused = rig.engine.propose(
        "rma", {"serial": "P12-483901", "reason": "unwanted"}, session_id="s1"
    )

    for plan_id in (collecting["plan_id"], refused["plan_id"]):
        with pytest.raises(ApprovalError):
            rig.engine.approve(plan_id, approver=DEMO_APPROVER)
    with pytest.raises(LookupError):
        rig.engine.approve("PLN-9999", approver=DEMO_APPROVER)
    assert nothing_written(rig)


@pytest.mark.parametrize(
    "approver",
    [
        Actor(id="demo-user", role="supervisor"),  # the requester, whatever role they claim
        Actor(id="someone", role="dispatcher"),
        Actor(id="someone", role="field_engineer"),
    ],
)
def test_the_wrong_person_cannot_approve_or_decline(rig: Rig, approver: Actor) -> None:
    plan_id = waiting(rig)

    with pytest.raises(PermissionError):
        rig.engine.approve(plan_id, approver=approver)
    with pytest.raises(PermissionError):
        rig.engine.decline(plan_id, approver=approver)

    assert nothing_written(rig) and rig.engine.get(plan_id)["status"] == "pending_approval"
    assert rig.store.get(DECISIONS, plan_id) is None


def test_a_plan_gets_one_decision(rig: Rig) -> None:
    plan_id = waiting(rig)
    first = rig.engine.approve(plan_id, approver=DEMO_APPROVER)

    with pytest.raises(ApprovalError):
        rig.engine.approve(plan_id, approver=DEMO_APPROVER)
    with pytest.raises(ApprovalError):
        rig.engine.decline(plan_id, approver=DEMO_APPROVER)

    assert rig.engine.outcome(rig.engine.get(plan_id)) == first and rig.count(RMAS) == 1
    assert rig.events(plan_id).count("approved") == 1


def test_a_second_approver_cannot_overturn_a_decision_made_elsewhere(rig: Rig) -> None:
    """Two processes deciding at once: the decision document lets exactly one through."""
    plan_id = waiting(rig)
    other = Actor(id="another-supervisor", role="supervisor")
    rig.store.create(DECISIONS, plan_id, {"decision": "declined", "by": other.as_record()})

    with pytest.raises(ApprovalError, match="already has a decision: declined"):
        rig.engine.approve(plan_id, approver=DEMO_APPROVER)

    assert nothing_written(rig)


def test_an_approval_cut_short_can_be_finished_by_the_same_approver(rig: Rig) -> None:
    plan_id = waiting(rig)
    rig.store.create(
        DECISIONS, plan_id, {"decision": "approved", "by": DEMO_APPROVER.as_record()}
    )  # recorded, then the process died before the plan ran

    outcome = rig.engine.approve(plan_id, approver=DEMO_APPROVER)

    assert outcome["status"] == "done" and rig.count(RMAS) == 1


def test_a_supervisors_own_refund_needs_no_second_person() -> None:
    rig = Rig(actor=Actor(id="a-supervisor", role="supervisor"))

    view = rig.ready("rma", REFUND)
    outcome = rig.engine.execute(view["plan_id"], confirmation="yes")

    assert "approval" not in view and "approval" not in view["readback"]
    assert outcome["status"] == "done"
    assert "approval_requested" not in rig.events(view["plan_id"])


def test_plans_that_need_no_sign_off_run_as_before(rig: Rig) -> None:
    outcome = rig.run("fault_to_visit", FREE_VISIT)

    assert outcome["status"] == "done"
    with pytest.raises(ApprovalError):
        rig.engine.approve(outcome["plan_id"], approver=DEMO_APPROVER)


# -- cancelling ------------------------------------------------------------------------


def test_the_requester_can_withdraw_a_waiting_plan_and_then_it_cannot_be_approved(
    rig: Rig,
) -> None:
    plan_id = waiting(rig)

    assert rig.engine.cancel(plan_id, session_id="s1")["status"] == "cancelled"

    with pytest.raises(ApprovalError):
        rig.engine.approve(plan_id, approver=DEMO_APPROVER)
    assert nothing_written(rig) and rig.engine.pending_approvals() == []


def test_a_plan_already_approved_cannot_be_withdrawn(rig: Rig) -> None:
    plan_id = waiting(rig)
    rig.engine.approve(plan_id, approver=DEMO_APPROVER)

    assert rig.engine.cancel(plan_id, session_id="s1")["status"] == "done"


def test_another_sessions_plan_can_be_cancelled_only_by_a_dispatcher_or_supervisor(
    rig: Rig,
) -> None:
    plan_id = rig.ready("rma", DOA)["plan_id"]

    for role in ("field_engineer", "support_agent"):
        with pytest.raises(LookupError):
            rig.engine.cancel(plan_id, session_id="s2", actor=Actor(id="x", role=role))
    assert rig.engine.get(plan_id)["status"] == "awaiting_confirmation"

    result = rig.engine.cancel(plan_id, session_id="s2", actor=Actor(id="d", role="dispatcher"))
    assert result["status"] == "cancelled"
    assert rig.engine.audit.events(plan_id)[-1]["actor"] == "d"


# -- the approver's interface ------------------------------------------------------------


def test_the_command_lists_approves_and_declines_as_the_demo_approver(rig: Rig) -> None:
    first = waiting(rig)

    code, listed = approvals_cli(rig.engine, ["list"])
    assert code == 0 and [item["plan_id"] for item in listed["pending"]] == [first]

    code, outcome = approvals_cli(rig.engine, ["approve", first.lower(), "--note", "ok"])
    assert code == 0 and outcome["status"] == "done"
    assert rig.engine.audit.events(first)[3]["actor"] == "demo-supervisor"

    second = rig.ready(
        "consumables_reorder",
        {"clinic_id": "CLN-002", "items": [{"part_number": "PC-10", "qty": 7}]},
    )["plan_id"]
    rig.engine.execute(second, confirmation="yes")
    code, outcome = approvals_cli(rig.engine, ["decline", second, "--reason", "too many"])
    assert code == 0 and outcome["status"] == "declined" and "too many" in outcome["say"]


def test_the_command_reports_what_it_cannot_do(rig: Rig) -> None:
    unconfirmed = rig.ready("rma", REFUND)["plan_id"]

    assert approvals_cli(rig.engine, ["approve", "PLN-9999"]) == (
        1,
        {"error": "There is no plan PLN-9999."},
    )
    code, result = approvals_cli(rig.engine, ["approve", unconfirmed])
    assert code == 1 and "not waiting for approval" in result["error"]
    assert nothing_written(rig)


def test_approvals_can_be_seen_over_http_but_not_given(rig: Rig) -> None:
    plan_id = waiting(rig)
    app = FastAPI()
    app.include_router(build_workflow_router(rig.engine))

    with TestClient(app) as client:
        shown = client.get("/api/approvals").json()
        attempts = [
            client.request(method, path).status_code
            for method in ("POST", "PUT", "PATCH", "DELETE")
            for path in (
                f"/api/plans/{plan_id}/approve",
                f"/api/plans/{plan_id}/decline",
                f"/api/plans/{plan_id}/execute",
                f"/api/plans/{plan_id}",
                "/api/approvals",
                f"/api/approvals/{plan_id}",
            )
        ]

    assert shown["identity_verified"] is False and "no sign-in" in shown["note"]
    assert shown["approver"] == {"id": "demo-supervisor", "role": "supervisor", "verified": False}
    assert [item["plan_id"] for item in shown["pending"]] == [plan_id]
    assert set(attempts) <= {404, 405}
    assert rig.engine.get(plan_id)["status"] == "pending_approval" and nothing_written(rig)


def test_every_workflow_route_is_read_only(rig: Rig) -> None:
    app = FastAPI()
    app.include_router(build_workflow_router(rig.engine))

    paths = app.openapi()["paths"]

    assert set(paths) == {
        "/api/plans/{plan_id}",
        "/api/audit",
        "/api/status/{ref}",
        "/api/approvals",
        "/api/outbox",
        "/api/workflows",
    }
    assert all(set(methods) == {"get"} for methods in paths.values())


def test_the_workflows_route_describes_steps_and_what_can_be_undone(rig: Rig) -> None:
    app = FastAPI()
    app.include_router(build_workflow_router(rig.engine))

    with TestClient(app) as client:
        flows = {f["workflow"]: f for f in client.get("/api/workflows").json()["workflows"]}

    assert set(flows) == {"fault_to_visit", "rma", "consumables_reorder", "ticket", "fault"}
    assert flows["ticket"]["model_may_start"] is False and flows["rma"]["model_may_start"] is True
    rma = {step["name"]: step for step in flows["rma"]["steps"]}
    assert rma["create_rma"] == {"name": "create_rma", "critical": True, "can_be_undone": True}
    assert rma["schedule_pickup"]["critical"] is False
    assert list(rma)[-1] == "notify_clinic" and rma["notify_clinic"]["can_be_undone"] is False


def test_the_session_role_comes_from_the_settings(tmp_path: Path) -> None:
    def engine_for(**changes: Any) -> Any:
        settings = Settings(
            _env_file=None, data_dir=tmp_path / "data", knowledge_dir=KNOWLEDGE, **changes
        )
        return build_plan_engine(settings, SqliteTicketStore())

    assert engine_for().actor == demo_requester("field_engineer")
    assert engine_for(demo_actor_role="supervisor").actor.role == "supervisor"
    with pytest.raises(ValueError):
        engine_for(demo_actor_role="root")
