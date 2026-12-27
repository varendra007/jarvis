"""Cutting a command line into words and operators, the way a shell would."""

import re


class Word(str):
    """One shell word, and the commands substituted into it."""
    inner = ()


HEREDOC = re.compile(r"<<-?[ \t]*\\?([\"']?)([\w.-]+)\1")


def closing(text, start):
    """The index of the bracket closing the one just before ``start``."""
    depth, quote, index = 1, "", start
    while index < len(text):
        char = text[index]
        if char == "\\" and quote != "'":
            index += 1
        elif quote:
            quote = "" if char == quote else quote
        elif char in "\"'":
            quote = char
        elif char == "<" and HEREDOC.match(text, index):
            match = HEREDOC.match(text, index)
            end = re.compile(rf"^[ \t]*{re.escape(match[2])}[ \t]*$", re.M).search(text, match.end())
            if not end:
                raise ValueError("unclosed here-document")
            index = end.end() - 1
        elif char in "()":
            depth += 1 if char == "(" else -1
            if not depth:
                return index
        index += 1
    raise ValueError("unclosed substitution")


def tokens(text):
    """Words and operators, the way a shell would cut them. Operators are plain strings."""
    result, word, inner, started, quote, index = [], [], [], False, "", 0
    heredocs = []

    def finish():
        nonlocal started
        if started:
            item = Word("".join(word))
            item.inner = tuple(inner)
            result.append(item)
        word.clear()
        inner.clear()
        started = False

    while index < len(text):
        char = text[index]
        if quote == "'":
            if char == "'":
                quote = ""
            else:
                word.append(char)
        elif char == "\\":
            if index + 1 < len(text) and text[index + 1] != "\n":
                word.append(text[index + 1])
                started = True
            index += 1
        elif char == "$" and not quote and text.startswith("$'", index):
            end = index + 2  # $'…', where a backslash also protects a quote.
            while end < len(text) and text[end] != "'":
                end += 2 if text[end] == "\\" else 1
            if end >= len(text):
                raise ValueError("unclosed quote")
            word.append(text[index + 2:end])
            started, index = True, end
        elif char == "$" and text.startswith("$(", index):
            end = closing(text, index + 2)
            inner.append(text[index + 2:end])
            word.append("$()")
            started, index = True, end
        elif char == "`":
            end = text.index("`", index + 1)
            inner.append(text[index + 1:end])
            word.append("$()")
            started, index = True, end
        elif quote == '"':
            if char == '"':
                quote = ""
            else:
                word.append(char)
        elif char in "\"'":
            quote, started = char, True
        elif char in " \t\r":
            finish()
        elif char == "#" and not started:
            end = text.find("\n", index)
            index = (len(text) if end < 0 else end) - 1
        elif char == "<" and text.startswith("<<", index) and not text.startswith("<<<", index):
            finish()
            match = HEREDOC.match(text, index)
            if not match:
                raise ValueError("unreadable here-document")
            heredocs.append(match[2])
            result.append("<<")
            index = match.end() - 1
        elif char in ";&|<>()\n":
            if char in "<>" and started and "".join(word).isdigit():
                word.clear()  # The 2 of 2> names a stream.
                started = False
            finish()
            operator = next(op for op in (">>", "&>>", "&>", ">&", "<&", ">|", "&&", "||", "|&", ";;", "<<<", char)
                            if text.startswith(op, index))
            result.append(operator)
            index += len(operator) - 1
            if operator == "\n":
                for delimiter in heredocs:  # Their bodies follow this line.
                    body = []
                    while index + 1 < len(text):
                        end = text.find("\n", index + 1)
                        end = len(text) if end < 0 else end
                        line, index = text[index + 1:end], end
                        if line.strip() == delimiter:
                            break
                        body.append(line)
                    result.append(Body("\n".join(body)))
                heredocs.clear()
        else:
            word.append(char)
            started = True
        index += 1
    if quote:
        raise ValueError("unclosed quote")
    finish()
    return result


class Body(str):
    """The text of a here-document: data, unless what reads it runs it."""
