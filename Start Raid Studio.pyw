"""Double-click on Windows to open Raid Studio. First run prepares the local runtime."""
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk
import venv

ROOT=Path(__file__).resolve().parent
ENV=ROOT/'.venv'
PY=ENV/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
GUI=ENV/'Scripts/pythonw.exe' if os.name=='nt' else PY
FLAGS={'creationflags':subprocess.CREATE_NO_WINDOW} if os.name=='nt' else {}


def setup():
    if not PY.exists():
        venv.EnvBuilder(with_pip=True).create(ENV)
    result=subprocess.run([str(PY),'-m','pip','install','-r',str(ROOT/'exporter'/'requirements.txt')],
                          cwd=ROOT,capture_output=True,text=True,**FLAGS)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout)[-2300:])
    (ENV/'.raid-studio-ready').touch()


def start():
    subprocess.Popen([str(GUI),str(ROOT/'app.py')],cwd=ROOT,**FLAGS)


def main():
    if sys.version_info<(3,11):
        messagebox.showerror('Raid Studio','Install Python 3.11 or later, then reopen Start Raid Studio.pyw.')
        return 2
    if sys.argv[1:]==['--setup']:
        setup()
        print('Raid Studio runtime installed.')
        return 0
    if GUI.is_file() and (ENV/'.raid-studio-ready').is_file():
        start()
        return 0
    root=tk.Tk()
    root.title('Setting up Raid Studio')
    root.geometry('480x155')
    root.resizable(False,False)
    root.configure(bg='#252525')
    tk.Label(root,text='WoW Forever · Raid Studio',font=('Segoe UI',15,'bold'),bg='#252525',fg='#e8e8e8').pack(pady=(16,8))
    tk.Label(root,text='Installing the local Python dependencies. This is a one-time step.',bg='#252525',fg='#e8e8e8').pack()
    bar=ttk.Progressbar(root,mode='indeterminate',length=320)
    bar.pack(pady=14)
    bar.start(14)
    signals=queue.Queue()
    def work():
        try:
            setup()
        except (RuntimeError,OSError,subprocess.SubprocessError) as exc:
            signals.put(str(exc))
        else:
            signals.put(None)
    def poll():
        try:
            value=signals.get_nowait()
        except queue.Empty:
            root.after(120,poll)
            return
        bar.stop()
        if value:
            messagebox.showerror('Raid Studio setup failed',value,parent=root)
        else:
            start()
        root.destroy()
    root.protocol('WM_DELETE_WINDOW',lambda:None)
    root.after(120,poll)
    threading.Thread(target=work,daemon=True).start()
    root.mainloop()
    return 0


if __name__=='__main__':
    raise SystemExit(main())
