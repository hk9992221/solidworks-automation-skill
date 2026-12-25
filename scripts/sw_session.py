"""
SolidWorks 友好会话 API

本模块在底层 COM helper 之上提供更顺手的门面接口，适合脚本和 AI 代理快速组合
“打开/新建/保存/导出/关闭”等常见流程。底层函数仍保留在 sw_connect.py、
sw_part.py、sw_export.py 等模块中，便于精细控制。
"""
from pathlib import Path
import os

try:
    from .sw_connect import close_owned_solidworks, connect_solidworks, count_top_level_documents, get_com_member, new_document, open_document, _save_after_audit
    from .sw_export import export_to_dxf, export_to_iges, export_to_pdf, export_to_stl, export_to_step
    from .sw_live_preview import _same_document, close_preview_document, preview_checkpoint, preview_document
except ImportError:
    from sw_connect import close_owned_solidworks, connect_solidworks, count_top_level_documents, get_com_member, new_document, open_document, _save_after_audit
    from sw_export import export_to_dxf, export_to_iges, export_to_pdf, export_to_stl, export_to_step
    from sw_live_preview import _same_document, close_preview_document, preview_checkpoint, preview_document


EXPORTERS = {
    ".step": export_to_step,
    ".stp": export_to_step,
    ".stl": export_to_stl,
    ".iges": export_to_iges,
    ".igs": export_to_iges,
    ".pdf": export_to_pdf,
    ".dxf": export_to_dxf,
    ".dwg": export_to_dxf,
}


class SolidWorksSession:
    """
    SolidWorks 自动化会话。

    示例:
        session = SolidWorksSession()
        model = session.new_part()
        session.save(model, r"C:\\temp\\part.sldprt")
        session.export(model, r"C:\\temp\\part.step")
    """

    def __init__(self, version=None, wait_seconds=5, visible=True, *, max_documents=8):
        """
        初始化并连接 SolidWorks。

        参数:
            version: SolidWorks 年份，当前验收目标为 2026；None 表示自动连接默认 ProgID。
            wait_seconds: 新启动实例后的等待秒数。
            visible: 新启动实例是否显示窗口。
        """
        self.sw, self.model, self.connection_info = connect_solidworks(
            version=version,
            wait_seconds=wait_seconds,
            visible=visible,
            return_metadata=True,
        )
        self.max_documents = int(max_documents)
        if self.max_documents < 1:
            raise ValueError("文档预算必须大于零")
        self._owned_documents = []

    def __enter__(self):
        """@brief 进入受控会话，自动清理仅针对本轮登记的文档。"""
        return self

    def __exit__(self, exc_type, exc, tb):
        """Preserve the working document when a build, check or save failed."""
        if exc_type is not None:
            return
        self.close_owned_documents()
        self.quit_owned_instance()

    def _documents(self):
        """@brief 读取当前文档，读取失败不得猜测没有用户文档。"""
        return list(get_com_member(self.sw, "GetDocuments") or [])

    def _remember(self, model, existing=()):
        """@brief 仅登记本轮真正创建或新打开的文档对象。"""
        if model is not None and not any(item is model for item in self._owned_documents):
            if any(doc is model or _same_document(doc, model) for doc in existing):
                return model
            self._owned_documents.append(model)
            preview_document(self.sw, model, self.connection_info.get("process_id"), existing)
        return model

    def _same_process(self):
        pid = self.connection_info.get("process_id")
        return bool(pid) and get_com_member(self.sw, "GetProcessID") == pid

    def _safe_close_title(self, model):
        """CloseDoc only takes a title. Check the actual open object, not just a cached name."""
        title = get_com_member(model, "GetTitle")
        if not title or not title.strip() or not self._same_process():
            return None
        matches = [d for d in self._documents() if get_com_member(d, "GetTitle").casefold() == title.casefold()]
        if len(matches) != 1 or not (matches[0] is model or _same_document(matches[0], model)):
            return None
        if not get_com_member(model, "GetPathName") or get_com_member(model, "GetSaveFlag"):
            return None
        return title

    def close_owned_documents(self):
        """@brief 清理本轮文档；失效代理不按旧标题猜测关闭别的文档。"""
        for model in list(reversed(self._owned_documents)):
            try:
                title = self._safe_close_title(model)
                if title:
                    self.close(model=model, title=title)
            except Exception:
                # 依赖文档可能已被 SolidWorks 卸载；禁止重用陈旧标题。
                pass

    def finish_part(self, model, file_path=None, *, verify=None):
        """Rebuild, persist and unload one owned part. Call only after design checks passed.

        Optional verify(audit) reads final geometry after the rebuild and raises on mismatch.
        Supply a new .SLDPRT path for a new part. When editing a part opened by
        this session, omit file_path to save in place. Never close a pre-opened
        document, an ambiguous target or a part with pending changes.
        """
        if not any(item is model for item in self._owned_documents):
            raise RuntimeError("只能结束本轮新建或打开的零件")

        def check_active():
            active = get_com_member(self.sw, "ActiveDoc")
            if (not self._same_process()
                    or active is None or not (active is model or _same_document(active, model))
                    or get_com_member(model, "GetType") != 1):
                raise RuntimeError("活动零件或进程已改变，停止操作")

        check_active()
        current = get_com_member(model, "GetPathName")
        if not current and not file_path:
            raise ValueError("新零件需要指定保存路径")
        requested = Path(os.path.expandvars(str(file_path))).expanduser() if file_path else Path(current)
        target = requested.resolve()
        save_as = not current or Path(current).resolve() != target
        if target.suffix.lower() != ".sldprt" or (save_as and os.path.lexists(requested)):
            raise ValueError("目标须为本零件或新的 SLDPRT 路径")
        if get_com_member(model, "IsOpenedReadOnly"):
            raise RuntimeError("零件只读，未关闭")

        def before_write():
            check_active()
            if get_com_member(model, "GetPathName") != current or get_com_member(model, "IsOpenedReadOnly"):
                raise RuntimeError("重建期间零件路径或读写状态改变，未保存")
            if save_as and (os.path.lexists(requested) or requested.resolve() != target
                            or os.path.expandvars(str(target)) != str(target)):
                raise RuntimeError("保存路径已存在或改变，未覆盖")

        if not self._save_checked(model, str(target) if save_as else None, before_write, verify=verify):
            raise RuntimeError("零件保存失败，未关闭")
        check_active()
        title = self._safe_close_title(model)
        if (not title or Path(get_com_member(model, "GetPathName")).resolve() != target
                or not target.is_file() or not target.stat().st_size):
            raise RuntimeError("未能确认零件已完整保存或标题有歧义，未关闭")
        self.close(model=model, title=title)
        for doc in self._documents():
            path = get_com_member(doc, "GetPathName")
            if (path and Path(path).resolve() == target) or get_com_member(doc, "GetTitle") == title:
                raise RuntimeError("零件仍驻留，可能被装配体引用，停止打开下一件")
        return str(target)

    @property
    def active_doc(self):
        """返回当前活动文档并同步到 session.model。"""
        self.model = self.sw.ActiveDoc
        return self.model

    def new(self, doc_type="part", template_path=None):
        """
        新建文档。

        参数:
            doc_type: "part"、"assembly"、"drawing" 或常见扩展名。
            template_path: 指定模板路径；None 表示自动查找模板。
        """
        self.model = new_document(self.sw, doc_type=doc_type, template_path=template_path, max_documents=self.max_documents)
        self._remember(self.model)
        return self.model

    def new_part(self, template_path=None):
        """新建零件文档。"""
        return self.new("part", template_path=template_path)

    def new_assembly(self, template_path=None):
        """新建装配体文档。"""
        return self.new("assembly", template_path=template_path)

    def new_drawing(self, template_path=None):
        """新建工程图文档。"""
        return self.new("drawing", template_path=template_path)

    def open(self, file_path, read_only=False, silent=False, raise_on_error=True):
        """
        打开文档。

        参数:
            file_path: SolidWorks 文件或中间格式文件路径。
            read_only: 是否只读打开。
            silent: 是否静默打开。
            raise_on_error: 打开失败时是否抛出异常。
        """
        existing = self._documents()
        before = {os.path.normcase(str(get_com_member(doc, "GetPathName") or "")) for doc in existing}
        requested = os.path.normcase(os.path.abspath(os.path.expandvars(str(file_path))))
        if requested not in before and count_top_level_documents(self.sw) >= self.max_documents:
            raise RuntimeError("顶层文档数已达会话预算；装配体组件不计入预算")
        self.model = open_document(
            self.sw,
            file_path,
            read_only=read_only,
            silent=silent,
            raise_on_error=raise_on_error,
        )
        if requested not in before:
            self._remember(self.model, existing)
        return self.model

    def save(self, model=None, file_path=None):
        """
        保存文档。

        参数:
            model: 指定文档；None 表示当前活动文档。
            file_path: 另存为路径；None 表示保存到当前位置。
        """
        model = model if model is not None else self.model
        if model is None:
            raise RuntimeError("当前没有可保存的活动文档")
        return self._save_checked(model, file_path)

    def _save_checked(self, model, file_path, before_write=None, *, verify=None):
        """Run one part audit, then revalidate any finish_part constraints before writing."""
        if get_com_member(model, "GetType") == 1:
            if __package__:
                from .sw_sketch_quality import require_model_quality
            else:
                from sw_sketch_quality import require_model_quality
            report = require_model_quality(model)
            if verify is not None:
                verify(report)
        if before_write is not None:
            before_write()
        saved = _save_after_audit(model, file_path=file_path)
        preview_checkpoint(model)
        return saved

    def export(self, model=None, output_path=None, format_ext=None, **kwargs):
        """
        按输出扩展名导出文档。

        参数:
            model: 指定文档；None 表示当前活动文档。
            output_path: 输出文件路径。
            format_ext: 显式格式扩展名；None 表示从 output_path 推断。
            **kwargs: 传给具体导出函数的附加参数，例如 STL quality。
        """
        model = model if model is not None else self.model
        if model is None:
            raise RuntimeError("当前没有可导出的活动文档")
        if not output_path:
            raise ValueError("必须提供 output_path")

        output = Path(os.path.expandvars(str(output_path))).expanduser()
        output.parent.mkdir(parents=True, exist_ok=True)
        ext = (format_ext or output.suffix).lower()
        if not ext.startswith("."):
            ext = f".{ext}"

        exporter = EXPORTERS.get(ext)
        if exporter is None:
            raise ValueError(f"暂不支持导出格式: {ext}")
        exported = exporter(model, str(output), **kwargs)
        preview_checkpoint(model)
        return exported

    def close(self, model=None, title=None):
        """
        关闭文档。

        参数:
            model: 指定文档；None 表示按 title 或当前活动文档关闭。
            title: 文档标题；适合关闭已知标题的文档。
        """
        if title is None:
            model = model if model is not None else self.model
            if model is None:
                return False
            title = get_com_member(model, "GetTitle")
        is_current_model = False
        if self.model:
            try:
                is_current_model = get_com_member(self.model, "GetTitle") == title
            except Exception:
                is_current_model = True
        if model is not None:
            try:
                from .sw_part import clear_sketch_selection_cache
            except ImportError:
                from sw_part import clear_sketch_selection_cache
            clear_sketch_selection_cache(model)
        self.sw.CloseDoc(title)
        close_preview_document(self.model if model is None and is_current_model else model)
        self._owned_documents = [item for item in self._owned_documents if item is not model]
        if is_current_model:
            self.model = self.sw.ActiveDoc
        return True

    def quit_owned_instance(self):
        """退出本会话启动的实例；附着到用户实例时不执行任何关闭操作。"""
        if self._documents() or not self._same_process():
            return False
        return close_owned_solidworks(
            self.sw,
            bool(self.connection_info.get("started_by_cad_studio")),
            self.connection_info.get("process_id"),
        )


def session(version=None, wait_seconds=5, visible=True):
    """
    创建 SolidWorksSession 的便捷函数。

    参数同 SolidWorksSession。
    """
    return SolidWorksSession(version=version, wait_seconds=wait_seconds, visible=visible)
