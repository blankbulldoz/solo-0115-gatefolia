from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import logging
from threading import BoundedSemaphore

from . import assets, routes, httpio
from .faults import Rejected
from .handover import HandoverBlocked


class Handler(BaseHTTPRequestHandler):
    server_version = "Gatefolia"
    sys_version = ""

    def do_GET(self):
        self.reply(lambda: assets.load(self.path) or routes.get(self.path, self.server.vault))

    def do_POST(self):
        self.reply(lambda: routes.post(self.path, self.server.vault, httpio.body(self)))

    def reply(self, resolve):
        try:
            output, status = resolve(), 200
        except HandoverBlocked as exc:
            output, status = {"error": exc.view(), "block": exc.block, "blocked": True}, exc.status
        except Rejected as exc:
            output, status = {"error": exc.view()}, exc.status
        except TimeoutError:
            output, status = {"error": {"code": "read_timeout", "message": "提交等待超时"}}, 408
        except (ConnectionResetError, BrokenPipeError):
            return
        except Exception:
            logging.exception("Gatefolia request failed")
            output, status = {"error": {"code": "internal", "message": "工作站处理失败，请查看运行日志"}}, 500
        try:
            httpio.send(self, output, status)
        except (TimeoutError, ConnectionResetError, BrokenPipeError):
            pass

    def log_message(self, pattern, *args):
        logging.info(pattern, *args)


class Desk(ThreadingHTTPServer):
    request_queue_size = 16

    def __init__(self, address, vault):
        self.vault = vault
        self.slots = BoundedSemaphore(8)
        super().__init__(address, Handler)

    def process_request(self, request, client_address):
        request.settimeout(4)
        if not self.slots.acquire(blocking=False):
            try:
                request.settimeout(0.25)
                request.sendall(b"HTTP/1.0 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()
