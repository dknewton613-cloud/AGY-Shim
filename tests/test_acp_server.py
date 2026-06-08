from agy_shim.acp.server import JsonRpcServer


class FakeTransport:
    def __init__(self, requests):
        self.requests = iter(requests)
        self.responses = []

    def read_message(self):
        return next(self.requests, None)

    def write_message(self, response):
        self.responses.append(response)


def test_server_writes_handler_responses_until_eof():
    transport = FakeTransport([{"id": 1}, {"id": 2}])
    server = JsonRpcServer(transport)

    server.run(lambda request, send: {"id": request["id"], "result": {}})

    assert transport.responses == [
        {"id": 1, "result": {}},
        {"id": 2, "result": {}},
    ]


def test_server_allows_async_handler_to_own_response():
    transport = FakeTransport([{"id": 1}])
    server = JsonRpcServer(transport)

    def handler(request, send):
        send({"id": request["id"], "result": {"async": True}})
        return None

    server.run(handler)

    assert transport.responses == [{"id": 1, "result": {"async": True}}]
