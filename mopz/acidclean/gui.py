"""Графический интерфейс AcidClean PRO (PySide6)."""
from __future__ import annotations

import os
import sys
import traceback

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QBrush, QColor, QIcon, QKeySequence, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QColorDialog, QComboBox, QDialog,
                               QDialogButtonBox, QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow,
                               QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSplitter,
                               QTableWidget, QTableWidgetItem, QTabWidget, QTextBrowser, QVBoxLayout,
                               QWidget)

from . import calc, charts, interactive, io_excel, report_docx, report_pdf, report_xlsx, settings
from . import report_text as rt
from .models import ForecastPoint, HistoryRow, Port, Project, SurveyRow
from .resources import asset

FILE_FILTER = "Проект AcidClean PRO (*.acp);;Все файлы (*)"
XLSX_FILTER = "Excel (*.xlsx *.xlsm);;Все файлы (*)"

CHOICES = {
    ("design", "acid_mode"): [("fixed", "Объём на порт задан"), ("pore", "Доля порового объёма трещины")],
    ("design", "skin_after_mode"): [("fixed", "Задан (по умолчанию −2)"),
                                    ("calc", "Расчёт по доле промытой трещины")],
    ("design", "forecast_mode"): [("exp", "Экспонента (темп падения)"), ("table", "По таблице (задаёт пользователь)")],
    ("design", "start_mode"): [("calc", "Расчёт (формула Дюпюи)"), ("manual", "Задать вручную")],
}
START_FIELDS = [("design", "start_mode"), ("design", "start_q_liq"), ("design", "start_q_oil"),
                ("design", "start_kprod"), ("design", "start_skin"),
                ("design", "start_water_cut"), ("design", "start_p_bhp")]
# переключатель -> {значение: поля, активные только при этом значении}
DEPENDS = {
    ("design", "acid_mode"): {"fixed": [("design", "acid_volume")], "pore": [("design", "pore_fraction")]},
    ("design", "skin_after_mode"): {"fixed": [("design", "skin_after")], "calc": []},
    ("design", "forecast_mode"): {"exp": [("design", "forecast_months")], "table": []},
    ("design", "start_mode"): {"calc": [], "manual": START_FIELDS[1:]},
}
FORECAST_FIELDS = [("design", "forecast_mode"), ("design", "forecast_decline"), ("design", "forecast_months")]

SECTIONS = [
    ("Скважина и конструкция", [("well", "Скважина"), ("construction", "Конструкция и оборудование")]),
    ("Пласт и режим до ОПЗ", [("reservoir", "Пласт"), ("regime", "Режим работы до ОПЗ (входной контроль)")]),
    ("Дизайн ОПЗ", [("design", "Реагенты, объёмы, режим закачки, прогноз")]),
]


def _num(text: str):
    t = (text or "").strip().replace(",", ".").replace(" ", "")
    if t == "":
        return None
    return float(t)


def _fmt(v):
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:g}"
    return str(v)


class ChartPanel(QWidget):
    """Интерактивный график: панель масштаба, подсказки при наведении, клик по легенде."""

    HINT = ("Наведите курсор на точку — значение; клик по легенде — скрыть/показать линию; "
            "лупа и стрелки — масштаб и сдвиг, «домик» — сброс.")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.canvas = None
        self.toolbar = None
        self.hint = QLabel(self.HINT)
        self.hint.setStyleSheet("color:#777; font-size:11px")
        self.hint.setWordWrap(True)

    def set_figure(self, fig):
        for w in (self.toolbar, self.canvas):
            if w is not None:
                self.lay.removeWidget(w)
                w.setParent(None)
                w.deleteLater()
        self.canvas = FigureCanvasQTAgg(fig)
        self.toolbar = NavigationToolbar2QT(self.canvas, self)
        interactive.attach(fig, self.canvas)
        self.lay.addWidget(self.toolbar)
        self.lay.addWidget(self.canvas, 1)
        self.lay.addWidget(self.hint)


class Table(QWidget):
    """Таблица с кнопками добавления/удаления строк."""

    def __init__(self, columns, parent=None, extra_buttons=()):
        super().__init__(parent)
        self.columns = columns  # [(заголовок, ключ, тип)] тип: float|int|str|bool|optfloat
        lay = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.disabled = set()
        self.add_btn = add = QPushButton("Добавить строку")
        self.rem_btn = rem = QPushButton("Удалить выделенные")
        add.clicked.connect(self._add_row)
        rem.clicked.connect(self._remove)
        bar.addWidget(add)
        bar.addWidget(rem)
        for b in extra_buttons:
            bar.addWidget(b)
        bar.addStretch()
        lay.addLayout(bar)
        self.table = QTableWidget(0, len(columns))
        self.table.setHorizontalHeaderLabels([c[0] for c in columns])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setDefaultSectionSize(110)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        lay.addWidget(self.table)

    def _add_row(self):
        self.table.insertRow(self.table.rowCount())
        self._apply_disabled()

    def set_column_enabled(self, key, enabled, hint=""):
        """Сделать колонку недоступной для ввода (серой), значения сохраняются."""
        if enabled:
            self.disabled.discard(key)
        else:
            self.disabled.add(key)
        j = [c[1] for c in self.columns].index(key)
        hdr = self.table.horizontalHeaderItem(j)
        if hdr is not None:
            hdr.setForeground(QBrush(QColor("#9A9A9A" if not enabled else "#000000")))
            hdr.setToolTip("" if enabled else hint)
        self._apply_disabled()

    def _apply_disabled(self):
        grey = QBrush(QColor("#ECECEC"))
        blocked = self.table.blockSignals(True)
        for j, (_, key, typ) in enumerate(self.columns):
            off = key in self.disabled
            for r in range(self.table.rowCount()):
                it = self.table.item(r, j)
                if it is None:
                    it = QTableWidgetItem("")
                    self.table.setItem(r, j, it)
                flags = it.flags()
                flag = Qt.ItemFlag.ItemIsUserCheckable if typ == "bool" else Qt.ItemFlag.ItemIsEditable
                it.setFlags(flags & ~flag if off else flags | flag)
                it.setBackground(grey if off else QBrush())
        self.table.blockSignals(blocked)

    def set_enabled(self, enabled):
        """Таблица целиком: только просмотр или редактирование."""
        self.table.setEnabled(enabled)
        self.add_btn.setEnabled(enabled)
        self.rem_btn.setEnabled(enabled)

    def _remove(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        for r in rows:
            self.table.removeRow(r)

    def set_rows(self, objs):
        self.table.setRowCount(0)
        for o in objs:
            r = self.table.rowCount()
            self.table.insertRow(r)
            for j, (_, key, typ) in enumerate(self.columns):
                v = getattr(o, key)
                if typ == "bool":
                    it = QTableWidgetItem()
                    it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    it.setCheckState(Qt.CheckState.Checked if v else Qt.CheckState.Unchecked)
                else:
                    it = QTableWidgetItem(_fmt(v))
                self.table.setItem(r, j, it)
        self._apply_disabled()

    def rows(self, factory):
        out = []
        for r in range(self.table.rowCount()):
            vals = {}
            empty = True
            for j, (title, key, typ) in enumerate(self.columns):
                it = self.table.item(r, j)
                if typ == "bool":
                    vals[key] = it is None or it.checkState() == Qt.CheckState.Checked
                    continue
                text = it.text() if it else ""
                if text.strip():
                    empty = False
                try:
                    if typ == "str":
                        vals[key] = text.strip()
                    elif typ == "optfloat":
                        vals[key] = _num(text)
                    elif not text.strip():
                        continue          # пустая ячейка — значение по умолчанию
                    elif typ == "int":
                        vals[key] = int(_num(text) or 0)
                    else:
                        vals[key] = _num(text) or 0.0
                except ValueError:
                    raise ValueError(f"Строка {r + 1}, «{title}»: «{text}» не число")
            if not empty:
                out.append(factory(**vals))
        return out


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.project = Project()
        self.path = None
        self.result = None
        self.fields = {}
        self.setWindowTitle(rt.APP_NAME)
        self.resize(1280, 860)
        try:
            self.setWindowIcon(QIcon(asset("logo.png")))
        except Exception:
            pass
        self._build_actions()
        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        for title, secs in SECTIONS:
            self.tabs.addTab(self._form_tab(secs), title)
        self.ports = Table([("№ муфты", "number", "int"), ("MD, м", "md", "float"), ("Xf, м", "xf", "float"),
                            ("H, м", "height", "float"), ("w, мм", "width_mm", "float"),
                            ("Проводимость,\nмД·м", "conductivity", "float"),
                            ("Проницаемость,\nмД", "permeability", "float"),
                            ("Скин\nпосле ГРП", "skin_frac", "float"), ("Обрабатывать", "treat", "bool"),
                            ("ГКС, м3\n(свой)", "acid_volume", "optfloat"),
                            ("Продавка, м3\n(своя)", "flush_volume", "optfloat")])
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(QLabel("Муфты МГРП и параметры закреплённых трещин из отчётов ГРП (столбец «факт»). "
                             "Закачка ведётся от забоя к устью. Пустые «ГКС/Продавка» — берутся из дизайна."))
        lay.addWidget(self.ports)
        self.tabs.addTab(w, "Муфты и трещины ГРП")
        b_hist = QPushButton("Импорт из Excel (МЭР)…")
        b_hist.clicked.connect(self.import_history)
        self.history = Table([("Дата", "date", "str"), ("Рзаб, атм", "p_bhp", "optfloat"),
                              ("Qн, т/сут", "q_oil", "optfloat"), ("Qж, т/сут", "q_liq", "optfloat"),
                              ("Обв., % вес.", "water_cut", "optfloat"), ("Рпл, атм\n(необяз.)", "p_res", "optfloat")],
                             extra_buttons=[b_hist])
        self.tabs.addTab(self._history_tab(), "История (входной контроль)")
        b_surv = QPushButton("Импорт из Excel…")
        b_surv.clicked.connect(self.import_survey)
        self.survey = Table([("MD, м", "md", "float"), ("Зенит, °", "incl", "float"),
                             ("Азимут, °", "azim", "float")], extra_buttons=[b_surv])
        self.tabs.addTab(self._survey_tab(), "Инклинометрия")
        self.notes = QPlainTextEdit()
        nw = QWidget()
        nl = QVBoxLayout(nw)
        nl.addWidget(QLabel("Примечание (выводится во введении отчёта):"))
        nl.addWidget(self.notes)
        self.tabs.insertTab(3, self._forecast_tab(), "Прогноз после ОПЗ")
        self.tabs.addTab(nw, "Примечание")
        self.tabs.addTab(self._results_tab(), "Результаты")
        for sw in DEPENDS:
            self.fields[sw].currentIndexChanged.connect(lambda *_: self.update_dependencies())
        self.populate()
        self.statusBar().showMessage("Создайте новый проект, откройте *.acp или загрузите шаблон Excel")

    # ------------------------------------------------------------------ UI
    def _build_actions(self):
        tb = self.addToolBar("Главная")
        tb.setMovable(False)
        menu = self.menuBar().addMenu("Файл")

        def act(text, slot, key=None, toolbar=True):
            a = QAction(text, self)
            a.triggered.connect(slot)
            if key:
                a.setShortcut(QKeySequence(key))
            menu.addAction(a)
            if toolbar:
                tb.addAction(a)
            return a

        act("Новый", self.new_project, "Ctrl+N")
        act("Открыть…", self.open_project, "Ctrl+O")
        act("Сохранить", self.save_project, "Ctrl+S")
        act("Сохранить как…", self.save_project_as, None, False)
        menu.addSeparator()
        tb.addSeparator()
        act("Загрузить шаблон Excel…", self.import_template)
        act("Создать шаблон Excel…", self.export_template, None, False)
        menu.addSeparator()
        tb.addSeparator()
        act("Рассчитать", self.run_calc, "F5")
        act("Отчёт PDF…", lambda: self.export_report("pdf"))
        act("Отчёт XLSX…", lambda: self.export_report("xlsx"))
        act("Отчёт DOCX…", lambda: self.export_report("docx"))
        menu.addSeparator()
        act("Выход", self.close, "Ctrl+Q", False)
        sm = self.menuBar().addMenu("Настройки")
        a = QAction("Цвета графиков…", self)
        a.triggered.connect(self.edit_colors)
        sm.addAction(a)
        hm = self.menuBar().addMenu("Справка")
        a = QAction("О программе", self)
        a.triggered.connect(self.about)
        hm.addAction(a)

    def _add_field(self, form, s, attr):
        label, unit = next((lb, u) for s_, a_, lb, u in io_excel.FIELDS if (s_, a_) == (s, attr))
        if (s, attr) in CHOICES:
            ed = QComboBox()
            for val, text in CHOICES[(s, attr)]:
                ed.addItem(text, val)
            label = label.split(" (")[0]
        else:
            ed = QLineEdit()
            label = label.split(" (режим")[0]
            if " (пусто" in label:
                label, hint = label.split(" (", 1)
                ed.setPlaceholderText(hint.rstrip(")"))
        form.addRow(f"{label}{', ' + unit if unit else ''}:", ed)
        self.fields[(s, attr)] = ed
        return ed

    def _form_tab(self, secs):
        w = QWidget()
        lay = QVBoxLayout(w)
        for sec, title in secs:
            box = QGroupBox(title)
            form = QFormLayout(box)
            for s, attr, label, unit in io_excel.FIELDS:
                if s == sec and (s, attr) not in FORECAST_FIELDS + START_FIELDS:
                    self._add_field(form, s, attr)
            lay.addWidget(box)
        lay.addStretch()
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setWidget(w)
        return sc

    def _forecast_tab(self):
        sp = QSplitter()
        left = QWidget()
        ll = QVBoxLayout(left)
        sbox = QGroupBox("Запускной режим после ОПЗ")
        sform = QFormLayout(sbox)
        for s, attr in START_FIELDS:
            self._add_field(sform, s, attr)
        self.start_info = QLabel("")
        self.start_info.setWordWrap(True)
        self.start_info.setStyleSheet("color:#555")
        b_start = QPushButton("Подставить расчётные значения")
        b_start.setToolTip("Подставить Qж и Qн по формуле Дюпюи и включить ручной режим; "
                           "Кпрод и скин пересчитаются из Qж")
        b_start.clicked.connect(self.fill_start_from_calc)
        sform.addRow(self.start_info)
        sform.addRow(b_start)
        ll.addWidget(sbox)
        box = QGroupBox("Способ прогноза")
        form = QFormLayout(box)
        for s, attr in FORECAST_FIELDS:
            self._add_field(form, s, attr)
        ll.addWidget(box)
        ll.addWidget(QLabel("Режим «По таблице»: Qж в % от запускного дебита по месяцам. Пустые обводнённость "
                            "и Рзаб — как в предыдущем месяце (в 1-м — как до ОПЗ). При изменении Рзаб Qж "
                            "пересчитывается пропорционально депрессии. Добыча без ОПЗ падает по экспоненте "
                            "с темпом выше (0 — по истории)."))
        ll.itemAt(ll.count() - 1).widget().setWordWrap(True)
        b_fill = QPushButton("Заполнить по экспоненте")
        b_fill.clicked.connect(self.fill_forecast_exp)
        self.fc_table = Table([("Месяц", "month", "int"), ("Qж, % от\nзапускного", "q_pct", "float"),
                               ("Обв., %\n(необяз.)", "water_cut", "optfloat"),
                               ("Рзаб, атм\n(необяз.)", "p_bhp", "optfloat")], extra_buttons=[b_fill])
        self.fc_table.table.horizontalHeader().setDefaultSectionSize(95)
        ll.addWidget(self.fc_table, 1)
        sp.addWidget(left)
        right = QWidget()
        self.fc_chart_layout = QVBoxLayout(right)
        self.fc_chart_layout.setContentsMargins(0, 0, 0, 0)
        self.fc_msg = QLabel("")
        self.fc_msg.setWordWrap(True)
        self.fc_msg.setStyleSheet("color:#9B1B30")
        self.fc_chart_layout.addWidget(self.fc_msg)
        sp.addWidget(right)
        sp.setSizes([470, 800])
        self.fc_panel = ChartPanel()
        self.fc_chart_layout.addWidget(self.fc_panel, 1)
        self._fc_timer = QTimer(self)
        self._fc_timer.setSingleShot(True)
        self._fc_timer.setInterval(600)
        self._fc_timer.timeout.connect(self.refresh_forecast_chart)
        self.fc_table.table.itemChanged.connect(lambda *_: self._fc_timer.start())
        self.fc_table.table.model().rowsRemoved.connect(lambda *_: self._fc_timer.start())
        self.fields[("design", "forecast_mode")].currentIndexChanged.connect(lambda *_: self._fc_timer.start())
        for key in (("design", "forecast_decline"), ("design", "forecast_months")):
            self.fields[key].editingFinished.connect(self._fc_timer.start)
        self.tabs.currentChanged.connect(
            lambda i: self._fc_timer.start() if self.tabs.widget(i) is sp else None)
        self._fc_tab = sp
        return sp

    def update_dependencies(self):
        """Активны только поля, относящиеся к выбранным режимам."""
        for sw, opts in DEPENDS.items():
            box = self.fields[sw]
            cur = box.currentData()
            for val, keys in opts.items():
                for key in keys:
                    ed = self.fields[key]
                    on = val == cur
                    ed.setEnabled(on)
                    ed.setToolTip("" if on else f"Не используется в режиме «{box.currentText()}»")
                    form = ed.parentWidget().layout()
                    if isinstance(form, QFormLayout) and form.labelForField(ed) is not None:
                        form.labelForField(ed).setEnabled(on)
        skin_calc = self.fields[("design", "skin_after_mode")].currentData() == "calc"
        self.ports.set_column_enabled("skin_frac", skin_calc,
                                      "Используется только в режиме «Скин после ОПЗ: расчёт по доле промытой трещины»")
        self.fc_table.set_enabled(self.fields[("design", "forecast_mode")].currentData() == "table")

    def fill_start_from_calc(self):
        def go():
            p = self.collect()
            mode = p.design.start_mode
            p.design.start_mode = "calc"
            try:
                pr = calc.productivity(p)
            finally:
                p.design.start_mode = mode
            vals = {"start_q_liq": round(pr.q_liq_after, 1), "start_q_oil": round(pr.q_oil_after, 2)}
            for attr, v in vals.items():
                self.fields[("design", attr)].setText(_fmt(float(v)))
            for attr in ("start_kprod", "start_skin", "start_water_cut", "start_p_bhp"):
                self.fields[("design", attr)].clear()
            box = self.fields[("design", "start_mode")]
            box.setCurrentIndex(box.findData("manual"))
            self._fc_timer.start()
        self._guard(go)

    def fill_forecast_exp(self):
        def go():
            p = self.collect()
            dec, src = calc.base_decline(p)
            months = int(p.design.forecast_months or 12)
            self.fc_table.set_rows(calc.exp_table(dec, months))
            box = self.fields[("design", "forecast_mode")]
            box.setCurrentIndex(box.findData("table"))
            self.statusBar().showMessage(f"Таблица заполнена: падение {dec * 100:.1f} %/мес ({src})")
        self._guard(go)

    def refresh_forecast_chart(self):
        if self.tabs.currentWidget() is not self._fc_tab:
            return
        try:
            p = self.collect()
            r = calc.run(p)
            fig = charts.forecast_chart(r)
            pr = r.prod
            self.start_info.setText(
                f"Расчёт по Дюпюи: Qж {pr.calc_q_liq:.1f} м3/сут, Qн {pr.calc_q_oil:.2f} т/сут."
                + (f" Итог: Qж {pr.q_liq_after:.1f}, Qн {pr.q_oil_after:.2f}, Кпрод {pr.j_after:.3f}, "
                   f"скин {pr.skin_after:+.1f}{' (экв.)' if pr.skin_equivalent else ''}." if pr.manual else "")
                + "".join(f"\n⚠ {n}" for n in pr.notes))
            self.fc_msg.setText(f"Доп. добыча нефти за {len(r.forecast.rows)} мес.: "
                                f"{r.forecast.extra_oil_total:.0f} т")
        except Exception as e:
            self.fc_msg.setText(f"Предпросмотр недоступен: {e}")
            return
        self.fc_panel.set_figure(fig)

    def _history_tab(self):
        sp = QSplitter()
        self.history.table.horizontalHeader().setDefaultSectionSize(85)
        sp.addWidget(self.history)
        right = QWidget()
        self.hist_chart_layout = QVBoxLayout(right)
        self.hist_chart_layout.setContentsMargins(0, 0, 0, 0)
        sp.addWidget(right)
        sp.setSizes([560, 760])
        self.hist_panel = ChartPanel()
        self.hist_chart_layout.addWidget(self.hist_panel)
        self._hist_timer = QTimer(self)
        self._hist_timer.setSingleShot(True)
        self._hist_timer.setInterval(500)
        self._hist_timer.timeout.connect(self.refresh_history_chart)
        self.history.table.itemChanged.connect(lambda *_: self._hist_timer.start())
        self.history.table.model().rowsRemoved.connect(lambda *_: self._hist_timer.start())
        return sp

    def refresh_history_chart(self):
        try:
            rows = self.history.rows(HistoryRow)
        except ValueError as e:
            self.statusBar().showMessage(f"История: {e}")
            return
        fig = charts.work_chart(rows)
        self.hist_panel.set_figure(fig)

    def _survey_tab(self):
        sp = QSplitter()
        self.survey.table.horizontalHeader().setDefaultSectionSize(90)
        sp.addWidget(self.survey)
        right = QWidget()
        self.survey_chart_layout = QVBoxLayout(right)
        self.survey_chart_layout.setContentsMargins(0, 0, 0, 0)
        sp.addWidget(right)
        sp.setSizes([360, 900])
        self.survey_panel = ChartPanel()
        self.survey_chart_layout.addWidget(self.survey_panel)
        self._survey_timer = QTimer(self)
        self._survey_timer.setSingleShot(True)
        self._survey_timer.setInterval(500)
        self._survey_timer.timeout.connect(self.refresh_survey_chart)
        for t in (self.survey.table, self.ports.table):
            t.itemChanged.connect(lambda *_: self._survey_timer.start())
            t.model().rowsRemoved.connect(lambda *_: self._survey_timer.start())
        return sp

    def refresh_survey_chart(self):
        """Перерисовать геометрию ствола по текущей таблице (ошибочные ячейки не мешают)."""
        try:
            rows = self.survey.rows(SurveyRow)
        except ValueError as e:
            self.statusBar().showMessage(f"Инклинометрия: {e}")
            return
        try:
            ports = self.ports.rows(Port)
        except ValueError:
            ports = []
        try:
            funnel = _num(self.fields[("construction", "funnel_md")].text()) or 0.0
        except ValueError:
            funnel = 0.0
        fig = charts.survey_chart(rows, ports, funnel)
        self.survey_panel.set_figure(fig)

    def _results_tab(self):
        w = QWidget()
        lay = QHBoxLayout(w)
        sp = QSplitter()
        self.summary = QTextBrowser()
        sp.addWidget(self.summary)
        right = QWidget()
        rl = QVBoxLayout(right)
        self.chart_box = QComboBox()
        self.chart_box.currentIndexChanged.connect(self.show_chart)
        rl.addWidget(self.chart_box)
        self.res_panel = ChartPanel()
        rl.addWidget(self.res_panel, 1)
        sp.addWidget(right)
        sp.setSizes([480, 800])
        lay.addWidget(sp)
        self._charts = []
        return w

    # ------------------------------------------------------------ binding
    def populate(self):
        p = self.project
        for (s, attr), ed in self.fields.items():
            v = getattr(getattr(p, s), attr)
            if isinstance(ed, QComboBox):
                i = ed.findData(v)
                ed.setCurrentIndex(max(0, i))
            else:
                ed.setText(_fmt(v))
        self.ports.set_rows(p.ports)
        self.history.set_rows(p.history)
        self.survey.set_rows(p.survey)
        self.fc_table.set_rows(p.forecast_table)
        self.update_dependencies()
        self.notes.setPlainText(p.notes)
        self.refresh_survey_chart()
        self.refresh_history_chart()
        self._update_title()

    def collect(self) -> Project:
        p = self.project
        errs = []
        for (s, attr), ed in self.fields.items():
            obj = getattr(p, s)
            cur = getattr(obj, attr)
            if isinstance(ed, QComboBox):
                setattr(obj, attr, ed.currentData())
                continue
            text = ed.text()
            try:
                if (s, attr) in io_excel.OPTIONAL_FIELDS:
                    setattr(obj, attr, _num(text))
                elif isinstance(cur, bool):
                    setattr(obj, attr, text.strip().lower() in ("да", "1", "true"))
                elif isinstance(cur, int):
                    setattr(obj, attr, int(_num(text) or 0))
                elif isinstance(cur, float):
                    setattr(obj, attr, _num(text) or 0.0)
                else:
                    setattr(obj, attr, text.strip())
            except ValueError:
                errs.append(f"«{text}» — не число ({attr})")
        if errs:
            raise ValueError("\n".join(errs))
        p.ports = self.ports.rows(Port)
        p.history = self.history.rows(HistoryRow)
        p.survey = self.survey.rows(SurveyRow)
        p.forecast_table = self.fc_table.rows(ForecastPoint)
        p.notes = self.notes.toPlainText()
        return p

    def _update_title(self):
        name = os.path.basename(self.path) if self.path else "новый проект"
        self.setWindowTitle(f"{rt.APP_NAME} — {name}")

    # ------------------------------------------------------------ actions
    def _guard(self, fn):
        try:
            return fn()
        except Exception as e:  # показываем пользователю, а не падаем
            QMessageBox.critical(self, rt.APP_NAME, str(e) or traceback.format_exc())
            return None

    def new_project(self):
        self.project, self.path, self.result = Project(), None, None
        self.populate()
        self.summary.clear()

    def open_project(self):
        path, _ = QFileDialog.getOpenFileName(self, "Открыть проект", "", FILE_FILTER)
        if path:
            self.load_path(path)

    def load_path(self, path):
        def go():
            self.project = Project.load(path)
            self.path = path
            self.populate()
            self.statusBar().showMessage(f"Открыт {path}")
        self._guard(go)

    def save_project(self):
        if not self.path:
            return self.save_project_as()

        def go():
            self.collect().save(self.path)
            self.statusBar().showMessage(f"Сохранено: {self.path}")
        self._guard(go)

    def save_project_as(self):
        w = self.project.well
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить проект", f"{w.well or 'проект'}.acp",
                                              FILE_FILTER)
        if path:
            if not path.lower().endswith(".acp"):
                path += ".acp"
            self.path = path
            self._update_title()
            self.save_project()

    def import_template(self):
        path, _ = QFileDialog.getOpenFileName(self, "Загрузить шаблон Excel", "", XLSX_FILTER)
        if not path:
            return

        def go():
            self.collect()
            self.project = io_excel.import_template(path, self.project)
            self.populate()
            self.statusBar().showMessage(f"Загружено из {path}")
        self._guard(go)

    def export_template(self):
        path, _ = QFileDialog.getSaveFileName(self, "Создать шаблон Excel", "шаблон_AcidClean.xlsx",
                                              XLSX_FILTER)
        if path:
            self._guard(lambda: (self.collect(), io_excel.export_template(self.project, path),
                                 self.statusBar().showMessage(f"Шаблон сохранён: {path}")))

    def import_history(self):
        path, _ = QFileDialog.getOpenFileName(self, "История эксплуатации (МЭР)", "", XLSX_FILTER)
        if not path:
            return

        def go():
            rows = io_excel.import_history(path)
            if not rows:
                raise ValueError("Не найден лист с заголовками «Дата», «Рзаб/забойное», «нефть», "
                                 "«жидкость», «обводнённость»")
            self.history.set_rows(rows)
            self.refresh_history_chart()
            self.statusBar().showMessage(f"Загружено строк истории: {len(rows)}")
        self._guard(go)

    def import_survey(self):
        path, _ = QFileDialog.getOpenFileName(self, "Инклинометрия", "", XLSX_FILTER)
        if not path:
            return

        def go():
            rows = io_excel.import_survey(path)
            if not rows:
                raise ValueError("Не найден лист с заголовками «Глубина», «Зенит», «Азимут»")
            self.survey.set_rows(rows)
            self.refresh_survey_chart()
            self.statusBar().showMessage(f"Загружено замеров инклинометрии: {len(rows)}")
        self._guard(go)

    def run_calc(self):
        def go():
            p = self.collect()
            self.result = calc.run(p)
            self.show_results()
            self.tabs.setCurrentIndex(self.tabs.count() - 1)
            self.statusBar().showMessage("Расчёт выполнен")
            return True
        return self._guard(go)

    def export_report(self, kind):
        if not self.run_calc():
            return
        w = self.project.well
        default = f"ОПЗ_{w.well}_{w.pad}.{kind}".replace(" ", "_")
        flt = {"pdf": "PDF (*.pdf)", "xlsx": "Excel (*.xlsx)", "docx": "Word (*.docx)"}[kind]
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить отчёт", default, flt)
        if not path:
            return
        if not path.lower().endswith("." + kind):
            path += "." + kind

        def go():
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                if kind == "pdf":
                    report_pdf.build_pdf(self.project, self.result, path)
                elif kind == "docx":
                    report_docx.build_docx(self.project, self.result, path)
                else:
                    report_xlsx.build_xlsx(self.project, self.result, path)
            finally:
                QApplication.restoreOverrideCursor()
            self.statusBar().showMessage(f"Отчёт сохранён: {path}")
            if QMessageBox.question(self, rt.APP_NAME, f"Отчёт сохранён:\n{path}\n\nОткрыть?") == \
                    QMessageBox.StandardButton.Yes:
                if sys.platform.startswith("win"):
                    os.startfile(path)  # noqa: S606
        self._guard(go)

    # ------------------------------------------------------------ results
    def show_results(self):
        p, r = self.project, self.result

        def table(head, rows):
            h = "".join(f"<th>{x}</th>" for x in head)
            b = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows)
            return (f"<table border=1 cellspacing=0 cellpadding=3 style='border-collapse:collapse'>"
                    f"<tr style='background:#F3E6E8'>{h}</tr>{b}</table>")

        html = [f"<h2 style='color:#9B1B30'>Результаты: скв. {p.well.well} куст {p.well.pad}</h2>"]
        if r.warnings:
            html.append("<p style='color:#B00020'><b>Предупреждения:</b><br>" +
                        "<br>".join(r.warnings) + "</p>")
        head, rows = rt.table_results(r)
        html += ["<h3>Результаты обработки</h3>", table(head, rows)]
        head, rows = rt.table_fractures(p, r)
        html += ["<h3>Трещины и объёмы ГКС</h3>", table(head, rows)]
        head, rows = rt.table_plan(p, r)
        html += ["<h3>План закачки</h3>", table(head, rows)]
        head, rows = rt.table_pumping(r)
        html += ["<h3>Давления закачки</h3>", table(head, rows)]
        html += ["<h3>Заключение</h3><ul>"] + [f"<li>{t}</li>" for t in rt.conclusions(p, r)] + ["</ul>"]
        self.summary.setHtml("".join(html))
        self._charts = charts.all_charts(r, p.reservoir.frac_pressure)
        self.chart_box.blockSignals(True)
        self.chart_box.clear()
        for _, title, _ in self._charts:
            self.chart_box.addItem(title)
        self.chart_box.blockSignals(False)
        self.show_chart(0)

    def show_chart(self, i):
        if not self._charts or i < 0:
            return
        self.res_panel.set_figure(self._charts[i][2])

    def edit_colors(self):
        dlg = ColorDialog(self)
        if dlg.exec():
            data = settings.load()
            data["colors"] = dlg.colors()
            try:
                settings.save(data)
            except OSError as e:
                QMessageBox.warning(self, rt.APP_NAME, f"Не удалось сохранить настройки: {e}")
            charts.reset_palette()
            charts.set_palette(dlg.colors())
            self.redraw_charts()

    def redraw_charts(self):
        self.refresh_survey_chart()
        self.refresh_history_chart()
        self._fc_timer.start()
        if self.result is not None:
            i = self.chart_box.currentIndex()
            self.show_results()
            self.chart_box.setCurrentIndex(max(0, i))

    def about(self):
        box = QMessageBox(self)
        box.setWindowTitle(rt.APP_NAME)
        try:
            box.setIconPixmap(QPixmap(asset("logo.png")).scaledToWidth(160))
        except Exception:
            pass
        box.setText(f"<b>{rt.APP_NAME}</b><br>Расчёт дизайна многостадийной ОПЗ (МОПЗ) "
                    "по трещинам ГРП.<br><br>Методика: объём и поровый объём закреплённой трещины, "
                    "глубина проникновения ГКС, скин-фактор, формула Дюпюи, прогноз на 1 год.")
        box.exec()


class ColorDialog(QDialog):
    """Настройка цветов графиков. Применяется к интерфейсу и отчётам, хранится в профиле."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Цвета графиков")
        self._colors = dict(charts.PALETTE)
        self.buttons = {}
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Цвета применяются к графикам в программе и в отчётах PDF / DOCX / XLSX."))
        form = QFormLayout()
        for key, (label, _) in charts.PALETTE_SPEC.items():
            b = QPushButton()
            b.setFixedWidth(110)
            b.clicked.connect(lambda _=False, k=key: self.pick(k))
            self.buttons[key] = b
            form.addRow(label + ":", b)
        lay.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel |
                              QDialogButtonBox.StandardButton.RestoreDefaults)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        bb.button(QDialogButtonBox.StandardButton.RestoreDefaults).setText("По умолчанию")
        bb.button(QDialogButtonBox.StandardButton.RestoreDefaults).clicked.connect(self.defaults)
        lay.addWidget(bb)
        self._paint()

    def _paint(self):
        for key, b in self.buttons.items():
            col = QColor(self._colors[key])
            text = "#FFFFFF" if col.lightness() < 128 else "#000000"
            b.setText(col.name().upper())
            b.setStyleSheet(f"background:{col.name()}; color:{text}; border:1px solid #888; padding:3px")

    def pick(self, key):
        col = QColorDialog.getColor(QColor(self._colors[key]), self, charts.PALETTE_SPEC[key][0])
        if col.isValid():
            self._colors[key] = col.name()
            self._paint()

    def defaults(self):
        self._colors = {k: v[1] for k, v in charts.PALETTE_SPEC.items()}
        self._paint()

    def colors(self):
        return dict(self._colors)


def main(argv=None):
    settings.apply_palette()
    app = QApplication(argv or sys.argv)
    app.setApplicationName(rt.APP_NAME)
    win = MainWindow()
    args = (argv or sys.argv)[1:]
    if args and os.path.exists(args[0]):
        win.load_path(args[0])
    win.show()
    return app.exec()
