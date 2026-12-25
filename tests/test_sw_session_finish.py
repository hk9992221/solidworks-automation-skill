"""Exercise session ownership, validation and close ordering without starting SOLIDWORKS."""

import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace as Obj

import pytest


def part(path="", dirty=True):
    return Obj(GetType=1, GetTitle=Path(path).name or "零件1", GetPathName=str(path),
               GetSaveFlag=dirty, IsOpenedReadOnly=False, identity=object())


@pytest.fixture
def cad(monkeypatch, sw_connect, tmp_path):
    # Isolate COM and preview imports even when the installed host has pywin32.
    monkeypatch.setitem(sys.modules, "scripts.sw_connect", sw_connect)
    monkeypatch.setitem(sys.modules, "scripts.sw_export", Obj(**{
        f"export_to_{kind}": None for kind in ("dxf", "iges", "pdf", "step", "stl")}))
    monkeypatch.setitem(sys.modules, "scripts.sw_live_preview", Obj(
        _same_document=lambda a, b: a.identity is b.identity, preview_document=lambda *a: None,
        preview_checkpoint=lambda m: None, close_preview_document=lambda m: None))
    events = []
    monkeypatch.setitem(sys.modules, "scripts.sw_part", Obj(
        clear_sketch_selection_cache=lambda m: events.append(("clear", m.GetTitle))))

    def load(name):
        path = Path(__file__).resolve().parents[1] / "scripts" / (name + ".py")
        spec = importlib.util.spec_from_file_location("scripts." + name, path)
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, spec.name, module)
        spec.loader.exec_module(module)
        return module

    quality, api = load("sw_sketch_quality"), load("sw_session")
    model = part()
    docs = [model]
    app = Obj(ActiveDoc=model, GetDocuments=lambda: list(docs), GetProcessID=123,
              ExitApp=lambda: events.append(("exit", 123)))
    meta = dict(process_id=123, started_by_cad_studio=True)
    monkeypatch.setattr(api, "connect_solidworks", lambda **kw: (app, model, meta))
    session = api.SolidWorksSession()
    session._remember(model)
    state = Obj(session=session, app=app, docs=docs, model=model, events=events, meta=meta,
                target=tmp_path / "试件.SLDPRT", api=api, quality=quality)

    def check(m):
        assert m is model
        if not m.ForceRebuild3(False):
            raise RuntimeError("rebuild failed")
        events.append(("quality", m.GetTitle))
        return {"status": "pass"}

    def save(m, file_path=None):
        assert m is model
        events.append(("save", file_path))
        path = Path(file_path or m.GetPathName)
        path.write_bytes(b"verified-test-part")
        m.GetPathName, m.GetTitle, m.GetSaveFlag = str(path), path.name, False
        return True

    def close(title):
        events.append(("close", title))
        docs.remove(next(d for d in docs if d.GetTitle == title))
        app.ActiveDoc = docs[0] if docs else None

    model.ForceRebuild3 = lambda flag: events.append(("rebuild", flag)) or True
    app.CloseDoc = close
    monkeypatch.setattr(quality, "require_model_quality", check, raising=False)
    monkeypatch.setattr(api, "_save_after_audit", save)
    return state


@pytest.mark.parametrize("existing", [False, True])
def test_finish_rebuilds_and_checks_before_saving_then_closes_only_its_part(cad, existing):
    other = part("用户零件.SLDPRT")
    cad.docs.insert(0, other)
    if existing:
        cad.target.write_bytes(b"old")
        cad.model.GetTitle, cad.model.GetPathName = cad.target.name, str(cad.target)
    previous_title = cad.model.GetTitle
    with cad.session as session:
        assert session.finish_part(cad.model, None if existing else cad.target) == str(cad.target)
    assert cad.events == [("rebuild", False), ("quality", previous_title),
                          ("save", None if existing else str(cad.target)),
                          ("clear", cad.target.name), ("close", cad.target.name)]
    assert cad.target.read_bytes() == b"verified-test-part"
    assert cad.docs == [other] and session.model is other and not session._owned_documents


@pytest.mark.parametrize("issue", ["foreign", "wrong_pid", "no_pid", "other_doc", "assembly",
                                  "readonly", "failed_rebuild", "switch_on_rebuild", "path_changed"])
def test_refuses_unsafe_targets_before_saving(cad, issue):
    m = cad.model
    if issue == "foreign":
        cad.session._owned_documents.clear()
    elif issue == "wrong_pid":
        cad.app.GetProcessID = 124
    elif issue == "no_pid":
        cad.meta["process_id"] = None
    elif issue == "other_doc":
        cad.app.ActiveDoc = part()
    elif issue == "assembly":
        m.GetType = 2
    elif issue == "readonly":
        m.IsOpenedReadOnly = True
    elif issue == "failed_rebuild":
        m.ForceRebuild3 = lambda _: False
    elif issue == "switch_on_rebuild":
        m.ForceRebuild3 = lambda _: setattr(cad.app, "ActiveDoc", part()) or True
    elif issue == "path_changed":
        m.ForceRebuild3 = lambda _: setattr(m, "GetPathName", "elsewhere.SLDPRT") or True
    with pytest.raises(RuntimeError), cad.session:
        cad.session.finish_part(m, cad.target)
    assert not cad.target.exists() and cad.docs == [m]
    assert not any(action in {"save", "close", "exit"} for action, _ in cad.events)


@pytest.mark.parametrize("target", [None, "bad.step", "occupied.SLDPRT"])
def test_invalid_save_as_never_overwrites_or_closes(cad, target):
    path = cad.target.with_name(target) if target else None
    if path:
        path.write_bytes(b"existing")
    with pytest.raises(ValueError), cad.session:
        cad.session.finish_part(cad.model, path)
    assert not cad.events and (not path or path.read_bytes() == b"existing")


@pytest.mark.parametrize("method", ["save", "finish_part"])
def test_quality_error_preserves_even_a_previously_saved_clean_part(cad, monkeypatch, method):
    cad.target.write_bytes(b"old")
    cad.model.GetPathName, cad.model.GetSaveFlag = str(cad.target), False

    def reject(m):
        assert m is cad.model
        m.ForceRebuild3(False)
        raise RuntimeError("underdefined")

    monkeypatch.setattr(cad.quality, "require_model_quality", reject, raising=False)
    with pytest.raises(RuntimeError, match="underdefined"), cad.session:
        getattr(cad.session, method)(cad.model)
    assert cad.events == [("rebuild", False)] and cad.target.read_bytes() == b"old"
    assert cad.docs == [cad.model]


@pytest.mark.parametrize("kind,suffix", [(1, ".SLDPRT"), (2, ".SLDASM"), (3, ".SLDDRW")])
def test_session_save_only_audits_parts_and_leaves_all_documents_open(cad, kind, suffix):
    cad.model.GetType = kind
    original_title = cad.model.GetTitle
    path = str(cad.target.with_suffix(suffix))
    assert cad.session.save(file_path=path)
    checks = [("rebuild", False), ("quality", original_title)] if kind == 1 else []
    assert cad.events == checks + [("save", path)]
    assert cad.docs == [cad.model]


def test_file_created_during_quality_audit_is_not_overwritten(cad):
    cad.model.ForceRebuild3 = lambda _: bool(cad.target.write_bytes(b"another user's part"))
    with pytest.raises(RuntimeError), cad.session:
        cad.session.finish_part(cad.model, cad.target)
    assert cad.target.read_bytes() == b"another user's part" and cad.docs == [cad.model]
    assert not any(action in {"save", "close", "exit"} for action, _ in cad.events)


@pytest.mark.parametrize("issue", ["failure", "missing", "empty", "wrong_path", "still_dirty",
                                  "switched", "duplicate_title"])
def test_post_save_evidence_required_before_close(cad, monkeypatch, issue):
    def save(m, file_path=None):
        assert file_path == str(cad.target)
        if issue == "failure":
            return False
        if issue != "missing":
            cad.target.write_bytes(b"" if issue == "empty" else b"data")
        m.GetPathName = "different.SLDPRT" if issue == "wrong_path" else file_path
        m.GetTitle = cad.target.name
        m.GetSaveFlag = issue == "still_dirty"
        if issue == "switched":
            cad.app.ActiveDoc = part()
        if issue == "duplicate_title":
            cad.docs.append(part(cad.target.name))
        return True

    monkeypatch.setattr(cad.api, "_save_after_audit", save)
    with pytest.raises(RuntimeError), cad.session:
        cad.session.finish_part(cad.model, cad.target)
    assert cad.model in cad.docs
    assert not any(action in {"close", "exit"} for action, _ in cad.events)


def test_finish_raises_if_referenced_document_remains_loaded(cad):
    cad.app.CloseDoc = lambda title: cad.events.append(("close", title))
    with pytest.raises(RuntimeError, match="驻留"), cad.session:
        cad.session.finish_part(cad.model, cad.target)
    assert cad.events.count(("close", cad.target.name)) == 1
    assert cad.model in cad.docs


def test_existing_document_wrapper_is_not_adopted(cad):
    other = part("already-open.SLDPRT", dirty=False)
    proxy = Obj(**vars(other))
    cad.docs.append(other)
    assert cad.session._remember(proxy, cad.docs) is proxy
    assert cad.session._owned_documents == [cad.model]
    cad.session.close_owned_documents()
    assert not cad.events


@pytest.mark.parametrize("dirty,has_path", [(True, False), (True, True), (False, False)])
def test_context_cleanup_preserves_pending_or_unsaved_work(cad, dirty, has_path):
    with cad.session:
        cad.model.GetSaveFlag = dirty
        cad.model.GetPathName = str(cad.target) if has_path else ""
    assert cad.docs == [cad.model] and not cad.events


@pytest.mark.parametrize("issue", ["replacement", "duplicate", "empty_title", "wrong_pid"])
def test_cleanup_never_closes_by_stale_or_ambiguous_title(cad, issue):
    cad.target.write_bytes(b"saved")
    m = cad.model
    m.GetSaveFlag, m.GetTitle, m.GetPathName = False, cad.target.name, str(cad.target)
    if issue == "replacement":
        cad.docs[:] = [part(cad.target, dirty=False)]
    elif issue == "duplicate":
        cad.docs.append(part(cad.target.name.lower()))
    elif issue == "empty_title":
        m.GetTitle = "  "
    elif issue == "wrong_pid":
        cad.app.GetProcessID += 1
    original = list(cad.docs)
    with cad.session:
        pass
    assert cad.docs == original and not cad.events


def test_cleanup_closes_saved_part_with_fresh_com_wrapper_and_same_identity(cad):
    cad.target.write_bytes(b"saved")
    m = cad.model
    m.GetSaveFlag, m.GetTitle, m.GetPathName = False, cad.target.name, str(cad.target)
    cad.docs[:] = [Obj(**vars(m))]
    cad.session.close_owned_documents()
    assert cad.events == [("clear", cad.target.name), ("close", cad.target.name)]
    assert not cad.docs and not cad.session._owned_documents


@pytest.mark.parametrize("pid", [None, 124])
def test_unknown_or_changed_process_never_exits(cad, pid):
    cad.docs.clear()
    cad.meta["process_id"] = pid
    assert not cad.session.quit_owned_instance() and not cad.events


@pytest.mark.parametrize("owned", [False, True])
def test_empty_instance_exits_only_when_started_by_this_session(cad, owned):
    cad.meta["started_by_cad_studio"] = owned
    with cad.session:
        cad.session.finish_part(cad.model, cad.target)
    assert not cad.docs and (("exit", 123) in cad.events) is owned


@pytest.mark.parametrize("fail", [False, True])
def test_verify_geometry_reuses_one_audit_and_runs_before_writing(cad, fail):
    def verify(report):
        assert report["status"] == "pass"
        cad.events.append(("verify", True))
        if fail:
            raise RuntimeError("bad dimensions")

    if fail:
        with pytest.raises(RuntimeError, match="bad dimensions"):
            cad.session.finish_part(cad.model, cad.target, verify=verify)
        assert not cad.target.exists() and cad.docs == [cad.model]
    else:
        cad.session.finish_part(cad.model, cad.target, verify=verify)
        assert cad.target.is_file() and not cad.docs
    assert [key for key, _ in cad.events] == ["rebuild", "quality", "verify"] + ([] if fail else ["save", "clear", "close"])
