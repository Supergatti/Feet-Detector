"""Double-click launcher for the Windows desktop."""
from http.client import HTTPConnection
import os
from pathlib import Path
import runpy
import sys
import webbrowser

os.chdir(Path(__file__).resolve().parent)
port = int(os.getenv('FEET_PORT', '5876'))
url = f'http://127.0.0.1:{port}/'
connection = HTTPConnection('127.0.0.1', port, timeout=0.35)
try:
    connection.request('GET','/')
    response = connection.getresponse()
    if b'<title>Feet Detector' not in response.read(2048):
        raise RuntimeError(f'Port {port} is in use by another app')
except (ConnectionRefusedError, TimeoutError, PermissionError):
    print('Feet Detector',url,flush=True)
    runpy.run_path(str(Path(__file__).parent/'app.py'),run_name='__main__')
else:
    webbrowser.open(url)
finally:
    connection.close()

