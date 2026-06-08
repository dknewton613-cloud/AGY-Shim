import io
import json
import os
import sys


TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(TESTS_DIR)
sys.path.insert(0, os.path.join(PROJECT_ROOT, "src"))

from agy_shim.acp.transport import MAX_MESSAGE_SIZE, StdioTransport


def test_reads_newline_delimited_json():
    source = io.BytesIO(b'{"jsonrpc":"2.0","id":1}\n')
    transport = StdioTransport(source, io.BytesIO())

    assert transport.read_message() == {"jsonrpc": "2.0", "id": 1}
    assert transport.use_lsp_framing is False


def test_reads_and_writes_content_length_framing():
    request = {"jsonrpc": "2.0", "id": 1}
    body = json.dumps(request).encode("utf-8")
    source = io.BytesIO(
        f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body
    )
    output = io.BytesIO()
    transport = StdioTransport(source, output)

    assert transport.read_message() == request
    transport.write_message({"jsonrpc": "2.0", "id": 1, "result": {}})

    assert output.getvalue().startswith(b"Content-Length:")
    assert b'"result": {}' in output.getvalue()


def test_rejects_oversized_content_length():
    errors = []
    source = io.BytesIO(
        f"Content-Length: {MAX_MESSAGE_SIZE + 1}\r\n\r\n".encode("ascii")
    )
    transport = StdioTransport(
        source,
        io.BytesIO(),
        on_error=lambda event, error: errors.append((event, error)),
    )

    assert transport.read_message() is None
    assert errors[0][0] == "message_read_failed"
    assert "outside allowed range" in str(errors[0][1])


def test_rejects_truncated_content_length_body():
    errors = []
    source = io.BytesIO(b"Content-Length: 20\r\n\r\n{}")
    transport = StdioTransport(
        source,
        io.BytesIO(),
        on_error=lambda event, error: errors.append((event, error)),
    )

    assert transport.read_message() is None
    assert "truncated message body" in str(errors[0][1])
