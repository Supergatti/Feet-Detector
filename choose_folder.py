"""Use the native Windows folder dialog and return only the chosen path."""
from pathlib import Path
import sys
import tkinter as tk
from tkinter import filedialog


def select(initial):
    window = tk.Tk()
    window.withdraw()
    window.attributes('-topmost', True)
    try:
        return filedialog.askdirectory(parent=window, title='选择图库目录',
                                       initialdir=str(initial if initial.is_dir() else Path.home()),
                                       mustexist=True)
    finally:
        window.destroy()


if __name__ == '__main__':
    sys.stdout.buffer.write((select(Path(sys.argv[1])) or '').encode('utf-8'))
