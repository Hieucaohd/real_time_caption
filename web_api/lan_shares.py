"""Windows host lifecycle for the separate LAN conversation listener."""
import base64
import ipaddress
import logging
import secrets
import socket
import threading
import time
from io import BytesIO

import uvicorn

log = logging.getLogger(__name__)
PORT = 8766
LIFETIME = 24 * 60 * 60
LINK_TABLES = {'readonly': 'lan_conversation_shares', 'interactive': 'lan_interactive_shares'}
LAN_RANGES = tuple(map(ipaddress.IPv4Network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '169.254.0.0/16')))


def is_lan_address(host):
    try:
        ip = ipaddress.IPv4Address(host)
    except (ValueError, TypeError):
        return False
    return any(ip in network for network in LAN_RANGES)


def lan_addresses():
    try:
        records = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET, socket.SOCK_STREAM)
    except OSError:
        return []
    return sorted({address[0] for *_metadata, address in records if is_lan_address(address[0])})


def qr_image(url):
    from PIL import Image, ImageDraw
    from reportlab.graphics.barcode.qr import QrCodeWidget

    code = QrCodeWidget(url).qr
    code.make()
    size = code.getModuleCount()
    border, scale = 4, 6
    image = Image.new('1', ((size + border * 2) * scale,) * 2, 1)
    draw = ImageDraw.Draw(image)
    for y in range(size):
        for x in range(size):
            if code.isDark(y, x):
                px, py = (x + border) * scale, (y + border) * scale
                draw.rectangle((px, py, px + scale - 1, py + scale - 1), fill=0)
    output = BytesIO()
    image.save(output, format='PNG')
    return 'data:image/png;base64,' + base64.b64encode(output.getvalue()).decode('ascii')


class LanShares:
    def __init__(self, service, assets, port=PORT):
        from .lan_interactions import LanInteractions
        from .share_reader import create_reader_app

        self.service = service
        self.assets = assets
        self.port = port
        self.lock = threading.Lock()
        self.listeners = {}
        with self.service.store._connect() as db:
            for table in LINK_TABLES.values():
                db.execute(f'''CREATE TABLE IF NOT EXISTS {table} (
                    conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
                    token TEXT NOT NULL UNIQUE, host TEXT NOT NULL, expires_at REAL NOT NULL
                )''')
        self.interactions = LanInteractions(service)
        self.reader = create_reader_app(self)

    def _listen(self, host):
        # Called under the manager lock or during startup before routes can run.
        if host in self.listeners and self.listeners[host][1].is_alive():
            return
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((host, self.port))
            sock.listen(128)
        except OSError:
            sock.close()
            raise
        server = uvicorn.Server(uvicorn.Config(self.reader, host=host, port=self.port,
            lifespan='off', http='h11', ws='none', proxy_headers=False, access_log=False,
            log_config=None, timeout_graceful_shutdown=2))

        def serve():
            with sock:
                server.run(sockets=[sock])

        thread = threading.Thread(target=serve, name='caption-lan-reader', daemon=True)
        self.listeners[host] = (server, thread, sock.getsockname()[1])
        thread.start()

    def resume(self):
        if not (self.assets / 'index.html').is_file():
            return
        saved = set()
        with self.service.store._connect() as db:
            for table in LINK_TABLES.values():
                db.execute(f'DELETE FROM {table} WHERE expires_at<=?', (time.time(),))
                saved.update(row['host'] for row in db.execute(f'SELECT DISTINCT host FROM {table}'))
        if not saved:
            return
        hosts = set(lan_addresses())
        for host in saved:
            if host in hosts:
                try:
                    self._listen(host)
                except OSError:
                    log.warning('Could not resume the LAN reader on %s:%s', host, self.port)

    def close(self):
        self.interactions.close()
        for server, _thread, _port in self.listeners.values():
            server.should_exit = True
        for _server, thread, _port in self.listeners.values():
            thread.join(4)

    def _owner_state(self, cid, hosts, mode):
        table = LINK_TABLES[mode]
        with self.service.store._connect() as db:
            share = db.execute(f'SELECT * FROM {table} WHERE conversation_id=? AND expires_at>?',
                               (cid, time.time())).fetchone()
        listener = self.listeners.get(share['host']) if share else None
        if share and share['host'] in hosts and listener and listener[1].is_alive():
            url = f"http://{share['host']}:{listener[2]}/s/{share['token']}"
            return {'addresses': hosts, 'share': {'url': url, 'host': share['host'],
                    'expires_at': share['expires_at'], 'qr': qr_image(url)}}
        return {'addresses': hosts, 'share': None, 'inactive': bool(share)}

    def status(self, cid, mode='readonly'):
        self.service.conversation(cid)
        with self.lock:
            return self._owner_state(cid, lan_addresses(), mode)

    def start(self, cid, host, mode='readonly'):
        self.service.conversation(cid)
        table = LINK_TABLES[mode]
        if not (self.assets / 'index.html').is_file():
            raise ValueError('Chưa có bản build trang chia sẻ LAN.')
        with self.lock:
            hosts = lan_addresses()
            if host not in hosts:
                raise ValueError('Địa chỉ LAN không còn khả dụng. Mở lại cửa sổ chia sẻ để lấy danh sách mới.')
            try:
                self._listen(host)
            except OSError as exc:
                raise ValueError('Không mở được cổng chia sẻ LAN 8766. Kiểm tra ứng dụng khác đang dùng cổng này.') from exc
            with self.interactions.lock, self.service.store._connect() as db:
                token = secrets.token_urlsafe(32)
                db.execute(f'DELETE FROM {table} WHERE conversation_id=?', (cid,))
                db.execute(f'INSERT INTO {table} (conversation_id,token,host,expires_at) VALUES (?,?,?,?)',
                    (cid, token, host, time.time() + LIFETIME))
            return self._owner_state(cid, hosts, mode)

    def stop(self, cid, mode='readonly'):
        self.service.conversation(cid)
        with self.lock, self.interactions.lock, self.service.store._connect() as db:
            db.execute(f'DELETE FROM {LINK_TABLES[mode]} WHERE conversation_id=?', (cid,))

    def resolve(self, token, host):
        with self.service.store._connect() as db:
            now = time.time()
            for mode, table in LINK_TABLES.items():
                row = db.execute(f'SELECT conversation_id FROM {table} WHERE token=? AND host=? AND expires_at>?',
                                 (token, host, now)).fetchone()
                if row:
                    return row['conversation_id'], mode
        return None
