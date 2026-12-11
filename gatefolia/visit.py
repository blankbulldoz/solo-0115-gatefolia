import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .routes import PREFIX


class Visit:
    def __init__(self, origin):
        self.origin = origin

    def request(self, route, data=None):
        kwargs = {}
        if data is not None:
            kwargs = {"data": json.dumps(data).encode(), "headers": {"Content-Type": "application/json"}}
        request = Request(self.origin + PREFIX + route, **kwargs)
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as exc:
            response = exc
        with response:
            content = response.read()
            if response.headers.get_content_type() == "application/json":
                content = json.loads(content)
            return response.status, content

    def get(self, route):
        status, result = self.request(route)
        if status != 200:
            raise RuntimeError(f"{route} 返回 {status}: {result}")
        return result

    def post(self, route, data):
        status, result = self.request(route, data)
        if status != 200:
            raise RuntimeError(f"{route} 返回 {status}: {result}")
        return result
