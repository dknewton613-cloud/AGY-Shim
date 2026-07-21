"""SQLite database polling and protobuf payload reader for Antigravity conversations."""
import os
import re
import sqlite3
import time
from pathlib import Path


def read_varint(data, pos):
    result = 0
    shift = 0
    while pos < len(data):
        b = data[pos]
        result |= (b & 0x7f) << shift
        pos += 1
        if not (b & 0x80):
            break
        shift += 7
    return result, pos


def get_proto_field(blob, target_field):
    pos = 0
    while pos < len(blob):
        tag, pos = read_varint(blob, pos)
        field_number = tag >> 3
        wire_type = tag & 0x07
        if wire_type == 0:
            val, pos = read_varint(blob, pos)
        elif wire_type == 2:
            length, pos = read_varint(blob, pos)
            val = blob[pos:pos+length]
            pos += length
            if field_number == target_field:
                return val
        elif wire_type == 1:
            pos += 8
        elif wire_type == 5:
            pos += 4
        else:
            return None
    return None


def has_proto_field(blob, target_field):
    if not blob:
        return False
    pos = 0
    while pos < len(blob):
        try:
            tag, pos = read_varint(blob, pos)
        except Exception:
            break
        field_number = tag >> 3
        wire_type = tag & 0x07
        if field_number == target_field:
            return True
        if wire_type == 0:
            try:
                _, pos = read_varint(blob, pos)
            except Exception:
                break
        elif wire_type == 2:
            try:
                length, pos = read_varint(blob, pos)
                pos += length
            except Exception:
                break
        elif wire_type == 1:
            pos += 8
        elif wire_type == 5:
            pos += 4
        else:
            break
    return False


def extract_text_from_step_payload(blob, log_func=None):
    """Extract text from protobuf blob payload (field 20 -> field 1). Log fallback warning if tag missing."""
    try:
        field_20 = get_proto_field(blob, 20)
        if field_20 is None:
            if log_func:
                log_func("protobuf_schema_fallback", reason="field_20_missing")
            return None
        if has_proto_field(field_20, 7):
            return None
        field_1 = get_proto_field(field_20, 1)
        if field_1 is None:
            if log_func:
                log_func("protobuf_schema_fallback", reason="field_1_missing")
            return None
        return field_1.decode('utf-8', errors='replace')
    except Exception as e:
        if log_func:
            log_func("protobuf_parse_failed", error=type(e).__name__)
        return None


def read_response_from_db(conversations_dir, conversation_id, after_step_idx, log_func=None, opaque_func=None):
    if not isinstance(conversation_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", conversation_id):
        if log_func:
            log_func("conversation_id_rejected")
        return None
    conversations_root = Path(conversations_dir).resolve()
    db_path = (conversations_root / f"{conversation_id}.db").resolve()
    if db_path.parent != conversations_root:
        if log_func:
            log_func("conversation_path_rejected")
        return None
    if not os.path.exists(db_path):
        return None
    conn = None
    try:
        db_uri = f"{Path(db_path).resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(db_uri, uri=True)
        cursor = conn.cursor()

        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='steps';")
        if not cursor.fetchone():
            return None

        cursor.execute(
            "SELECT idx, step_payload FROM steps WHERE idx > ? AND step_type = 15 ORDER BY idx",
            (after_step_idx,)
        )
        rows = cursor.fetchall()

        max_idx = after_step_idx
        response_parts = []
        for idx, payload in rows:
            max_idx = max(max_idx, idx)
            text = extract_text_from_step_payload(payload, log_func=log_func)
            if text:
                response_parts.append(text)

        if not response_parts:
            return None

        return "\n".join(response_parts), max_idx
    except Exception as e:
        if log_func:
            cid = opaque_func(conversation_id) if opaque_func else conversation_id
            log_func("sqlite_read_failed", conversation=cid, error=type(e).__name__)
        return None
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass


def get_max_step_idx(conversations_dir, conversation_id, log_func=None):
    if not conversation_id or not isinstance(conversation_id, str):
        return -1
    conversations_root = Path(conversations_dir).resolve()
    db_path = (conversations_root / f"{conversation_id}.db").resolve()
    if not os.path.exists(db_path):
        return -1
    conn = None
    try:
        db_uri = f"{Path(db_path).resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(db_uri, uri=True)
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='steps';")
        if not cursor.fetchone():
            return -1
        cursor.execute("SELECT MAX(idx) FROM steps")
        row = cursor.fetchone()
        if row and row[0] is not None:
            return row[0]
    except Exception as e:
        if log_func:
            log_func("get_max_step_idx_failed", error=type(e).__name__)
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass
    return -1


def get_conversation_snapshot(conversations_dir, log_func=None):
    if not os.path.exists(conversations_dir):
        return set()
    try:
        files = os.listdir(conversations_dir)
        return {os.path.splitext(f)[0] for f in files if f.endswith(".db")}
    except Exception as e:
        if log_func:
            log_func("conversation_snapshot_failed", error=type(e).__name__)
        return set()


def scan_for_new_conv(conversations_dir, before_snapshot, log_func=None):
    try:
        after_snapshot = get_conversation_snapshot(conversations_dir, log_func=log_func)
        new_files = after_snapshot - before_snapshot
        if len(new_files) == 1:
            return list(new_files)[0]
        elif len(new_files) > 1:
            latest_file = None
            latest_time = 0
            for f in new_files:
                p = os.path.join(conversations_dir, f + ".db")
                try:
                    t = os.path.getmtime(p)
                    if t > latest_time:
                        latest_time = t
                        latest_file = f
                except Exception:
                    pass
            return latest_file
    except Exception as e:
        if log_func:
            log_func("conversation_scan_failed", error=type(e).__name__)
    return None
