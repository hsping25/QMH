"""Conservative built-in lint fixes. Repository files are only parsed as text."""

import io
import tokenize


def lint_candidate(project, path, text):
    if path.suffix not in (".py", ".pyi"):
        return None
    # Trim whitespace at the end of Python comments only. Tokenization keeps
    # comment-like text inside strings intact. Preserve the original line endings.
    lines = io.StringIO(text, newline="").readlines()
    try:
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            if token.type == tokenize.COMMENT:
                trimmed = token.string.rstrip(" \t")
                if trimmed != token.string:
                    row, start = token.start
                    lines[row - 1] = lines[row - 1][:start] + trimmed + lines[row - 1][token.end[1]:]
    except (SyntaxError, tokenize.TokenError):
        return None
    return "".join(lines)
