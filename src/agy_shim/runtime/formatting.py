"""Text formatting and streaming delta helpers for AGY-Shim."""

def get_stable_raw_text(raw_text):
    """Returns (stable_raw, unstable_raw) to avoid streaming incomplete formatting markers."""
    n = len(raw_text)
    if n == 0:
        return "", ""

    # Check for trailing backslash
    if raw_text[-1] == '\\':
        return raw_text[:-1], '\\'

    # Check for trailing underscores (odd count is unstable)
    if raw_text[-1] == '_':
        count = 0
        for char in reversed(raw_text):
            if char == '_':
                count += 1
            else:
                break
        if count % 2 != 0:
            return raw_text[:-1], '_'

    # Check for trailing backticks (1 or 2 are unstable)
    if raw_text[-1] == '`':
        backtick_count = 0
        for char in reversed(raw_text):
            if char == '`':
                backtick_count += 1
            else:
                break
        if backtick_count % 3 != 0:
            unstable_len = backtick_count % 3
            return raw_text[:-unstable_len], raw_text[-unstable_len:]

    # Check for trailing tildes (1 or 2 are unstable)
    if raw_text[-1] == '~':
        tilde_count = 0
        for char in reversed(raw_text):
            if char == '~':
                tilde_count += 1
            else:
                break
        if tilde_count % 3 != 0:
            unstable_len = tilde_count % 3
            return raw_text[:-unstable_len], raw_text[-unstable_len:]

    return raw_text, ""


def escape_plain_text_backslashes(text):
    """Escapes plain text backslashes and double underscores to prevent markdown rendering glitches."""
    result = []
    i = 0
    n = len(text)

    in_fence = None  # Can be '```' or '~~~'
    in_inline = False

    while i < n:
        if not in_inline:
            if in_fence:
                fence_len = len(in_fence)
                if text[i:i+fence_len] == in_fence:
                    result.append(in_fence)
                    i += fence_len
                    in_fence = None
                    continue
            else:
                if text[i:i+3] == '```':
                    result.append('```')
                    i += 3
                    in_fence = '```'
                    continue
                elif text[i:i+3] == '~~~':
                    result.append('~~~')
                    i += 3
                    in_fence = '~~~'
                    continue

        if not in_fence:
            if in_inline:
                if text[i] == '`':
                    result.append('`')
                    i += 1
                    in_inline = False
                    continue
            else:
                if text[i] == '`':
                    result.append('`')
                    i += 1
                    in_inline = True
                    continue

        if in_fence or in_inline:
            result.append(text[i])
            i += 1
        else:
            if text[i] == '\\':
                if i + 1 < n and text[i+1] in '!"#$%&\'()*+,-./:;<=>?@[\\]^_`{|}~':
                    if text[i+1] in '`~':
                        result.append('\\\\' + text[i+1])
                        i += 2
                    else:
                        result.append('\\\\')
                        i += 1
                else:
                    result.append('\\')
                    i += 1
            elif text[i:i+2] == '__':
                result.append(r'\_\_')
                i += 2
            else:
                result.append(text[i])
                i += 1

    return "".join(result)


def compute_safe_stream_delta(sent_text_raw, text_raw, is_final=False):
    """Return an escaped delta only when cumulative output remains continuous."""
    stable_raw = text_raw if is_final else get_stable_raw_text(text_raw)[0]
    if not stable_raw.startswith(sent_text_raw):
        return None, sent_text_raw

    escaped_sent = escape_plain_text_backslashes(sent_text_raw)
    escaped_stable = escape_plain_text_backslashes(stable_raw)
    return escaped_stable[len(escaped_sent):], stable_raw
