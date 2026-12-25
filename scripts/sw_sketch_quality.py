"""@brief 草图质量适配：回读约束、尺寸与 Fix，不把 API 返回值当验收。"""
try:
    from .sw_connect import create_empty_dispatch_variant, get_com_member
except ImportError:
    from sw_connect import create_empty_dispatch_variant, get_com_member


def _dimension_state(display, name, model):
    """Resolve the actual IDimension even if the interop wrapper hides GetDimension2."""
    errors = []
    readers = [lambda: get_com_member(display, "GetDimension2", 0)]
    if model is not None:
        readers.append(lambda: get_com_member(model, "Parameter", name))
    for fetch in readers:
        try:
            state = int(get_com_member(fetch(), "DrivenState"))
            if state in (1, 2):  # swDimensionDrivenState_e
                return state, None
            errors.append(f"DrivenState={state}")
        except Exception as exc:
            errors.append(str(exc))
    return 0, f"{name}: " + " / ".join(errors)


def inspect_sketch(sketch, model=None):
    """Inspect solver status and distinguish driving dimensions from references.

    A visible name, or a sketch fixed in place, is not proof of an editable design.
    All states come from IDimension.DrivenState, never from the dimension's name.
    """
    record = {"status": "blocked", "constrained_status": None, "dimension_count": None,
              "relation_count": None, "fix_count": None, "dimension_names": [], "errors": [],
              "relation_types": [], "dimension_relation_types": {}}
    categories = {2: "driving", 1: "reference", 0: "unknown"}
    for category in categories.values():
        record[category + "_dimensions"] = []
        record[category + "_dimension_count"] = None
    try:
        record["constrained_status"] = int(get_com_member(sketch, "GetConstrainedStatus"))
        relations = list(get_com_member(get_com_member(sketch, "RelationManager"), "GetRelations", 0) or [])
        types = [int(get_com_member(rel, "GetRelationType")) for rel in relations]
        record["relation_count"] = len(relations)
        record["relation_types"] = sorted(set(types))
        record["fix_count"] = sum(kind in {17, 70, 74} for kind in types)
        for relation, kind in zip(relations, types):
            display = get_com_member(relation, "GetDisplayDimension")
            if display is None:
                continue
            name = str(get_com_member(display, "GetNameForSelection") or "").strip()
            if not name:
                raise RuntimeError("无法回读草图尺寸名称")
            if name in record["dimension_relation_types"]:
                continue
            record["dimension_relation_types"][name] = kind
            state, error = _dimension_state(display, name, model)
            record[categories[state] + "_dimensions"].append(name)
            if error:
                record["errors"].append(error)
        for category in categories.values():
            names = record[category + "_dimensions"]
            names.sort()
            record[category + "_dimension_count"] = len(names)
        record["dimension_names"] = sorted(record["dimension_relation_types"])
        record["dimension_count"] = len(record["dimension_names"])
        editable = (record["constrained_status"] == 3 and record["fix_count"] == 0
                    and record["driving_dimension_count"] > 0 and not record["unknown_dimensions"])
        record["status"] = "pass" if editable else "review_required"
    except Exception as error:
        record["errors"].append(str(error))
    return record


def fully_define_sketch(model):
    """@brief 以原点为尺寸基准补全草图，禁止用 Fix 代替设计参数。
    @param model 处于草图编辑态的 IModelDoc2。
    @return 实际回读证据；无法取得明确通过证据时抛出异常。
    """
    active = get_com_member(model.SketchManager, "ActiveSketch")
    if active is None:
        raise ValueError("完全定义必须在草图编辑态执行")
    model.ClearSelection2(True)
    try:
        # 原点特征在中英文界面有不同名称；先枚举真实特征名，再构造官方点引用。
        origins = ["Origin", "原点"]
        feature = get_com_member(model, "FirstFeature", default=None)
        while feature is not None:
            if str(get_com_member(feature, "GetTypeName2")) == "OriginProfileFeature":
                origins.insert(0, str(get_com_member(feature, "Name")))
                break
            feature = get_com_member(feature, "GetNextFeature")
        selected = False
        for origin in dict.fromkeys(origins):
            for point_name in ("Point1", "点1"):
                selected = model.Extension.SelectByID2(point_name + "@" + origin, "EXTSKETCHPOINT", 0, 0, 0, False, 6,
                    create_empty_dispatch_variant(), 0)
                if selected:
                    break
            if selected:
                break
        if not selected:
            raise RuntimeError("无法选择原点作为水平/垂直尺寸基准")
        # 1023 是已核对的十种关系组合，不包含固定关系。返回码未定义，必须回读。
        returned = model.SketchManager.FullyDefineSketch(True, True, 1023, True,
            1, create_empty_dispatch_variant(), 1, create_empty_dispatch_variant(), 1, 1)
        record = inspect_sketch(active, model)
        record["api_return"] = returned
        if record["status"] != "pass":
            raise RuntimeError(f"草图未通过完全定义与可编辑性验收: {record}")
        return record
    finally:
        model.ClearSelection2(True)


# swConstrainedStatus_e. Only 3 proves that the sketch is fully constrained.
_SOLVER = {1: "unknown", 2: "under_defined", 3: "fully_defined", 4: "over_defined",
           5: "no_solution", 6: "invalid_solution", 7: "autosolve_off"}
_SKETCHES = {"ProfileFeature", "3DProfileFeature"}
_WIZARDS = {"HoleWzd", "AdvHoleWzd"}


def _inventory(model):
    """Collect the active configuration once. Consumed sketches can also be top-level."""
    try:
        from .sw_assembly import iter_feature_tree
    except ImportError:
        from sw_assembly import iter_feature_tree
    entries, roles, positions, errors = {}, {}, set(), []
    stack = []
    try:
        for feature, depth in iter_feature_tree(model):
            kind = str(get_com_member(feature, "GetTypeName2") or "")
            name = str(get_com_member(feature, "Name") or "")
            key = (kind, name)
            if not kind or not name:
                errors.append(f"无法识别特征 {key}")
            del stack[depth:]
            if stack and kind in _SKETCHES:
                parent = stack[-1]
                if parent[0] in _WIZARDS:
                    # SW places the positions sketch first, independently of localized names.
                    roles[key] = "wizard_profile" if parent in positions else "hole_positions"
                    positions.add(parent)
                elif parent[0] == "SweepThread":
                    roles[key] = "thread_profile"
            stack.append(key)
            entries.setdefault(key, feature)
        if not entries:
            errors.append("未读到特征树")
    except Exception as exc:
        errors.append(f"特征树读取中断: {exc}")
    return entries, roles, errors


def _sketch_record(model, feature, name, role):
    try:
        sketch = get_com_member(feature, "GetSpecificFeature2")
        record = inspect_sketch(sketch, model)
    except Exception as exc:
        record = {"constrained_status": None, "errors": [str(exc)]}
    record.update(name=name, role=role, consumed_by=[], dangling=None)
    try:
        owner = get_com_member(feature, "GetOwnerFeature")
        consumers = [owner] if owner is not None else list(get_com_member(feature, "GetChildren") or [])
        record["consumed_by"] = [str(get_com_member(item, "Name")) for item in consumers
            if str(get_com_member(item, "GetTypeName2")) not in _SKETCHES | {"RefAxis", "RefPlane", "RefPoint"}]
        record["dangling"] = not bool(record["consumed_by"])
    except Exception as exc:
        record["errors"].append(str(exc))
    state = record["solver_status"] = _SOLVER.get(record["constrained_status"], "unknown")
    reasons = [] if state == "fully_defined" else [state]
    if record["dangling"]:
        reasons.append("unconsumed")
    if record["errors"] or record["dangling"] is None:
        reasons.append("incomplete_evidence")
    # Native generated sections use internal Fix relations. Their solver status
    # still matters. Hole positions and other editable sketches get both checks.
    if role not in {"wizard_profile", "thread_profile"}:
        if record.get("fix_count"):
            reasons.append("fixed_geometry")
        if record.get("driving_dimension_count") == 0:
            reasons.append("no_driving_dimension")
    record.update(reasons=reasons, status="review_required" if reasons else "pass")
    return record


def inspect_model_sketches(model, *, check_features=False):
    """Read 2D/3D sketches and optional feature diagnostics without changing the model."""
    if check_features:
        try:
            from .sw_review import _feature_health
        except ImportError:
            from sw_review import _feature_health
    entries, roles, errors = _inventory(model)
    records, feature_issues, warnings, suppressed = [], [], [], []
    for key, feature in entries.items():
        kind, name = key
        try:
            if get_com_member(feature, "IsSuppressed", default=False):
                suppressed.append(name)
                continue
            if check_features:
                health = _feature_health(feature)
                if health["health_status"] != "healthy":
                    target = warnings if health["health_status"] == "warning" else feature_issues
                    target.append({"name": name, "type": kind, **health})
            if kind in _SKETCHES:
                records.append(_sketch_record(model, feature, name, roles.get(key, "editable")))
        except Exception as exc:
            errors.append(f"{name}: {exc}")
    failed = errors or feature_issues or any(r["reasons"] for r in records)
    return {"status": "review_required" if failed else "pass" if records else "not_applicable",
            "sketches": records, "feature_count": len(entries), "suppressed": suppressed,
            "feature_issues": feature_issues, "warnings": warnings, "errors": errors}


def audit_model(model, *, rebuild=False):
    """Check the current part configuration. By default make no edits or rebuilds."""
    if int(get_com_member(model, "GetType")) != 1:
        return {"status": "not_applicable", "scope": "non_part"}
    rebuilt, errors = None, []
    if rebuild:
        try:
            rebuilt = bool(get_com_member(model, "ForceRebuild3", False))
        except Exception as exc:
            rebuilt = False
            errors.append(str(exc))
        if not rebuilt:
            errors.append("ForceRebuild3 失败")
    quality = inspect_model_sketches(model, check_features=True)
    records = quality.pop("sketches")
    quality["errors"].extend(errors)
    if errors:
        quality["status"] = "review_required"
    fields = ("name", "consumed_by", "role", "constrained_status", "solver_status",
              "driving_dimension_count", "fix_count", "reasons", "errors")
    quality.update(scope="active_part_configuration", rebuild_ok=rebuilt, sketch_count=len(records),
                   fully_defined_count=sum(r["constrained_status"] == 3 for r in records),
                   under_defined=[r["name"] for r in records if r["constrained_status"] == 2],
                   generated_profiles=[r["name"] for r in records if r["role"] in {"wizard_profile", "thread_profile"}],
                   sketch_issues=[{k: r.get(k) for k in fields} for r in records if r["reasons"]])
    return quality


class ModelQualityError(RuntimeError):
    """The unsaved model needs attention. Preserve details for the caller."""
    def __init__(self, report):
        self.report = report
        issues = [r["name"] + " (" + ", ".join(r["reasons"]) + ")" for r in report["sketch_issues"]]
        issues.extend(r["name"] + " (" + str(r["error_code"]) + ")" for r in report["feature_issues"])
        super().__init__("建模验收未通过，保留文档，请检查 " + "、".join(issues + report["errors"]))


def require_model_quality(model):
    """Before committing a modeling change, rebuild and reject incomplete part evidence."""
    report = audit_model(model, rebuild=True)
    if report["status"] == "review_required":
        raise ModelQualityError(report)
    return report


def attach_model_audit(model, result, *, rebuild=True):
    """Attach whole-part evidence without masking a previous operation failure."""
    audit = result["model_audit"] = audit_model(model, rebuild=rebuild)
    if audit["status"] == "review_required":
        if result.get("status") not in {"blocked", "fail", "failed", "error"}:
            result["status"] = "review_required"
        result.update(manual_review_required=True, retryable=False)
        result.setdefault("message", "检查 model_audit 中的草图及特征问题。保留现场，修复后再保存。")
    return result
