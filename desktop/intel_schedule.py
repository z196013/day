"""Collection-only Windows schedule. It never starts a research cycle or calls a model."""

import json
import os
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

from scripts.research_transport import worker_command

from .intel_store import library
from .intelligence import collect
from .model import Cabinet
from .probes import apply_proxy

INSTALL = """
$ErrorActionPreference='Stop'
$name='DayResearchCabinet-Intelligence'
$user=[System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$exe=$env:DAY_CABINET_BINARY
$existing=Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
if($existing -and ($existing.Actions.Arguments -ne '--daily' -or
   [IO.Path]::GetFileName($existing.Actions.Execute) -ne [IO.Path]::GetFileName($exe))) {throw 'Task conflict'}
if ($env:DAY_CABINET_ENABLE -eq '1') {
 $action=New-ScheduledTaskAction -Execute $exe -Argument '--daily' -WorkingDirectory (Split-Path -Parent $exe)
 $times=@(
  New-ScheduledTaskTrigger -Daily -At '09:00'
  New-ScheduledTaskTrigger -Daily -At '15:30'
  New-ScheduledTaskTrigger -Daily -At '20:30'
  New-ScheduledTaskTrigger -AtLogOn -User $user
 )
 $principal=New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
 $settings=New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 25) -MultipleInstances IgnoreNew
 Register-ScheduledTask -TaskName $name -Action $action -Trigger $times -Settings $settings -Principal $principal -Force -Description 'Day 2.0 private paper collection and Monday briefings' | Out-Null
} elseif ($existing) {
 Unregister-ScheduledTask -TaskName $name -Confirm:$false
}
"""


def scheduled(home):
    with library(home) as db:
        setting = db.execute(
            "SELECT value FROM settings WHERE key='automatic'"
        ).fetchone()
        return setting is not None and setting[0] == "1"


def configure(home, enabled, exe=None):
    if not exe and not getattr(sys, "frozen", False):
        raise ValueError("请在 Windows 便携版中设置后台采集")
    exe = Path(exe or sys.executable).resolve(strict=True)
    if exe.name != "科研内阁.exe" or not exe.with_name("CabinetWorker.exe").is_file():
        raise ValueError("请从完整便携包启动")
    env = dict(
        os.environ, DAY_CABINET_BINARY=str(exe), DAY_CABINET_ENABLE=str(int(enabled))
    )
    command = (
        Path(os.environ["SystemRoot"])
        / "System32/WindowsPowerShell/v1.0/powershell.exe"
    )
    result = subprocess.run(
        [command, "-NoProfile", "-NonInteractive", "-Command", INSTALL],
        env=env,
        timeout=45,
        capture_output=True,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        raise ValueError("Windows 未能更新计划任务，请检查当前账户的任务计划程序权限。")
    with library(home, write=True) as db:
        db.execute(
            "INSERT OR REPLACE INTO settings VALUES('automatic',?)",
            (str(int(enabled)),),
        )
        db.execute("INSERT OR REPLACE INTO settings VALUES('binary',?)", (str(exe),))


def run_daily(home):
    _, data = Cabinet(home).current()
    if not data:
        raise ValueError("请先建立或接续科研档案")
    apply_proxy(data)
    return collect(home, data["papers"])


def launch(home):
    process = subprocess.run(
        [*worker_command(), "collect-private", str(home)],
        check=False,
        capture_output=True,
        timeout=1200,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if process.returncode:
        raise ValueError("采集进程中断。已完成方向保留，下一次检查将继续。")
    return json.loads(process.stdout)


def claim_notice(home):
    with library(home, write=True) as db:
        row = db.execute(
            "SELECT monday FROM weeks WHERE notified=0 ORDER BY monday DESC LIMIT 1"
        ).fetchone()
        if not row:
            return None
        db.execute("UPDATE weeks SET notified=1 WHERE notified=0")
        return row[0]


def background(home):
    if not scheduled(home):
        return 0
    with library(home) as db:
        binary = db.execute("SELECT value FROM settings WHERE key='binary'").fetchone()
        if binary and Path(binary[0]).resolve() != Path(sys.executable).resolve():
            return 0
    try:
        result = launch(home)
        from PySide6.QtCore import QTimer
        from PySide6.QtGui import QIcon
        from PySide6.QtWidgets import QApplication, QSystemTrayIcon

        app = QApplication.instance() or QApplication([sys.executable])
        if (
            QSystemTrayIcon.isSystemTrayAvailable()
            and QSystemTrayIcon.supportsMessages()
            and claim_notice(home)
        ):
            tray = QSystemTrayIcon(
                QIcon(str(Path(__file__).parent / "assets/cabinet.ico"))
            )
            tray.show()
            tray.showMessage(
                "科研内阁周报", "上周的分类周报已送达，打开科研内阁的「首辅周报」查阅。"
            )
            QTimer.singleShot(13000, app.quit)
            app.exec()
        return 0 if not result["partial"] else 2
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return 1


def tick(w):
    home = w.cabinet.home
    if not scheduled(home):
        return
    today = date.today()
    now = datetime.now()
    slot = (today, sum(now.hour * 60 + now.minute >= v for v in (540, 930, 1230)))
    if slot != w.intel_stamp:
        w.intel_stamp = slot

        def done(_):
            if w.current in ("court", "home", "library", "briefings"):
                w.navigate(w.current)
            if claim_notice(home):
                w.navigate("briefings")
                w.status_label.setText("上周的首辅周报已送达")

        w.job(lambda: launch(home), done, "自动整理藏书")
