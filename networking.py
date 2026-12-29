"""Local dashboard and a separate, paired HTTPS listener on a private LAN."""
import datetime
import ipaddress
import os
from pathlib import Path
import secrets
import socket
import threading
import time
from collections import deque
from flask import request, jsonify, abort, session

BASE=Path(__file__).resolve().parent
local_hosts={'localhost','127.0.0.1'}
addresses=[ipaddress.ip_network(n) for n in ['192.168.0.0/16','10.0.0.0/8','172.16.0.0/12']]
status={'url':'','message':'正在准备局域网服务'}
lan=None
code=secrets.token_urlsafe(12)
attempts={}
mutex=threading.Lock()

def local():
    return request.remote_addr=='127.0.0.1' and request.host.split(':')[0] in local_hosts

def configure(app):
    app.secret_key=secrets.token_bytes(32)
    app.config.update(SESSION_COOKIE_NAME='feet_session',SESSION_COOKIE_HTTPONLY=True,
                      SESSION_COOKIE_SECURE=True,SESSION_COOKIE_SAMESITE='Strict',
                      PERMANENT_SESSION_LIFETIME=datetime.timedelta(hours=12))

    @app.before_request
    def access():
        if request.method=='POST':
            if not request.is_json or request.headers.get('Origin',request.host_url.rstrip('/'))!=request.host_url.rstrip('/'):
                abort(403)
        if local(): return
        if not lan or not request.is_secure or request.host.split(':')[0]!=str(lan.ip):
            abort(403)
        ip=ipaddress.ip_address(request.remote_addr)
        if ip not in lan.network or not any(ip in subnet for subnet in addresses): abort(403)
        if request.path=='/api/login' or session.get('paired'): return
        if request.path=='/': return app.send_static_file('login.html')
        abort(401)

    @app.after_request
    def protect(response):
        response.headers['X-Frame-Options']='DENY'
        response.headers['Referrer-Policy']='no-referrer'
        response.headers['X-Content-Type-Options']='nosniff'
        if request.path.startswith('/api/') or not local():
            response.headers['Cache-Control']='private, no-store'
        return response

    @app.post('/api/login')
    def login():
        if local(): return jsonify(ok=True)
        with mutex:
            now=time.monotonic()
            history=attempts.setdefault(request.remote_addr,deque(maxlen=8))
            if len(history)>=8 and now-history[0]<60: return jsonify(error='请稍后再试'),429
            history.append(now)
            supplied=request.json.get('code','')
            if not isinstance(supplied,str) or not secrets.compare_digest(supplied.encode(),code.encode()):
                return jsonify(error='配对码错误'),403
            history.clear()
            session.clear()
            session.permanent=True
            session['paired']=True
        return jsonify(ok=True)

    @app.post('/api/logout')
    def logout():
        session.clear()
        return jsonify(ok=True)

    @app.get('/api/network')
    def network():
        if not local(): abort(403)
        return jsonify(status) if not status['url'] else jsonify(dict(status,code=code))

def lan_address():
    import psutil
    requested=os.getenv('FEET_LAN_IP')
    interfaces=psutil.net_if_stats()
    options=[]
    for name,records in psutil.net_if_addrs().items():
        if not interfaces.get(name) or not interfaces[name].isup: continue
        if not requested and any(t in name.lower() for t in ('virtual','vethernet','vpn','tun','vmware','docker','virtualbox','tailscale','wsl')): continue
        for item in records:
            if item.family!=socket.AF_INET or not item.netmask: continue
            addr=ipaddress.ip_interface(f'{item.address}/{item.netmask}')
            if requested and item.address!=requested: continue
            if any(addr.ip in subnet for subnet in addresses):
                options.append(addr)
    return options[0] if options else None

def tls_context(addr):
    import ssl
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes,serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    folder=BASE/'data'/'server'
    folder.mkdir(exist_ok=True,parents=True)
    pem=folder/(str(addr)+'.pem')
    now=datetime.datetime.now(datetime.timezone.utc)
    cert=None
    if pem.exists():
        cert=x509.load_pem_x509_certificate(pem.read_bytes())
    if cert is None or cert.not_valid_after_utc<now+datetime.timedelta(days=1):
        key=ec.generate_private_key(ec.SECP256R1())
        name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,str(addr))])
        cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
              .serial_number(x509.random_serial_number()).not_valid_before(now-datetime.timedelta(minutes=5))
              .not_valid_after(now+datetime.timedelta(days=365))
              .add_extension(x509.SubjectAlternativeName([x509.IPAddress(addr)]),critical=False)
              .sign(key,hashes.SHA256()))
        pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM)+key.private_bytes(
            serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version=ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(str(pem))
    status['fingerprint']=cert.fingerprint(hashes.SHA256()).hex(':').upper()
    return context

def serve_lan(app,port):
    global lan
    if os.getenv('FEET_LAN','1')=='0':
        status.update(message='已关闭局域网服务')
        return
    try:
        from werkzeug.serving import make_server
        lan=lan_address()
        if not lan:
            status.update(message='没有可用的局域网 IPv4 地址')
            return
        server=make_server(str(lan.ip),port,app,threaded=True,ssl_context=tls_context(lan.ip))
        status.update(url=f'https://{lan.ip}:{port}/',message='同一局域网内可访问')
        print('LAN',status['url'],flush=True)
        server.serve_forever()
    except (Exception,SystemExit) as e:
        status.update(url='',message='局域网启动失败 · '+str(e))

