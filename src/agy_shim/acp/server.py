"""Minimal host-neutral JSON-RPC server loop for ACP transports."""


class JsonRpcServer:
    def __init__(self, transport):
        self.transport = transport

    def run(self, handler):
        while True:
            request = self.transport.read_message()
            if request is None:
                return
            response = handler(request, self.transport.write_message)
            if response is not None:
                self.transport.write_message(response)
