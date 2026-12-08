#!/usr/bin/env python3
"""Native GTK dashboard and GNOME power indicator. Only reads PSU telemetry."""
import collections
import ctypes
import ctypes.util
import datetime as dt
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import gi
gi.require_version('Gtk', '3.0')
from gi.repository import Gtk, Gdk, Gio, GLib
import cairo

from monitor_core import (APP_ID, APP_DIR, CACHE_DIR, CONFIG_DIR, DATA_DIR, AUTOSTART,
                          TZ, Store, Sampler, atomic_json, load_settings, set_autostart,
                          persistent_access_installed)


def label(text='', css=None, align=0):
    widget = Gtk.Label(label=text, xalign=align)
    if css:
        widget.get_style_context().add_class(css)
    return widget


def box(vertical=True, spacing=8, css=None):
    widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL, spacing=spacing)
    if css:
        widget.get_style_context().add_class(css)
    return widget


def button(text, callback, css='quiet-button'):
    widget = Gtk.Button(label=text)
    widget.get_style_context().add_class(css)
    widget.connect('clicked', lambda *_: callback())
    return widget


class Indicator:
    """Use the system's native Ayatana library; GI typelib is optional."""
    def __init__(self, app):
        name = ctypes.util.find_library('ayatana-appindicator3')
        if not name:
            raise RuntimeError('Native Ayatana AppIndicator library is not installed')
        self.lib = ctypes.CDLL(name)
        specs = {'app_indicator_new': ([ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int], ctypes.c_void_p),
                 'app_indicator_set_status': ([ctypes.c_void_p, ctypes.c_int], None),
                 'app_indicator_set_menu': ([ctypes.c_void_p, ctypes.c_void_p], None),
                 'app_indicator_set_label': ([ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p], None),
                 'app_indicator_set_title': ([ctypes.c_void_p, ctypes.c_char_p], None)}
        for key, (args, result) in specs.items():
            function = getattr(self.lib, key)
            function.argtypes, function.restype = args, result
        self.ptr = self.lib.app_indicator_new(b'msi-psu-monitor', str(APP_DIR / 'msi-psu-monitor.svg').encode(), 0)
        if not self.ptr:
            raise RuntimeError('Cannot create native power indicator')
        self.lib.app_indicator_set_title(self.ptr, 'MSI 电源监控'.encode())
        self.menu = Gtk.Menu()
        self.details = Gtk.MenuItem(label='等待电源数据…')
        self.details.set_sensitive(False)
        self.menu.append(self.details)
        self.menu.append(Gtk.SeparatorMenuItem())
        for title, action in [('打开监控面板', app.show_window), ('隐藏窗口 / 后台运行', app.hide_window)]:
            item = Gtk.MenuItem(label=title)
            item.connect('activate', lambda _, callback=action: callback())
            self.menu.append(item)
        self.menu.append(Gtk.SeparatorMenuItem())
        self.start = Gtk.CheckMenuItem(label='开机自启（登录后）')
        self.start.set_active(AUTOSTART.exists())
        self.start.connect('toggled', lambda item: app.change_autostart(item.get_active()))
        self.menu.append(self.start)
        quit_item = Gtk.MenuItem(label='退出监控')
        quit_item.connect('activate', lambda *_: app.stop())
        self.menu.append(quit_item)
        self.menu.show_all()
        pointer = ctypes.pythonapi.PyCapsule_GetPointer
        pointer.argtypes = [ctypes.py_object, ctypes.c_char_p]
        pointer.restype = ctypes.c_void_p
        self.lib.app_indicator_set_menu(self.ptr, pointer(self.menu.__gpointer__, None))
        self.lib.app_indicator_set_status(self.ptr, 1)  # ACTIVE
        self.set_label('— W')

    def set_label(self, text):
        self.lib.app_indicator_set_label(self.ptr, text.encode(), b'0000 W')

    def update(self, sample):
        if sample.get('connected'):
            power = sample['output_power_w']
            self.set_label(f'{power:.0f} W')
            self.details.set_label(f'{power:.0f} W  ·  {sample["temperature_c"]:.0f}°C  ·  {sample["fan_rpm"]:.0f} RPM')
        else:
            self.set_label('离线')
            self.details.set_label('电源未连接或无法读取')

    def close(self):
        self.lib.app_indicator_set_status(self.ptr, 0)


class Chart(Gtk.DrawingArea):
    def __init__(self, weekly=False):
        super().__init__()
        self.weekly, self.points = weekly, []
        self.set_size_request(260, 150)
        self.connect('draw', self.draw_chart)

    def draw_chart(self, widget, cr):
        width, height = self.get_allocated_width(), self.get_allocated_height()
        left, right, top, bottom = 43, width - 12, 16, height - 28
        if right <= left or bottom <= top:
            return
        values = [point[1] for point in self.points]
        ceiling = max(0.001 if self.weekly else 100, max(values, default=0) * 1.2)
        if not self.weekly:
            ceiling = max(100, int(ceiling / 100 + 1) * 100)
        cr.select_font_face('sans-serif', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(10)
        for i in range(5):
            y = bottom - (bottom - top) * i / 4
            cr.set_source_rgba(.42, .48, .58, .22)
            cr.set_line_width(1)
            cr.move_to(left, y); cr.line_to(right, y); cr.stroke()
            cr.set_source_rgb(.43, .49, .57)
            cr.move_to(1, y + 3)
            value = ceiling * i / 4
            cr.show_text(f'{value:.3f}' if self.weekly else f'{value:.0f}')
        if not self.points:
            cr.move_to(left + 12, (top + bottom) / 2)
            cr.show_text('Waiting for readings')
            return
        count = len(self.points)
        if self.weekly:
            step = (right - left) / max(1, count)
            for i, (name, value) in enumerate(self.points):
                x = left + step * (i + .18)
                h = max(0, value / ceiling * (bottom - top))
                cr.set_source_rgb(.95, .14, .28)
                cr.rectangle(x, bottom - h, step * .64, h); cr.fill()
                cr.set_source_rgb(.43, .49, .57)
                cr.move_to(x, bottom + 18); cr.show_text(str(name)[5:])
        else:
            start, end = self.points[0][0], self.points[-1][0]
            span = max(end - start, 1)
            coords = [(left + (stamp - start) / span * (right - left), bottom - value / ceiling * (bottom - top)) for stamp, value in self.points]
            cr.move_to(coords[0][0], bottom)
            for x, y in coords:
                cr.line_to(x, y)
            cr.line_to(coords[-1][0], bottom); cr.close_path()
            cr.set_source_rgba(.95, .14, .28, .10); cr.fill()
            cr.set_source_rgb(.95, .14, .28); cr.set_line_width(2)
            for i, (x, y) in enumerate(coords):
                (cr.move_to if i == 0 else cr.line_to)(x, y)
            cr.stroke()
            cr.set_source_rgb(.43, .49, .57)
            cr.move_to(left, bottom + 18); cr.show_text('W')
            cr.move_to(max(left + 20, right - 60), bottom + 18); cr.show_text('LIVE')

    def update(self, points):
        self.points = list(points)
        self.queue_draw()


class Connector(Gtk.DrawingArea):
    def __init__(self):
        super().__init__()
        self.set_size_request(180, 75)
        self.connect('draw', self.draw_connector)

    def draw_connector(self, widget, cr):
        w = self.get_allocated_width()
        x = (w - 166) / 2
        cr.set_source_rgb(.37, .42, .49); cr.set_line_width(2)
        cr.rectangle(x, 19, 166, 49); cr.stroke()
        cr.rectangle(x + 59, 9, 48, 10); cr.stroke()
        for row in range(2):
            for pin in range(6):
                px, py = x + 7 + pin * 26, 25 + row * 20
                cr.rectangle(px, py, 18, 15); cr.stroke()
                cr.set_source_rgb(.48, .55, .64)
                cr.rectangle(px + 5, py + 4, 8, 7); cr.fill()
                cr.set_source_rgb(.37, .42, .49)


class Monitor(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.add_main_option('background', 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE, 'Start hidden with panel indicator', None)
        self.add_main_option('quit', 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE, 'Quit the running monitor', None)
        self.add_main_option('screenshot', 0, GLib.OptionFlags.NONE, GLib.OptionArg.STRING, 'Save dashboard screenshot', 'PATH')
        self.window = None
        self.latest = None
        self.points = collections.deque(maxlen=600)
        self.settings = load_settings()
        self.stopping = False

    def do_startup(self):
        Gtk.Application.do_startup(self)
        self.hold()
        provider = Gtk.CssProvider()
        provider.load_from_path(str(APP_DIR / 'monitor.css'))
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        Gtk.Window.set_default_icon_from_file(str(APP_DIR / 'msi-psu-monitor.svg'))
        self.store = Store(DATA_DIR / 'telemetry.sqlite3')
        self.indicator = Indicator(self)
        self.worker = Sampler(self.store, lambda sample: GLib.idle_add(self.received, sample), self.settings['interval'])
        self.worker.start()
        GLib.timeout_add_seconds(1, self.check_stale)

    def do_command_line(self, command):
        options = command.get_options_dict().end().unpack()
        if options.get('quit'):
            self.stop()
        elif not options.get('background'):
            self.show_window()
        if options.get('screenshot'):
            path = options['screenshot']
            GLib.timeout_add(1800, self.screenshot, str(path))
        return 0

    def do_activate(self):
        self.show_window()

    def show_window(self):
        if self.window is None:
            self.build_window()
        self.window.show_all()
        self.window.deiconify()
        if self.latest:
            self.received(self.latest, append=False)
        self.window.present()

    def hide_window(self):
        if self.window:
            self.window.hide()

    def build_window(self):
        self.window = Gtk.ApplicationWindow(application=self, title='MSI PSU Monitor — MPG Ai1300TS')
        self.window.set_wmclass(APP_ID, APP_ID)
        self.window.set_default_size(1340, 860)
        self.window.connect('delete-event', lambda *_: (self.hide_window(), True)[1])
        outer = box(spacing=0)
        self.window.add(outer)
        header = box(False, 18, 'header')
        header.pack_start(label('ϟ  MSI PSU MONITOR', 'brand'), False, False, 0)
        header.pack_start(label('MPG Ai1300TS PCIE5  /  电源实时监控', 'subtle'), True, True, 10)
        self.status = label('正在连接…', 'status')
        header.pack_end(self.status, False, False, 0)
        outer.pack_start(header, False, False, 0)
        body = box(False, 0)
        outer.pack_start(body, True, True, 0)
        side = box(spacing=9, css='sidebar'); side.set_size_request(172, -1)
        side.pack_start(label('POWER SUPPLY', 'side-title'), False, False, 8)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        group = None
        for name, text in [('dashboard', '▦   实时监控'), ('history', '▤   历史记录'), ('settings', '⚙   应用设置')]:
            nav = Gtk.RadioButton.new_with_label_from_widget(group, text)
            if group is None:
                group = nav
            nav.set_mode(False); nav.get_style_context().add_class('nav')
            nav.connect('toggled', lambda widget, key=name: self.stack.set_visible_child_name(key) if widget.get_active() else None)
            side.pack_start(nav, False, False, 0)
        side.pack_start(label(''), True, True, 0)
        side.pack_start(label('1300 W\nATX 3.1 · PCIe 5.1', 'subtle'), False, False, 12)
        side.pack_start(button('隐藏到顶栏', self.hide_window), False, False, 0)
        side.pack_start(button('退出监控', self.stop), False, False, 0)
        body.pack_start(side, False, False, 0)
        scroll = Gtk.ScrolledWindow(); scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.stack); body.pack_start(scroll, True, True, 0)
        self.metrics, self.pins, self.rails = {}, [], []
        self.stack.add_named(self.dashboard(), 'dashboard')
        self.stack.add_named(self.history_page(), 'history')
        self.stack.add_named(self.settings_page(), 'settings')
        self.stack.set_visible_child_name('dashboard')

    def page(self, title, subtitle):
        page = box(spacing=18)
        page.set_border_width(26)
        page.pack_start(label(title, 'page-title'), False, False, 0)
        page.pack_start(label(subtitle, 'subtle'), False, False, 0)
        return page

    def metric(self, key, title, unit, foot=None):
        card = box(css='card')
        card.pack_start(label(title, 'card-title'), False, False, 0)
        row = box(False, 6)
        value = label('—', 'value'); self.metrics[key] = value
        row.pack_start(value, False, False, 0)
        row.pack_start(label(unit, 'metric-unit'), False, False, 0)
        card.pack_start(row, True, True, 8)
        if foot:
            small = label(foot, 'micro'); self.metrics[key + '_foot'] = small
            card.pack_start(small, False, False, 0)
        return card

    def dashboard(self):
        page = self.page('Power Supply Unit · MPG Ai1300TS PCIE5', '实时查看供电接口、输出功率与电源运行状态')
        self.error = label('', 'error-banner'); self.error.set_line_wrap(True); self.error.set_no_show_all(True)
        page.pack_start(self.error, False, False, 0)
        top = Gtk.Grid(column_spacing=16, row_spacing=16, column_homogeneous=True)
        connectors = box(css='card')
        connectors.pack_start(label('GPU 供电监测  ·  12V-2x6', 'card-title'), False, False, 0)
        groups = box(False, 20)
        for c in range(2):
            area = box()
            area.pack_start(label(f'接口 {c + 1}', 'connector-title', .5), False, False, 0)
            power = label('≈ — W', 'connector-power', .5)
            power.set_tooltip_text('功耗估算 = 该接口 6 路实测电流之和 × 标称 12 V；并非独立功率寄存器读数。')
            self.metrics[f'connector_power{c}'] = power
            area.pack_start(power, False, False, 0)
            area.pack_start(label('功耗估算 · 标称 12V', 'micro', .5), False, False, 0)
            area.pack_start(Connector(), False, False, 0)
            pins = Gtk.Grid(column_homogeneous=True, column_spacing=3, row_spacing=8)
            values = []
            for i in range(6):
                pins.attach(label(str(i + 1), 'micro', .5), i, 0, 1, 1)
                item = label('—', 'pin-value', .5); pins.attach(item, i, 1, 1, 1); values.append(item)
            self.pins.append(values)
            area.pack_start(pins, False, False, 0)
            total = label('合计 — A', 'subtle', .5); self.metrics[f'connector{c}'] = total
            area.pack_start(total, False, False, 4)
            groups.pack_start(area, True, True, 0)
        connectors.pack_start(groups, True, True, 8)
        self.connector_status = label('●  等待遥测', 'normal', .5)
        connectors.pack_start(self.connector_status, False, False, 4)
        top.attach(connectors, 0, 0, 2, 2)
        top.attach(self.metric('power', 'Output Wattage · 输出功率', 'W', '平均功率 — W'), 2, 0, 1, 1)
        top.attach(self.metric('efficiency', 'PSU Efficiency · 效率', '%', '平均效率 — %'), 3, 0, 1, 1)
        top.attach(self.metric('temperature', 'Temperature · 电源温度', '°C'), 2, 1, 1, 1)
        top.attach(self.metric('fan', 'Fan Speed · 风扇转速', 'RPM', '实时风扇遥测'), 3, 1, 1, 1)
        page.pack_start(top, False, False, 0)
        lower = Gtk.Grid(column_spacing=16, row_spacing=16, column_homogeneous=True)
        activity = box(css='card')
        activity.pack_start(label('本地累计记录', 'card-title'), False, False, 0)
        for key, text in [('today', '今日用电'), ('total', '累计用电'), ('runtime', '有效监测时长')]:
            activity.pack_start(label(text, 'micro'), False, False, 2)
            value = label('—', 'value-small'); self.metrics[key] = value
            activity.pack_start(value, False, False, 0)
        lower.attach(activity, 0, 0, 1, 1)
        rails = box(css='card'); rails.pack_start(label('DC Output · 各路输出电流', 'card-title'), False, False, 0)
        for name in ('+12V', '+5V', '+3.3V'):
            row = box(False)
            row.pack_start(label(name, 'subtle'), True, True, 0)
            value = label('— A', 'value-small'); self.rails.append(value)
            row.pack_end(value, False, False, 0); rails.pack_start(row, True, True, 4)
        lower.attach(rails, 1, 0, 1, 1)
        live = box(css='card'); live.pack_start(label('实时总功率 · 最近 10 分钟', 'card-title'), False, False, 0)
        self.live_chart = Chart(); self.live_chart.set_size_request(300, 190)
        live.pack_start(self.live_chart, True, True, 0); lower.attach(live, 2, 0, 2, 1)
        page.pack_start(lower, True, True, 0)
        self.updated = label('每秒刷新 · 关闭窗口后继续后台监控，顶栏显示总输出功率', 'micro')
        page.pack_end(self.updated, False, False, 0)
        return page

    def history_page(self):
        page = self.page('历史记录', '用电量由本应用连续采集的输出功率积分得到；断开期间不估算')
        weekly = box(css='card'); weekly.pack_start(label('Weekly Consumption · 近 7 天输出电量（kWh）', 'card-title'), False, False, 0)
        self.week_chart = Chart(True); self.week_chart.set_size_request(600, 260)
        weekly.pack_start(self.week_chart, True, True, 0); page.pack_start(weekly, True, True, 0)
        history = box(css='card'); history.pack_start(label('最近 24 小时 · 分钟平均输出功率', 'card-title'), False, False, 0)
        self.history_chart = Chart(); self.history_chart.set_size_request(600, 220)
        history.pack_start(self.history_chart, True, True, 0); page.pack_start(history, True, True, 0)
        page.pack_start(label('从安装后开始记录，输出电量不等于墙插耗电量。', 'micro'), False, False, 0)
        return page

    def settings_page(self):
        page = self.page('应用设置', '采集与桌面集成')
        card = box(css='card')
        row = box(False, css='settings-row')
        row.pack_start(label('开机自启（登录桌面后在后台运行）'), True, True, 0)
        self.autostart_switch = Gtk.Switch(active=AUTOSTART.exists())
        self.autostart_switch.connect('notify::active', lambda item, _: self.change_autostart(item.get_active()))
        row.pack_end(self.autostart_switch, False, False, 0); card.pack_start(row, False, False, 0)
        row = box(False, css='settings-row'); row.pack_start(label('刷新间隔'), True, True, 0)
        interval = Gtk.ComboBoxText()
        for seconds in (1, 2, 5):
            interval.append(str(seconds), f'{seconds} 秒')
        interval.set_active_id(str(self.settings['interval']))
        interval.connect('changed', lambda item: self.change_interval(int(item.get_active_id())))
        row.pack_end(interval, False, False, 0); card.pack_start(row, False, False, 0)
        card.pack_start(label('关闭主窗口后继续运行；从顶栏菜单选择“退出监控”才会停止采集。', 'subtle'), False, False, 14)
        self.access_message = label('设备权限规则已安装，重启后继续生效。' if persistent_access_installed()
                                    else '重启后的设备访问需要安装一次持久权限规则。', 'subtle')
        self.access_message.set_line_wrap(True); card.pack_start(self.access_message, False, False, 8)
        card.pack_start(button('安装 / 修复设备访问权限', self.fix_access, 'accent-button'), False, False, 0)
        card.pack_start(button('打开数据文件夹', lambda: Gio.AppInfo.launch_default_for_uri(DATA_DIR.as_uri(), None)), False, False, 10)
        page.pack_start(card, False, False, 0)
        page.pack_start(label('MSI PSU Monitor 1.1\n适配 MPG Ai1300TS PCIE5 · Linux\n独立监控应用 · 不修改风扇模式或电源设置', 'subtle'), False, False, 12)
        return page

    def change_interval(self, interval):
        self.settings['interval'] = interval
        self.worker.interval = interval
        atomic_json(CONFIG_DIR / 'settings.json', self.settings)

    def change_autostart(self, enabled):
        set_autostart(enabled)
        if self.indicator.start.get_active() != enabled:
            self.indicator.start.set_active(enabled)
        if self.window and self.autostart_switch.get_active() != enabled:
            self.autostart_switch.set_active(enabled)

    def fix_access(self):
        if shutil.which('gnome-terminal'):
            self.access_message.set_text('请在打开的终端中输入 sudo 密码，安装这台电源的访问权限规则。')
            command = ['gnome-terminal', '--wait', '--title=MSI 电源监控 · 设备权限安装', '--',
                       '/bin/bash', str(APP_DIR / 'device_access_terminal.sh'), str(os.getuid())]
        else:
            self.access_message.set_text('请在系统认证窗口中授权安装这台电源的设备权限规则。')
            command = ['/usr/bin/pkexec', '/usr/bin/python3', str(APP_DIR / 'install_device_access.py'), '--uid', str(os.getuid())]
        self.permission_process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        GLib.timeout_add(500, self.check_access_install)

    def check_access_install(self):
        result = self.permission_process.poll()
        if result is None:
            return True
        self.access_message.set_text('设备权限规则已安装，重启后继续生效。' if result == 0 else '权限规则未安装。可再次点击并完成系统认证。')
        return False

    def received(self, sample, append=True):
        if self.stopping:
            return False
        self.latest = sample
        self.indicator.update(sample)
        connected = sample.get('connected', False)
        if append and connected:
            self.points.append((sample['timestamp'], sample['output_power_w']))
        if not self.window:
            return False
        self.status.set_text('●  实时监测中' if connected else '●  连接中断')
        style = self.status.get_style_context()
        (style.remove_class if connected else style.add_class)('offline')
        self.error.set_visible(not connected)
        if not connected:
            self.error.set_text('无法读取电源，正在自动重连。请检查 USB 连接和设备访问权限。')
            for key in ('power', 'efficiency', 'temperature', 'fan'):
                self.metrics[key].set_text('—')
            for row in self.pins:
                for value in row:
                    value.set_text('—')
            for value in self.rails:
                value.set_text('— A')
            for key in ('connector0', 'connector1'):
                self.metrics[key].set_text('合计 — A')
            for key in ('connector_power0', 'connector_power1'):
                self.metrics[key].set_text('≈ — W')
            self.connector_status.set_text('●  等待重新连接')
            return False
        for key, field, fmt in [('power', 'output_power_w', '.0f'), ('efficiency', 'efficiency_percent', '.1f'), ('temperature', 'temperature_c', '.0f'), ('fan', 'fan_rpm', '.0f')]:
            self.metrics[key].set_text(format(sample[field], fmt))
        self.metrics['fan_foot'].set_text('风扇已停转' if sample['fan_rpm'] == 0 else '风扇运转中')
        for c, currents in enumerate(sample['gpu_pin_current_a']):
            for i, value in enumerate(currents):
                self.pins[c][i].set_text(f'{value:.2f}A')
            self.metrics[f'connector{c}'].set_text(f'合计 {sum(currents):.2f} A')
            self.metrics[f'connector_power{c}'].set_text(f'≈ {sample["connector_power_estimate_w"][c]:.1f} W')
        for widget, current in zip(self.rails, sample['rail_current_a']):
            widget.set_text(f'{current:.2f} A')
        self.connector_status.set_text('✓  两组接口电流已更新')
        summary = sample['summary']
        self.metrics['power_foot'].set_text(f'平均功率 {summary["average_power"]:.0f} W')
        self.metrics['efficiency_foot'].set_text(f'平均效率 {summary["average_efficiency"]:.1f} %')
        self.metrics['today'].set_text(f'{summary["today_kwh"]:.3f} kWh')
        self.metrics['total'].set_text(f'{summary["total_kwh"]:.3f} kWh')
        seconds = int(summary['valid_seconds'])
        self.metrics['runtime'].set_text(f'{seconds // 3600} h {seconds % 3600 // 60:02d} m')
        self.live_chart.update(self.points)
        self.week_chart.update([(item['day'], item['kwh']) for item in summary['days']])
        self.history_chart.update(self.store.history())
        stamp = dt.datetime.fromtimestamp(sample['timestamp'], TZ).strftime('%H:%M:%S')
        self.updated.set_text(f'更新于 {stamp}  ·  每 {self.settings["interval"]} 秒刷新  ·  关闭窗口后继续后台运行')
        self.window.set_title(f'{sample["output_power_w"]:.0f} W — MSI PSU Monitor · MPG Ai1300TS')
        return False

    def check_stale(self):
        if self.stopping:
            return False
        if self.latest and self.latest.get('connected') and time.time() - self.latest['timestamp'] > max(5, self.settings['interval'] * 3):
            self.received(dict(connected=False, timestamp=time.time(), error='Telemetry stale'), append=False)
        if self.window and persistent_access_installed():
            self.access_message.set_text('设备权限规则已安装，重启后继续生效。')
        return True

    def screenshot(self, path):
        self.show_window()
        win = self.window.get_window()
        if win:
            allocation = self.window.get_allocation()
            pixbuf = Gdk.pixbuf_get_from_window(win, 0, 0, allocation.width, allocation.height)
            pixbuf.savev(path, 'png', [], [])
        return False

    def stop(self):
        if self.stopping:
            return
        self.stopping = True
        self.worker.stop_event.set()
        self.indicator.close()
        self.quit()

    def do_shutdown(self):
        self.stopping = True
        self.worker.stop_event.set()
        self.worker.join(timeout=6)
        if not self.worker.is_alive():
            self.store.close()
        Gtk.Application.do_shutdown(self)


def main():
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(CACHE_DIR / 'monitor.log', maxBytes=500000, backupCount=2)
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    GLib.set_application_name('MSI 电源监控')
    app = Monitor()
    return app.run(sys.argv)


if __name__ == '__main__':
    sys.exit(main())
