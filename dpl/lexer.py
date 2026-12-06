"""Lexer (scanner) for Dolphin Language (DPL) v0.1."""

from typing import List

from .errors import LexError
from .tokens import KEYWORDS, Token, TokenType

MAX_SOURCE_BYTES = 65_536
MAX_STRING_LENGTH = 16_384

OPEN_QUOTES = {'"', "\u201c"}
CLOSE_QUOTES = {'"', "\u201d"}


class Lexer:
    """Converts raw DPL source text into a stream of positioned tokens."""

    def __init__(self, source: str) -> None:
        if len(source.encode("utf-8")) > MAX_SOURCE_BYTES:
            raise LexError(
                f"Source file exceeds maximum allowed size of {MAX_SOURCE_BYTES // 1024} KB.",
                line=1,
                column=1,
            )
        self.source = source
        self.length = len(source)
        self.pos = 0
        self.line = 1
        self.column = 1
        self.tokens: List[Token] = []

    def tokenize(self) -> List[Token]:
        while not self._is_at_end():
            ch = self._peek()

            # Horizontal whitespace
            if ch in (" ", "\t", "\r"):
                self._advance()
                continue

            # Newlines (significant statement separators in DPL)
            if ch == "\n":
                line, col = self.line, self.column
                self._advance()
                self.tokens.append(Token(TokenType.NEWLINE, "\\n", "\\n", line, col))
                continue

            # Comments: // or #
            if ch == "#" or (ch == "/" and self._peek_next() == "/"):
                while not self._is_at_end() and self._peek() != "\n":
                    self._advance()
                continue

            # Strings (straight " or curly “ ”)
            if ch in OPEN_QUOTES:
                self._scan_string()
                continue

            # Numbers
            if ch.isdigit():
                self._scan_number()
                continue

            # Identifiers and Keywords
            if ch.isalpha() or ch == "_":
                self._scan_identifier()
                continue

            # Two-character & single-character operators and punctuation
            line, col = self.line, self.column
            self._advance()

            if ch == "+":
                self.tokens.append(Token(TokenType.PLUS, "+", "+", line, col))
            elif ch == "-":
                self.tokens.append(Token(TokenType.MINUS, "-", "-", line, col))
            elif ch == "*":
                self.tokens.append(Token(TokenType.STAR, "*", "*", line, col))
            elif ch == "/":
                self.tokens.append(Token(TokenType.SLASH, "/", "/", line, col))
            elif ch == "%":
                self.tokens.append(Token(TokenType.PERCENT, "%", "%", line, col))
            elif ch == "(":
                self.tokens.append(Token(TokenType.LPAREN, "(", "(", line, col))
            elif ch == ")":
                self.tokens.append(Token(TokenType.RPAREN, ")", ")", line, col))
            elif ch == "{":
                self.tokens.append(Token(TokenType.LBRACE, "{", "{", line, col))
            elif ch == "}":
                self.tokens.append(Token(TokenType.RBRACE, "}", "}", line, col))
            elif ch == "[":
                self.tokens.append(Token(TokenType.LBRACKET, "[", "[", line, col))
            elif ch == "]":
                self.tokens.append(Token(TokenType.RBRACKET, "]", "]", line, col))
            elif ch == ":":
                self.tokens.append(Token(TokenType.COLON, ":", ":", line, col))
            elif ch == ",":
                self.tokens.append(Token(TokenType.COMMA, ",", ",", line, col))
            elif ch == ".":
                self.tokens.append(Token(TokenType.DOT, ".", ".", line, col))
            elif ch == "=":
                if self._match("="):
                    self.tokens.append(Token(TokenType.EQUAL_EQUAL, "==", "==", line, col))
                else:
                    self.tokens.append(Token(TokenType.EQUAL, "=", "=", line, col))
            elif ch == "!":
                if self._match("="):
                    self.tokens.append(Token(TokenType.BANG_EQUAL, "!=", "!=", line, col))
                else:
                    raise LexError(
                        "Unexpected character '!'.",
                        line=line,
                        column=col,
                        hint="Use 'NOT' for logical negation or '!=' for inequality.",
                    )
            elif ch == "<":
                if self._match("="):
                    self.tokens.append(Token(TokenType.LESS_EQUAL, "<=", "<=", line, col))
                else:
                    self.tokens.append(Token(TokenType.LESS, "<", "<", line, col))
            elif ch == ">":
                if self._match("="):
                    self.tokens.append(Token(TokenType.GREATER_EQUAL, ">=", ">=", line, col))
                else:
                    self.tokens.append(Token(TokenType.GREATER, ">", ">", line, col))
            elif ch == ";":
                # Treat optional semicolons as statement separators
                self.tokens.append(Token(TokenType.NEWLINE, ";", ";", line, col))
            elif ch == "\u201d":
                raise LexError(
                    "Unexpected closing curly quote '”'.",
                    line=line,
                    column=col,
                    hint="Ensure strings begin with an opening quote.",
                )
            else:
                raise LexError(
                    f"Unexpected character {ch!r}.",
                    line=line,
                    column=col,
                    hint="Remove or replace this symbol with valid DPL v0.1 syntax.",
                )

        self.tokens.append(Token(TokenType.EOF, None, "", self.line, self.column))
        return self.tokens

    def _scan_string(self) -> None:
        start_line, start_col = self.line, self.column
        open_quote = self._advance()
        expected_close = {'"'} if open_quote == '"' else {'"', "\u201d"}
        chars: List[str] = []

        while not self._is_at_end():
            ch = self._peek()
            if ch in expected_close:
                self._advance()
                value = "".join(chars)
                self.tokens.append(
                    Token(TokenType.STRING, value, f'"{value}"', start_line, start_col)
                )
                return
            if ch == "\n":
                raise LexError(
                    "Unterminated string literal before end of line.",
                    line=start_line,
                    column=start_col,
                    hint='Close the string with a matching quote (").',
                )
            if ch == "\\":
                self._advance()
                if self._is_at_end():
                    break
                esc = self._advance()
                escape_map = {
                    "n": "\n",
                    "t": "\t",
                    "r": "\r",
                    '"': '"',
                    "\\": "\\",
                }
                if esc in escape_map:
                    chars.append(escape_map[esc])
                else:
                    raise LexError(
                        f"Unknown escape sequence '\\{esc}'.",
                        line=self.line,
                        column=self.column - 1,
                        hint=r"Supported escapes are \n, \t, \r, \", and \\.",
                    )
            else:
                chars.append(self._advance())

            if len(chars) > MAX_STRING_LENGTH:
                raise LexError(
                    f"String literal exceeds maximum length of {MAX_STRING_LENGTH} characters.",
                    line=start_line,
                    column=start_col,
                )

        raise LexError(
            "Unterminated string literal at end of file.",
            line=start_line,
            column=start_col,
            hint='Add a closing quote (") at the end of the string.',
        )

    def _scan_number(self) -> None:
        start_line, start_col = self.line, self.column
        start_pos = self.pos
        is_float = False

        while not self._is_at_end() and self._peek().isdigit():
            self._advance()

        if not self._is_at_end() and self._peek() == "." and self._peek_next().isdigit():
            is_float = True
            self._advance()  # consume '.'
            while not self._is_at_end() and self._peek().isdigit():
                self._advance()

        lexeme = self.source[start_pos : self.pos]
        if not self._is_at_end() and (self._peek().isalpha() or self._peek() == "_"):
            raise LexError(
                f"Invalid number literal followed by '{self._peek()}'.",
                line=start_line,
                column=start_col,
                hint="Separate numbers and identifiers with whitespace or an operator.",
            )

        value = float(lexeme) if is_float else int(lexeme)
        self.tokens.append(Token(TokenType.NUMBER, value, lexeme, start_line, start_col))

    def _scan_identifier(self) -> None:
        start_line, start_col = self.line, self.column
        start_pos = self.pos

        while not self._is_at_end() and (self._peek().isalnum() or self._peek() == "_"):
            self._advance()

        lexeme = self.source[start_pos : self.pos]
        token_type = KEYWORDS.get(lexeme, TokenType.IDENT)

        if token_type == TokenType.TRUE:
            value: object = True
        elif token_type == TokenType.FALSE:
            value = False
        elif token_type == TokenType.NULL:
            value = None
        else:
            value = lexeme

        self.tokens.append(Token(token_type, value, lexeme, start_line, start_col))

    def _is_at_end(self) -> bool:
        return self.pos >= self.length

    def _peek(self) -> str:
        if self.pos >= self.length:
            return "\0"
        return self.source[self.pos]

    def _peek_next(self) -> str:
        if self.pos + 1 >= self.length:
            return "\0"
        return self.source[self.pos + 1]

    def _advance(self) -> str:
        ch = self.source[self.pos]
        self.pos += 1
        if ch == "\n":
            self.line += 1
            self.column = 1
        else:
            self.column += 1
        return ch

    def _match(self, expected: str) -> bool:
        if self._is_at_end() or self.source[self.pos] != expected:
            return False
        self._advance()
        return True
