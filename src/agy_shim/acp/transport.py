"""ACP JSON-RPC transport over newline or LSP-style stdio framing."""

import json
import threading


MAX_MESSAGE_SIZE = 10 * 1024 * 1024


class StdioTransport:
    def __init__(self, input_stream, output_stream, on_error=None):
        self.input_stream = input_stream
        self.output_stream = output_stream
        self.on_error = on_error
        self.use_lsp_framing = False
        self._write_lock = threading.Lock()

    def _report_error(self, event, error):
        if self.on_error:
            self.on_error(event, error)

    def read_message(self):
        try:
            first_line = self.input_stream.readline()
            if not first_line:
                return None

            stripped = first_line.strip()
            if not stripped.startswith(b"Content-Length:"):
                return json.loads(stripped.decode("utf-8"))

            self.use_lsp_framing = True
            try:
                content_length = int(stripped.split(b":", 1)[1].strip())
            except ValueError as error:
                raise ValueError("invalid Content-Length") from error
            if content_length < 0 or content_length > MAX_MESSAGE_SIZE:
                raise ValueError("Content-Length outside allowed range")

            while True:
                line = self.input_stream.readline()
                if not line or line.strip() == b"":
                    break

            body = self.input_stream.read(content_length)
            if len(body) != content_length:
                raise ValueError("truncated message body")
            return json.loads(body.decode("utf-8"))
        except Exception as error:
            self._report_error("message_read_failed", error)
            return None

    def write_message(self, message):
        try:
            body = json.dumps(message)
            if self.use_lsp_framing:
                payload = (
                    f"Content-Length: {len(body.encode('utf-8'))}\r\n\r\n{body}"
                )
            else:
                payload = f"{body}\n"
            with self._write_lock:
                self.output_stream.write(payload.encode("utf-8"))
                self.output_stream.flush()
        except Exception as error:
            self._report_error("message_write_failed", error)
