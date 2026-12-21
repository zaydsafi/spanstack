# spanstack-workflow: definitions, guards, hooks, audit, store, diagrams.
import pytest
from spanstack_workflow import (
    DefinitionError,
    GuardDeniedError,
    InvalidTransitionError,
    PersistenceError,
    SqliteWorkflowStore,
    State,
    Transition,
    WorkflowDefinition,
    WorkflowInstance,
    define_workflow,
    to_dot,
    to_mermaid,
)


def make_order(**kwargs):
    order = WorkflowDefinition("order", initial="draft", **kwargs)
    order.add_state("draft")
    order.add_state("review")
    order.add_state("paid", final=True)
    order.add_state("cancelled", final=True)
    order.add_transition("submit", "draft", "review")
    order.add_transition(
        "pay",
        "review",
        "paid",
        guard=lambda ctx: ctx.payload.get("amount", 0) > 0 or "amount required",
        after=lambda ctx: ctx.data.update(paid_by=ctx.actor),
    )
    order.add_transition("cancel", ["draft", "review"], "cancelled")
    return order


def test_create_instance_initial_state_and_created_audit():
    instance = make_order().create_instance("o1", data={"total": 42}, actor="ada")
    assert instance.state == "draft"
    assert instance.data == {"total": 42}
    assert not instance.is_final
    assert len(instance.audit) == 1
    entry = instance.audit[0]
    assert (entry.seq, entry.outcome, entry.to_state, entry.actor) == (
        1,
        "created",
        "draft",
        "ada",
    )


def test_apply_transition_updates_state_data_version():
    instance = make_order().create_instance("o1")
    instance.apply("submit", actor="ada")
    entry = instance.apply("pay", actor="ada", amount=42)
    assert instance.state == "paid"
    assert instance.is_final
    assert instance.data["paid_by"] == "ada"
    assert instance.version == 2
    assert entry.outcome == "applied"
    assert (entry.from_state, entry.to_state) == ("review", "paid")
    assert entry.payload == {"amount": 42}
    assert [e.seq for e in instance.audit] == [1, 2, 3]


def test_can_and_available_transitions_respect_guards():
    instance = make_order().create_instance("o1")
    assert instance.available_transition_names() == ["submit", "cancel"]
    instance.apply("submit")
    assert instance.can("pay") is False
    assert instance.can("pay", payload={"amount": 1}) is True
    assert instance.can("nope") is False
    assert instance.can("submit") is False
    assert instance.available_transition_names() == ["cancel"]
    assert instance.available_transition_names(check_guards=False) == ["pay", "cancel"]
    allowed, reason = instance.check("pay")
    assert allowed is False and reason == "amount required"


def test_invalid_transition_raises_and_audits():
    instance = make_order().create_instance("o1")
    with pytest.raises(InvalidTransitionError) as excinfo:
        instance.apply("pay", amount=1)
    assert excinfo.value.from_state == "draft"
    assert set(excinfo.value.available) == {"submit", "cancel"}
    assert instance.state == "draft"
    assert instance.audit[-1].outcome == "invalid"
    with pytest.raises(InvalidTransitionError, match="unknown transition"):
        instance.apply("explode")
    assert instance.version == 0


def test_guard_denied_raises_with_reason_and_audits():
    instance = make_order().create_instance("o1")
    instance.apply("submit")
    with pytest.raises(GuardDeniedError) as excinfo:
        instance.apply("pay", actor="ada")
    assert excinfo.value.reason == "amount required"
    assert instance.state == "review"
    assert instance.audit[-1].outcome == "denied"
    assert instance.audit[-1].message == "amount required"


def test_guard_return_forms():
    def deny_tuple(ctx):
        return False, "tuple says no"

    def deny_raise(ctx):
        raise GuardDeniedError("raised denial")

    workflow = define_workflow(
        "forms",
        states=["a", "b", "c", "d"],
        transitions=[
            Transition("t1", "a", "b", guard=lambda ctx: False),
            Transition("t2", "a", "c", guard=deny_tuple),
            Transition("t3", "a", "d", guard=deny_raise),
        ],
        initial="a",
    )
    instance = workflow.create_instance("i1")
    for name, reason in [("t1", "guard denied"), ("t2", "tuple"), ("t3", "raised")]:
        allowed, message = instance.check(name)
        assert allowed is False and reason in message


def test_multiple_guards_all_must_pass():
    workflow = define_workflow(
        "multi",
        states=["a", "b"],
        transitions=[
            Transition(
                "go",
                "a",
                "b",
                guard=[lambda ctx: True, lambda ctx: ctx.data.get("ok") or "not ok"],
            )
        ],
        initial="a",
    )
    instance = workflow.create_instance("i1")
    assert instance.can("go") is False
    instance.data["ok"] = True
    assert instance.can("go") is True


def test_hook_order_before_exit_entry_after():
    calls = []
    workflow = WorkflowDefinition("hooks", initial="a")
    workflow.add_state("a", on_exit=lambda ctx: calls.append("exit-a"))
    workflow.add_state("b", on_entry=lambda ctx: calls.append("entry-b"))
    workflow.add_transition(
        "go",
        "a",
        "b",
        before=lambda ctx: calls.append("before"),
        after=lambda ctx: calls.append("after"),
    )
    instance = workflow.create_instance("i1", run_entry_hook=False)
    instance.apply("go")
    assert calls == ["before", "exit-a", "entry-b", "after"]


def test_initial_entry_hook_runs_on_create():
    calls = []
    workflow = WorkflowDefinition("entry", initial="a")
    workflow.add_state("a", on_entry=lambda ctx: calls.append(ctx.to_state))
    workflow.add_state("b", final=True)
    workflow.add_transition("go", "a", "b")
    workflow.create_instance("i1")
    assert calls == ["a"]


def test_hook_failure_rolls_back_state_and_data():
    def boom(ctx):
        ctx.data["partial"] = True
        raise RuntimeError("boom")

    workflow = define_workflow(
        "rollback",
        states=["a", "b"],
        transitions=[Transition("go", "a", "b", after=boom)],
        initial="a",
    )
    instance = workflow.create_instance("i1", data={"keep": 1})
    with pytest.raises(RuntimeError, match="boom"):
        instance.apply("go")
    assert instance.state == "a"
    assert instance.data == {"keep": 1}
    assert instance.version == 0
    assert instance.audit[-1].outcome == "failed"
    assert "RuntimeError" in instance.audit[-1].message


def test_self_transition_runs_exit_and_entry():
    calls = []
    workflow = WorkflowDefinition("loop", initial="a")
    workflow.add_state(
        "a",
        on_entry=lambda ctx: calls.append("entry"),
        on_exit=lambda ctx: calls.append("exit"),
    )
    workflow.add_transition("again", "a", "a")
    instance = workflow.create_instance("i1")
    calls.clear()
    instance.apply("again")
    assert calls == ["exit", "entry"]
    assert instance.state == "a"


def test_multi_source_transition():
    instance = make_order().create_instance("o1")
    instance.apply("cancel")
    assert instance.state == "cancelled"
    other = make_order().create_instance("o2")
    other.apply("submit")
    other.apply("cancel")
    assert other.state == "cancelled"
    assert other.definition.get_transition("cancel").from_state == ("draft", "review")


def test_definition_from_objects_and_dicts():
    workflow = define_workflow(
        "dicts",
        states=[State("a", initial=True), State("b", label="Bee", final=True)],
        transitions=[{"name": "go", "source": "a", "target": "b"}],
    )
    assert workflow.initial_state == "a"
    assert workflow.final_states == ("b",)
    assert workflow.get_state("b").display_label == "Bee"
    assert workflow.get_transition("go").to_state == "b"


def test_definition_errors():
    workflow = WorkflowDefinition("bad", initial="ghost")
    workflow.add_state("a")
    with pytest.raises(DefinitionError, match="initial state"):
        workflow.validate()
    with pytest.raises(DefinitionError, match="duplicate state"):
        workflow.add_state("a")
    workflow2 = WorkflowDefinition("bad2")
    workflow2.add_state("a")
    workflow2.add_transition("go", "a", "nowhere")
    with pytest.raises(DefinitionError, match="unknown"):
        workflow2.create_instance("i1")
    workflow3 = WorkflowDefinition("bad3")
    workflow3.add_state("a", initial=True)
    workflow3.add_state("b", initial=True)
    with pytest.raises(DefinitionError, match="multiple initial"):
        workflow3.validate()
    with pytest.raises(DefinitionError, match="no states"):
        WorkflowDefinition("empty").validate()


def test_validate_warnings_unreachable_and_dead_end():
    workflow = define_workflow(
        "warn",
        states=["a", "b", "orphan"],
        transitions=[Transition("go", "a", "b")],
        initial="a",
    )
    issues = workflow.validate()
    assert any("orphan" in issue and "unreachable" in issue for issue in issues)
    assert any("'b'" in issue and "dead end" in issue for issue in issues)


def test_save_callback_on_create_and_apply_only():
    saved = []
    order = make_order(on_save=lambda inst: saved.append((inst.id, inst.state)))
    instance = order.create_instance("o1")
    instance.apply("submit")
    with pytest.raises(GuardDeniedError):
        instance.apply("pay")
    assert saved == [("o1", "draft"), ("o1", "review")]
    assert instance.save() is True
    assert make_order().create_instance("x").save() is False


def test_to_dict_from_dict_round_trip():
    order = make_order()
    instance = order.create_instance("o1", data={"total": 3})
    instance.apply("submit", actor="ada")
    restored = WorkflowInstance.from_dict(order, instance.to_dict())
    assert restored.state == "review"
    assert restored.data == {"total": 3}
    assert restored.version == 1
    assert [e.outcome for e in restored.audit] == ["created", "applied"]
    restored.apply("pay", amount=3)
    assert restored.state == "paid"
    with pytest.raises(PersistenceError, match="belongs to workflow"):
        WorkflowInstance.from_dict(WorkflowDefinition("other", states=["a"]), instance.to_dict())


def test_load_callback_dict_instance_and_missing():
    order = make_order()
    instance = order.create_instance("o1")
    instance.apply("submit")
    storage = {"o1": instance.to_dict()}
    loaded = WorkflowInstance.load(order, "o1", storage.get)
    assert loaded.state == "review"
    same = WorkflowInstance.load(order, "o1", lambda _id: instance)
    assert same is instance
    with pytest.raises(PersistenceError, match="no saved instance"):
        WorkflowInstance.load(order, "ghost", storage.get)


def test_sqlite_store_round_trip_and_autosave(tmp_path):
    order = make_order()
    with SqliteWorkflowStore(tmp_path / "wf.sqlite3") as store:
        instance = order.create_instance("o1", data={"total": 9}, on_save=store.save)
        instance.apply("submit", actor="ada")
        assert store.exists(order, "o1")
        assert store.count("order") == 1
        assert store.list_ids("order") == ["o1"]
        restored = store.load(order, "o1")
        assert restored.state == "review"
        assert restored.data == {"total": 9}
        assert len(restored.audit) == 2
        restored.apply("pay", amount=9)  # on_save re-bound by load
        assert store.load(order, "o1").state == "paid"
        assert store.delete(order, "o1") is True
        assert store.delete(order, "o1") is False
        with pytest.raises(PersistenceError, match="no saved instance"):
            store.load(order, "o1")


def test_sqlite_store_rejects_non_json_data():
    order = make_order()
    store = SqliteWorkflowStore()
    instance = order.create_instance("o1", data={"bad": object()})
    with pytest.raises(PersistenceError, match="not JSON-serializable"):
        store.save(instance)
    store.close()


def test_mermaid_diagram():
    diagram = make_order().to_mermaid()
    assert diagram.startswith("stateDiagram-v2\n")
    assert "[*] --> draft" in diagram
    assert "draft --> review: submit" in diagram
    assert "review --> paid: pay" in diagram
    assert "draft --> cancelled: cancel" in diagram
    assert "review --> cancelled: cancel" in diagram
    assert "paid --> [*]" in diagram
    assert to_mermaid(make_order()) == diagram


def test_dot_diagram_with_labels_and_named_guard():
    def has_amount(ctx):
        return True

    workflow = define_workflow(
        "labelled",
        states=[State("a", label="Start Here"), State("b", final=True)],
        transitions=[Transition("go", "a", "b", guard=has_amount, label="Go!")],
        initial="a",
    )
    dot = workflow.to_dot()
    assert dot.startswith('digraph "labelled" {')
    assert '__start -> "a";' in dot
    assert '"a" [label="Start Here"' in dot
    assert "shape=doublecircle" in dot
    assert '"a" -> "b" [label="Go! [has_amount]"];' in dot
    assert to_dot(workflow) == dot
    mermaid = workflow.to_mermaid()
    assert 'state "Start Here" as a' in mermaid
    assert "a --> b: Go! [has_amount]" in mermaid


def test_generated_instance_id_and_repr():
    instance = make_order().create_instance()
    assert instance.id
    assert "state='draft'" in repr(instance)
