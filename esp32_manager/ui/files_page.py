"""檔案頁：瀏覽、編輯、上傳、下載、執行板子上的檔案。"""

from __future__ import annotations

import posixpath
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QMessageBox,
    QSplitter,
    QStackedWidget,
    QStyle,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..errors import DeviceError, Stopped
from ..micropython import RemoteFile
from ..partitions import human_size
from .code_editor import CodeEditor
from .common import Page, button, confirm, label, show_error
from .worker import DeviceWorker

_ENTRY = Qt.ItemDataRole.UserRole
_LARGE = 200 * 1024


class _Document(CodeEditor):
    """一個開啟中的檔案。path 是 None 代表還沒存到板子。"""

    def __init__(self, path: str | None, data: bytes):
        text = data.decode("utf-8")
        self.crlf = "\r\n" in text
        super().__init__(text, python=path is None or path.endswith(".py"))
        self.path = path

    def data(self) -> bytes:
        text = self.toPlainText()
        return (text.replace("\n", "\r\n") if self.crlf else text).encode("utf-8")


class FilesPage(Page):
    program_running = Signal(bool)

    def __init__(self, worker: DeviceWorker):
        super().__init__("檔案", scroll=False)
        self.worker = worker
        self._connected = self._busy = self._running = False
        self._files: list[RemoteFile] = []

        self.new_button = button("新增檔案", self._new_file)
        self.save_button = button("儲存到板子", self.save_current, "primary", "Ctrl+S")
        self.run_button = button("執行", self.run_current, tip="F5。執行編輯器裡的內容，不需要先儲存")
        self.stop_button = button("停止", self.worker.stop_program, "danger")
        for w in (self.new_button, self.save_button, self.run_button, self.stop_button):
            self.header.addWidget(w)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["名稱", "大小"])
        self.tree.setColumnWidth(0, 190)
        self.tree.setAccessibleName("板子上的檔案")
        self.tree.itemActivated.connect(lambda item, _c: self._open_item(item))
        self.tree.itemSelectionChanged.connect(self._refresh)
        self.empty_hint = label("按「重新整理」列出板子上的檔案。需要板子上有 MicroPython，會中斷正在執行的程式。", "muted", wrap=True)

        self.reload_button = button("重新整理", self.reload)
        self.folder_button = button("新增資料夾", self._new_folder)
        self.upload_button = button("上傳", self._upload, tip="把電腦上的檔案放到板子")
        self.download_button = button("下載", self._download, tip="把選取的檔案存到電腦")
        self.rename_button = button("重新命名", self._rename)
        self.delete_button = button("刪除", self._delete, "danger")
        row1, row2 = QHBoxLayout(), QHBoxLayout()
        for w in (self.reload_button, self.folder_button, self.upload_button):
            row1.addWidget(w)
        for w in (self.download_button, self.rename_button, self.delete_button):
            row2.addWidget(w)

        left = QWidget()
        column = QVBoxLayout(left)
        column.setContentsMargins(0, 0, 8, 0)
        column.addWidget(self.empty_hint)
        column.addWidget(self.tree, 1)
        column.addLayout(row1)
        column.addLayout(row2)

        self.tabs = QTabWidget(tabsClosable=True, movable=True, documentMode=True)
        self.tabs.tabCloseRequested.connect(self._close_tab)
        self.tabs.currentChanged.connect(self._refresh)
        placeholder = label("點兩下左邊的檔案來編輯，或按「新增檔案」。", "muted")
        placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.editor_area = QStackedWidget()
        self.editor_area.addWidget(placeholder)
        self.editor_area.addWidget(self.tabs)

        split = QSplitter()
        split.addWidget(left)
        split.addWidget(self.editor_area)
        split.setStretchFactor(1, 1)
        split.setSizes([310, 700])
        split.setChildrenCollapsible(False)
        self.body.addWidget(split, 1)

        for keys, action in ((QKeySequence.StandardKey.Save, self.save_current), (QKeySequence("F5"), self.run_current)):
            QShortcut(keys, self, action, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._refresh()

    # --- 狀態 ---------------------------------------------------------

    def set_state(self, connected: bool, busy: bool) -> None:
        self._connected, self._busy = connected, busy
        self._refresh()

    def _refresh(self, *_args) -> None:
        ready = self._connected and not self._busy
        entry, doc = self._selected(), self._current()
        for w in (self.reload_button, self.folder_button, self.upload_button):
            w.setEnabled(ready)
        self.download_button.setEnabled(ready and entry is not None and not entry.is_dir)
        self.rename_button.setEnabled(ready and entry is not None)
        self.delete_button.setEnabled(ready and entry is not None)
        self.save_button.setEnabled(ready and doc is not None)
        self.run_button.setEnabled(ready and doc is not None and doc.python)
        self.stop_button.setEnabled(self._running)
        self.editor_area.setCurrentIndex(1 if self.tabs.count() else 0)

    def clear(self) -> None:
        """換了一塊板子：清掉檔案清單，但保留編輯中的內容。"""
        self._files = []
        self.tree.clear()
        self.empty_hint.show()

    def _selected(self) -> RemoteFile | None:
        items = self.tree.selectedItems()
        return items[0].data(0, _ENTRY) if items else None

    def _selected_folder(self) -> str:
        entry = self._selected()
        if entry is None:
            return "/"
        return entry.path if entry.is_dir else posixpath.dirname(entry.path)

    def _current(self) -> _Document | None:
        return self.tabs.currentWidget()

    def _documents(self) -> list[_Document]:
        return [self.tabs.widget(i) for i in range(self.tabs.count())]

    def unsaved(self) -> list[str]:
        return [d.path or "未命名檔案" for d in self._documents() if d.document().isModified()]

    # --- 檔案清單 -----------------------------------------------------

    def _board_job(self, name: str, action, done=None) -> None:
        """在板子上執行 action，接著更新檔案清單。"""

        def work(session):
            with session.board() as board:
                return action(board), board.list_files()

        def finished(result):
            value, files = result
            self._show_files(files)
            if done:
                done(value)

        self.worker.submit(name, work, finished)

    def reload(self) -> None:
        self._board_job("讀取檔案清單", lambda board: None)

    def _show_files(self, files: list[RemoteFile]) -> None:
        selected = self._selected()
        collapsed = {
            item.data(0, _ENTRY).path
            for item in self.tree.findItems("*", Qt.MatchFlag.MatchWildcard | Qt.MatchFlag.MatchRecursive)
            if item.childCount() and not item.isExpanded()
        }
        self._files = files
        self.tree.clear()
        self.empty_hint.hide()
        style = self.style()
        icons = {
            True: style.standardIcon(QStyle.StandardPixmap.SP_DirIcon),
            False: style.standardIcon(QStyle.StandardPixmap.SP_FileIcon),
        }
        folders: dict[str, QTreeWidgetItem] = {}
        for f in sorted(files, key=lambda f: (f.path.count("/"), not f.is_dir, f.path.lower())):
            item = QTreeWidgetItem([posixpath.basename(f.path), "" if f.is_dir else human_size(f.size)])
            item.setIcon(0, icons[f.is_dir])
            item.setData(0, _ENTRY, f)
            parent = folders.get(posixpath.dirname(f.path))
            if parent:
                parent.addChild(item)
            else:
                self.tree.addTopLevelItem(item)
            if f.is_dir:
                folders[f.path] = item
                item.setExpanded(f.path not in collapsed)
            if selected and f.path == selected.path:
                item.setSelected(True)
        self._refresh()

    def _ask_name(self, title: str, text: str, value: str = "") -> str | None:
        name, ok = QInputDialog.getText(self, title, text, text=value)
        name = name.strip().strip("/")
        if not ok or not name:
            return None
        if "/" in name or "\\" in name or name in (".", ".."):
            show_error(self, DeviceError("名稱不能包含斜線。要放進資料夾，請先選取那個資料夾。"))
            return None
        return name

    def _new_folder(self) -> None:
        folder = self._selected_folder()
        if name := self._ask_name("新增資料夾", f"在 {folder} 新增資料夾，名稱："):
            self._board_job("新增資料夾", lambda b: b.mkdir(posixpath.join(folder, name)))

    def _upload(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "選擇要上傳的檔案")
        if not paths:
            return
        folder = self._selected_folder()
        targets = [(Path(p), posixpath.join(folder, Path(p).name)) for p in paths]

        def check(board):
            return [remote for _local, remote in targets if board.exists(remote)]

        def upload(existing):
            if existing and not confirm(
                self, "覆蓋檔案", "板子上已經有這些檔案，要用電腦上的版本覆蓋嗎？\n\n" + "\n".join(existing), "覆蓋檔案"
            ):
                return

            def write(board):
                for local, remote in targets:
                    try:
                        data = local.read_bytes()
                    except OSError as e:
                        raise DeviceError(f"無法讀取電腦上的 {local.name}。", str(e)) from e
                    board.write_file(remote, data, self.worker.progress.emit)

            self._board_job("上傳檔案", write)

        self._board_job("檢查檔案", check, upload)

    def _download(self) -> None:
        entry = self._selected()
        path, _ = QFileDialog.getSaveFileName(self, "下載檔案", posixpath.basename(entry.path))
        if not path:
            return

        def work(board):
            data = board.read_file(entry.path, self.worker.progress.emit)
            try:
                Path(path).write_bytes(data)
            except OSError as e:
                raise DeviceError("無法存到這個位置，請換一個資料夾。", str(e)) from e

        self._board_job("下載檔案", work)

    def _rename(self) -> None:
        entry = self._selected()
        name = self._ask_name("重新命名", "新名稱：", posixpath.basename(entry.path))
        if not name or name == posixpath.basename(entry.path):
            return
        new = posixpath.join(posixpath.dirname(entry.path), name)

        def done(_value):
            for doc in self._documents():
                if doc.path == entry.path or (doc.path or "").startswith(entry.path + "/"):
                    doc.path = new + doc.path[len(entry.path):]
                    self._update_tab(doc)

        self._board_job("重新命名", lambda b: b.rename(entry.path, new), done)

    def _delete(self) -> None:
        entry = self._selected()
        what = f"資料夾 {entry.path} 和裡面的所有檔案" if entry.is_dir else entry.path
        if confirm(self, "刪除", f"要從板子刪除 {what} 嗎？刪除後無法復原。", "刪除"):
            self._board_job("刪除", lambda b: b.remove(entry.path))

    # --- 編輯 ---------------------------------------------------------

    def _open_item(self, item: QTreeWidgetItem) -> None:
        entry: RemoteFile = item.data(0, _ENTRY)
        if entry.is_dir or not self._connected or self._busy:
            return
        for doc in self._documents():
            if doc.path == entry.path:
                self.tabs.setCurrentWidget(doc)
                return
        if entry.size > _LARGE and not confirm(
            self, "檔案很大", f"{entry.path} 有 {human_size(entry.size)}，開啟會花一些時間。", "開啟"
        ):
            return

        def work(session):
            with session.board() as board:
                return board.read_file(entry.path, self.worker.progress.emit)

        def done(data):
            try:
                doc = _Document(entry.path, data)
            except UnicodeDecodeError:
                show_error(self, DeviceError(f"{entry.path} 不是文字檔，無法編輯。可以用「下載」存到電腦。"))
                return
            self._add_document(doc)

        self.worker.submit("開啟檔案", work, done)

    def _new_file(self) -> None:
        self._add_document(_Document(None, b""))

    def _add_document(self, doc: _Document) -> None:
        self.tabs.addTab(doc, "")
        doc.document().modificationChanged.connect(lambda _m: self._update_tab(doc))
        self._update_tab(doc)
        self.tabs.setCurrentWidget(doc)
        self._refresh()
        doc.setFocus()

    def _update_tab(self, doc: _Document) -> None:
        i = self.tabs.indexOf(doc)
        name = posixpath.basename(doc.path) if doc.path else "未命名檔案"
        self.tabs.setTabText(i, name + ("（未儲存）" if doc.document().isModified() else ""))
        self.tabs.setTabToolTip(i, doc.path or "")

    def _close_tab(self, index: int) -> None:
        doc = self.tabs.widget(index)
        if doc.document().isModified() and not confirm(
            self, "關閉檔案", "這個檔案有還沒儲存的變更，關閉後會遺失。", "不儲存就關閉"
        ):
            return
        self.tabs.removeTab(index)
        doc.deleteLater()
        self._refresh()

    def save_current(self) -> None:
        doc = self._current()
        if doc is None or not self.save_button.isEnabled():
            return
        path = doc.path
        if path is None:
            folder = self._selected_folder()
            name = self._ask_name("儲存檔案", f"存到板子的 {folder}，檔名：", "main.py")
            if not name:
                return
            path = posixpath.join(folder, name)
            if any(f.path == path for f in self._files) and not confirm(
                self, "覆蓋檔案", f"板子上已經有 {path}，要覆蓋嗎？", "覆蓋檔案"
            ):
                return
        data, revision = doc.data(), doc.document().revision()

        def done(_value):
            doc.path = path
            # 儲存途中可能又打了字，那些還沒存進去
            if doc.document().revision() == revision:
                doc.document().setModified(False)
            self._update_tab(doc)

        self._board_job("儲存檔案", lambda b: b.write_file(path, data, self.worker.progress.emit), done)

    def run_current(self) -> None:
        doc = self._current()
        if doc is None or not self.run_button.isEnabled():
            return
        self._set_running(True)

        def done(_result):
            self._set_running(False)
            self.worker.log.emit("程式執行完畢。")

        def failed(error: DeviceError):
            self._set_running(False)
            self.worker.log.emit(error.message if isinstance(error, Stopped) else error.detail or error.message)

        self.worker.log.emit(f"執行 {doc.path or '未命名檔案'}")
        self.worker.run_program(doc.data().decode("utf-8"), done, failed)

    def _set_running(self, running: bool) -> None:
        self._running = running
        self._refresh()
        self.program_running.emit(running)

    def confirm_close(self) -> bool:
        names = self.unsaved()
        if not names:
            return True
        box = QMessageBox(
            QMessageBox.Icon.Warning, "還有未儲存的檔案", "關閉後這些變更會遺失：\n\n" + "\n".join(names), parent=self
        )
        leave = box.addButton("不儲存就關閉", QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(box.addButton("繼續編輯", QMessageBox.ButtonRole.RejectRole))
        box.exec()
        return box.clickedButton() is leave
