"""Recursive-descent parser for Dolphin Language (DPL) v0.1."""

from typing import List, Optional, Tuple

from .ast_nodes import (
    ASTNode,
    AssignStmt,
    BinaryOp,
    BreakStmt,
    CallExpr,
    ContinueStmt,
    ExprStmt,
    FuncDecl,
    Identifier,
    IfBranch,
    IfStmt,
    ImportStmt,
    IndexAssignStmt,
    IndexExpr,
    InputExpr,
    InputStmt,
    LetStmt,
    ListLiteral,
    Literal,
    MapLiteral,
    PrintStmt,
    Program,
    RepeatRangeStmt,
    RepeatStmt,
    ReturnStmt,
    UnaryOp,
    WhileStmt,
)
from .errors import ParseError
from .tokens import KEYWORDS, Token, TokenType

MAX_NESTING_DEPTH = 64


class Parser:
    """Transforms a DPL token stream into an Abstract Syntax Tree (AST)."""

    def __init__(self, tokens: List[Token], require_start: bool = True) -> None:
        self.tokens = tokens
        self.pos = 0
        self._depth = 0
        self.require_start = require_start

    def parse(self) -> Program:
        self._skip_newlines()

        # Required header: DOLPHIN <version>
        dolphin_tok = self._peek()
        if dolphin_tok.type != TokenType.DOLPHIN:
            hint = 'Begin every DPL file with: DOLPHIN 1.0'
            if dolphin_tok.type == TokenType.IDENT and dolphin_tok.lexeme.upper() == "DOLPHIN":
                hint = "Keywords in DPL are uppercase. Use 'DOLPHIN 1.0'."
            raise ParseError(
                f"Expected 'DOLPHIN' header declaration, got {self._describe(dolphin_tok)}.",
                line=dolphin_tok.line,
                column=dolphin_tok.column,
                hint=hint,
            )
        self._advance()

        version_tok = self._peek()
        if version_tok.type != TokenType.NUMBER:
            raise ParseError(
                f"Expected language version number after 'DOLPHIN' (e.g., 1.0), got {self._describe(version_tok)}.",
                line=version_tok.line,
                column=version_tok.column,
            )
        version_str = version_tok.lexeme
        self._advance()
        self._consume_statement_end("after DOLPHIN version header")
        self._skip_newlines()

        # Required metadata: APP "<name>"
        app_tok = self._peek()
        if app_tok.type != TokenType.APP:
            hint = 'Declare an application name after the header, e.g.: APP "FirstProgram"'
            if app_tok.type == TokenType.IDENT and app_tok.lexeme.upper() == "APP":
                hint = "Keywords in DPL are uppercase. Use 'APP \"Name\"'."
            raise ParseError(
                f"Expected 'APP' declaration, got {self._describe(app_tok)}.",
                line=app_tok.line,
                column=app_tok.column,
                hint=hint,
            )
        self._advance()

        name_tok = self._peek()
        if name_tok.type != TokenType.STRING:
            raise ParseError(
                f"Expected quoted application name after 'APP', got {self._describe(name_tok)}.",
                line=name_tok.line,
                column=name_tok.column,
                hint='Wrap the app name in quotes, e.g.: APP "FirstProgram"',
            )
        app_name = str(name_tok.value)
        self._advance()
        self._consume_statement_end("after APP declaration")
        self._skip_newlines()

        # Optional IMPORT statements + FUNC declarations + required START block
        imports: List[ImportStmt] = []
        functions: List[FuncDecl] = []
        start_body: Optional[List[ASTNode]] = None

        while not self._check(TokenType.EOF):
            tok = self._peek()
            if tok.type == TokenType.IMPORT:
                self._advance()
                mod_tok = self._peek()
                if mod_tok.type == TokenType.STRING:
                    self._advance()
                    mod_path = str(mod_tok.value)
                elif mod_tok.type == TokenType.IDENT:
                    self._advance()
                    mod_path = mod_tok.lexeme
                else:
                    raise ParseError(
                        "Expected module name (e.g. AI) or quoted path after 'IMPORT'.",
                        line=mod_tok.line,
                        column=mod_tok.column,
                        hint='Example: IMPORT AI  or  IMPORT "lexer.dpl"',
                    )
                self._consume_statement_end("after IMPORT declaration")
                imports.append(ImportStmt(path=mod_path, line=tok.line, column=tok.column))
            elif tok.type == TokenType.FUNC:
                functions.append(self._parse_func_decl())
            elif tok.type == TokenType.START:
                if start_body is not None:
                    raise ParseError(
                        "Duplicate 'START' block. A DPL program may only define one START block.",
                        line=tok.line,
                        column=tok.column,
                    )
                self._advance()
                self._skip_newlines()
                start_body = self._parse_block()
            else:
                hint = "Only 'IMPORT', 'FUNC' declarations, and a 'START { ... }' block are allowed at the top level."
                if tok.type == TokenType.IDENT and tok.lexeme.upper() in KEYWORDS:
                    hint = f"DPL keywords are uppercase. Did you mean '{tok.lexeme.upper()}'?"
                raise ParseError(
                    f"Unexpected token {self._describe(tok)} at top level.",
                    line=tok.line,
                    column=tok.column,
                    hint=hint,
                )
            self._skip_newlines()

        if start_body is None:
            if self.require_start:
                eof_tok = self._peek()
                raise ParseError(
                    "Missing required 'START { ... }' entry block.",
                    line=eof_tok.line,
                    column=eof_tok.column,
                    hint="Add a START { ... } block containing your program statements.",
                )
            start_body = []

        return Program(
            version=version_str,
            app_name=app_name,
            functions=functions,
            start_body=start_body,
            line=dolphin_tok.line,
            column=dolphin_tok.column,
            imports=imports,
        )

    # --- Blocks & Statements ---

    def _parse_block(self) -> List[ASTNode]:
        self._enter_depth()
        try:
            open_tok = self._expect(TokenType.LBRACE, "Expected '{' to begin block.")
            self._skip_newlines()
            statements: List[ASTNode] = []

            while not self._check(TokenType.RBRACE) and not self._check(TokenType.EOF):
                statements.append(self._parse_statement())
                self._skip_newlines()

            if not self._match(TokenType.RBRACE):
                eof_tok = self._peek()
                raise ParseError(
                    f"Unclosed block '{{' opened on line {open_tok.line}. Expected '}}'.",
                    line=eof_tok.line,
                    column=eof_tok.column,
                    hint="Add a matching closing brace '}'.",
                )
            return statements
        finally:
            self._depth -= 1

    def _parse_statement(self) -> ASTNode:
        tok = self._peek()

        if tok.type == TokenType.LET:
            return self._parse_let()
        if tok.type == TokenType.SET:
            return self._parse_set()
        if tok.type == TokenType.PRINT:
            return self._parse_print()
        if tok.type == TokenType.INPUT:
            return self._parse_input_stmt()
        if tok.type == TokenType.IF:
            return self._parse_if()
        if tok.type == TokenType.REPEAT:
            return self._parse_repeat()
        if tok.type == TokenType.WHILE:
            return self._parse_while()
        if tok.type == TokenType.BREAK:
            self._advance()
            self._consume_statement_end("after BREAK")
            return BreakStmt(line=tok.line, column=tok.column)
        if tok.type == TokenType.CONTINUE:
            self._advance()
            self._consume_statement_end("after CONTINUE")
            return ContinueStmt(line=tok.line, column=tok.column)
        if tok.type == TokenType.FUNC:
            return self._parse_func_decl()
        if tok.type == TokenType.RETURN:
            return self._parse_return()

        # Direct variable reassignment: name = expr
        if tok.type == TokenType.IDENT and self._peek_next().type == TokenType.EQUAL:
            name_tok = self._advance()
            self._advance()  # '='
            value = self._parse_expression()
            self._consume_statement_end(f"after assignment to '{name_tok.lexeme}'")
            return AssignStmt(name=name_tok.lexeme, value=value, line=name_tok.line, column=name_tok.column)

        # Helpful hint if user typed a lowercase keyword (e.g. "let", "print")
        if tok.type == TokenType.IDENT and tok.lexeme.upper() in KEYWORDS and self._peek_next().type != TokenType.LPAREN:
            raise ParseError(
                f"Unexpected identifier '{tok.lexeme}'.",
                line=tok.line,
                column=tok.column,
                hint=f"Keywords in DPL are uppercase. Did you mean '{tok.lexeme.upper()}'?",
            )

        expr = self._parse_expression()
        if isinstance(expr, IndexExpr) and self._match(TokenType.EQUAL):
            value = self._parse_expression()
            self._consume_statement_end("after index assignment")
            return IndexAssignStmt(
                target=expr.target,
                index=expr.index,
                value=value,
                line=tok.line,
                column=tok.column,
            )
        self._consume_statement_end("after expression")
        return ExprStmt(expression=expr, line=tok.line, column=tok.column)

    def _parse_while(self) -> WhileStmt:
        w_tok = self._advance()
        condition = self._parse_expression()
        self._skip_newlines()
        body = self._parse_block()
        return WhileStmt(condition=condition, body=body, line=w_tok.line, column=w_tok.column)

    def _parse_let(self) -> LetStmt:
        let_tok = self._advance()
        name_tok = self._expect(
            TokenType.IDENT,
            "Expected variable name after 'LET'.",
            hint="Example: LET count = 10",
        )
        self._expect(
            TokenType.EQUAL,
            f"Expected '=' after variable name '{name_tok.lexeme}'.",
            hint=f"Example: LET {name_tok.lexeme} = 0",
        )
        value = self._parse_expression()
        self._consume_statement_end(f"after declaration of '{name_tok.lexeme}'")
        return LetStmt(name=name_tok.lexeme, value=value, line=let_tok.line, column=let_tok.column)

    def _parse_set(self) -> ASTNode:
        set_tok = self._advance()
        name_tok = self._expect(TokenType.IDENT, "Expected variable name after 'SET'.")
        target: ASTNode = Identifier(name=name_tok.lexeme, line=name_tok.line, column=name_tok.column)
        while self._match(TokenType.LBRACKET):
            idx = self._parse_expression()
            self._expect(TokenType.RBRACKET, "Expected ']' after index expression.")
            target = IndexExpr(target=target, index=idx, line=set_tok.line, column=set_tok.column)
        self._expect(TokenType.EQUAL, f"Expected '=' after '{name_tok.lexeme}'.")
        value = self._parse_expression()
        self._consume_statement_end(f"after SET '{name_tok.lexeme}'")
        if isinstance(target, IndexExpr):
            return IndexAssignStmt(
                target=target.target,
                index=target.index,
                value=value,
                line=set_tok.line,
                column=set_tok.column,
            )
        return AssignStmt(name=name_tok.lexeme, value=value, line=set_tok.line, column=set_tok.column)

    def _parse_print(self) -> PrintStmt:
        print_tok = self._advance()
        if self._check(TokenType.NEWLINE) or self._check(TokenType.RBRACE) or self._check(TokenType.EOF):
            raise ParseError(
                "Expected at least one expression after 'PRINT'.",
                line=print_tok.line,
                column=print_tok.column,
                hint='Example: PRINT "Hello, Dolphin"',
            )
        exprs = [self._parse_expression()]
        while self._match(TokenType.COMMA):
            exprs.append(self._parse_expression())
        self._consume_statement_end("after PRINT statement")
        return PrintStmt(expressions=exprs, line=print_tok.line, column=print_tok.column)

    def _parse_input_stmt(self) -> InputStmt:
        inp_tok = self._advance()
        name_tok = self._expect(
            TokenType.IDENT,
            "Expected variable name after 'INPUT'.",
            hint='Example: INPUT username "Enter your name:"',
        )
        prompt: Optional[ASTNode] = None
        if not (self._check(TokenType.NEWLINE) or self._check(TokenType.RBRACE) or self._check(TokenType.EOF)):
            prompt = self._parse_expression()
        self._consume_statement_end("after INPUT statement")
        return InputStmt(
            name=name_tok.lexeme,
            prompt=prompt,
            declare=True,
            line=inp_tok.line,
            column=inp_tok.column,
        )

    def _parse_if(self) -> IfStmt:
        if_tok = self._advance()
        condition = self._parse_expression()
        self._skip_newlines()
        body = self._parse_block()
        branches = [IfBranch(condition=condition, body=body, line=if_tok.line, column=if_tok.column)]
        else_body: Optional[List[ASTNode]] = None

        while True:
            saved_pos = self.pos
            self._skip_newlines()
            if self._match(TokenType.ELSE):
                if self._check(TokenType.IF):
                    elif_tok = self._advance()
                    elif_cond = self._parse_expression()
                    self._skip_newlines()
                    elif_body = self._parse_block()
                    branches.append(
                        IfBranch(condition=elif_cond, body=elif_body, line=elif_tok.line, column=elif_tok.column)
                    )
                else:
                    self._skip_newlines()
                    else_body = self._parse_block()
                    break
            else:
                self.pos = saved_pos
                break

        return IfStmt(branches=branches, else_body=else_body, line=if_tok.line, column=if_tok.column)

    def _parse_repeat(self) -> ASTNode:
        rep_tok = self._advance()

        # Range form: REPEAT i FROM <start> TO <end> { ... }
        if self._check(TokenType.IDENT) and self._peek_next().type == TokenType.FROM:
            var_tok = self._advance()
            self._advance()  # FROM
            start_expr = self._parse_expression()
            self._expect(TokenType.TO, "Expected 'TO' in REPEAT range loop.")
            end_expr = self._parse_expression()
            self._skip_newlines()
            body = self._parse_block()
            return RepeatRangeStmt(
                var_name=var_tok.lexeme,
                start=start_expr,
                end=end_expr,
                body=body,
                line=rep_tok.line,
                column=rep_tok.column,
            )

        # Count form: REPEAT <expr> [TIMES] { ... }
        count_expr = self._parse_expression()
        self._match(TokenType.TIMES)  # optional TIMES keyword
        self._skip_newlines()
        body = self._parse_block()
        return RepeatStmt(count=count_expr, body=body, line=rep_tok.line, column=rep_tok.column)

    def _parse_func_decl(self) -> FuncDecl:
        func_tok = self._advance()
        name_tok = self._expect(
            TokenType.IDENT,
            "Expected function name after 'FUNC'.",
            hint="Example: FUNC add(a, b) { RETURN a + b }",
        )
        self._expect(TokenType.LPAREN, f"Expected '(' after function name '{name_tok.lexeme}'.")
        params: List[str] = []
        if not self._check(TokenType.RPAREN):
            while True:
                p_tok = self._expect(TokenType.IDENT, "Expected parameter name.")
                if p_tok.lexeme in params:
                    raise ParseError(
                        f"Duplicate parameter name '{p_tok.lexeme}' in function '{name_tok.lexeme}'.",
                        line=p_tok.line,
                        column=p_tok.column,
                    )
                params.append(p_tok.lexeme)
                if not self._match(TokenType.COMMA):
                    break
        self._expect(TokenType.RPAREN, f"Expected ')' after parameters of '{name_tok.lexeme}'.")
        self._skip_newlines()
        body = self._parse_block()
        return FuncDecl(
            name=name_tok.lexeme,
            params=params,
            body=body,
            line=func_tok.line,
            column=func_tok.column,
        )

    def _parse_return(self) -> ReturnStmt:
        ret_tok = self._advance()
        if self._check(TokenType.NEWLINE) or self._check(TokenType.RBRACE) or self._check(TokenType.EOF):
            self._consume_statement_end("after RETURN")
            return ReturnStmt(value=None, line=ret_tok.line, column=ret_tok.column)
        val = self._parse_expression()
        self._consume_statement_end("after RETURN value")
        return ReturnStmt(value=val, line=ret_tok.line, column=ret_tok.column)

    # --- Expressions (Precedence Climbing via Recursive Descent) ---

    def _parse_expression(self) -> ASTNode:
        self._enter_depth()
        try:
            return self._parse_or()
        finally:
            self._depth -= 1

    def _parse_or(self) -> ASTNode:
        expr = self._parse_and()
        while self._match(TokenType.OR):
            op = self._previous()
            right = self._parse_and()
            expr = BinaryOp(operator="OR", left=expr, right=right, line=op.line, column=op.column)
        return expr

    def _parse_and(self) -> ASTNode:
        expr = self._parse_equality()
        while self._match(TokenType.AND):
            op = self._previous()
            right = self._parse_equality()
            expr = BinaryOp(operator="AND", left=expr, right=right, line=op.line, column=op.column)
        return expr

    def _parse_equality(self) -> ASTNode:
        expr = self._parse_comparison()
        while self._match(TokenType.EQUAL_EQUAL, TokenType.BANG_EQUAL):
            op = self._previous()
            right = self._parse_comparison()
            expr = BinaryOp(operator=op.lexeme, left=expr, right=right, line=op.line, column=op.column)
        return expr

    def _parse_comparison(self) -> ASTNode:
        expr = self._parse_term()
        while self._match(TokenType.LESS, TokenType.LESS_EQUAL, TokenType.GREATER, TokenType.GREATER_EQUAL):
            op = self._previous()
            right = self._parse_term()
            expr = BinaryOp(operator=op.lexeme, left=expr, right=right, line=op.line, column=op.column)
        return expr

    def _parse_term(self) -> ASTNode:
        expr = self._parse_factor()
        while self._match(TokenType.PLUS, TokenType.MINUS):
            op = self._previous()
            right = self._parse_factor()
            expr = BinaryOp(operator=op.lexeme, left=expr, right=right, line=op.line, column=op.column)
        return expr

    def _parse_factor(self) -> ASTNode:
        expr = self._parse_unary()
        while self._match(TokenType.STAR, TokenType.SLASH, TokenType.PERCENT):
            op = self._previous()
            right = self._parse_unary()
            expr = BinaryOp(operator=op.lexeme, left=expr, right=right, line=op.line, column=op.column)
        return expr

    def _parse_unary(self) -> ASTNode:
        if self._match(TokenType.MINUS, TokenType.NOT):
            op = self._previous()
            operand = self._parse_unary()
            return UnaryOp(operator=op.lexeme, operand=operand, line=op.line, column=op.column)
        return self._parse_postfix()

    def _parse_postfix(self) -> ASTNode:
        expr = self._parse_primary()
        while self._match(TokenType.LBRACKET):
            lb = self._previous()
            idx = self._parse_expression()
            self._expect(TokenType.RBRACKET, "Expected ']' after index expression.")
            expr = IndexExpr(target=expr, index=idx, line=lb.line, column=lb.column)
        return expr

    def _parse_primary(self) -> ASTNode:
        tok = self._peek()

        if tok.type == TokenType.NUMBER:
            self._advance()
            return Literal(value=tok.value, literal_type="number", line=tok.line, column=tok.column)
        if tok.type == TokenType.STRING:
            self._advance()
            return Literal(value=tok.value, literal_type="string", line=tok.line, column=tok.column)
        if tok.type in (TokenType.TRUE, TokenType.FALSE):
            self._advance()
            return Literal(value=tok.value, literal_type="boolean", line=tok.line, column=tok.column)
        if tok.type == TokenType.NULL:
            self._advance()
            return Literal(value=None, literal_type="null", line=tok.line, column=tok.column)

        if tok.type == TokenType.LBRACKET:
            return self._parse_list_literal()

        if tok.type == TokenType.LBRACE:
            return self._parse_map_literal()

        if tok.type == TokenType.INPUT:
            self._advance()
            self._expect(TokenType.LPAREN, "Expected '(' after 'INPUT' in expression context.")
            prompt: Optional[ASTNode] = None
            if not self._check(TokenType.RPAREN):
                prompt = self._parse_expression()
            self._expect(TokenType.RPAREN, "Expected ')' after INPUT prompt.")
            return InputExpr(prompt=prompt, line=tok.line, column=tok.column)

        if tok.type == TokenType.IDENT:
            self._advance()
            callee_name = tok.lexeme
            if self._match(TokenType.DOT):
                member_tok = self._peek()
                if member_tok.type == TokenType.IDENT or member_tok.lexeme in KEYWORDS:
                    self._advance()
                else:
                    raise ParseError(
                        f"Expected member function name after '{tok.lexeme}.'. Got {self._describe(member_tok)}.",
                        line=member_tok.line,
                        column=member_tok.column,
                        hint=f"Example: {tok.lexeme}.FUNC(arg)",
                    )
                callee_name = f"{tok.lexeme}.{member_tok.lexeme}"
                self._expect(
                    TokenType.LPAREN,
                    f"Expected '(' after '{callee_name}'.",
                )
                args = self._parse_call_args(callee_name)
                return CallExpr(callee=callee_name, args=args, line=tok.line, column=tok.column)
            if self._match(TokenType.LPAREN):
                args = self._parse_call_args(callee_name)
                return CallExpr(callee=callee_name, args=args, line=tok.line, column=tok.column)
            return Identifier(name=tok.lexeme, line=tok.line, column=tok.column)

        if tok.type == TokenType.LPAREN:
            open_paren = self._advance()
            inner = self._parse_expression()
            if not self._match(TokenType.RPAREN):
                raise ParseError(
                    f"Unclosed '(' from line {open_paren.line}. Expected ')'.",
                    line=self._peek().line,
                    column=self._peek().column,
                )
            return inner

        raise ParseError(
            f"Expected expression, got {self._describe(tok)}.",
            line=tok.line,
            column=tok.column,
        )

    def _parse_call_args(self, callee_name: str) -> List[ASTNode]:
        args: List[ASTNode] = []
        self._skip_newlines()
        if not self._check(TokenType.RPAREN):
            while True:
                self._skip_newlines()
                args.append(self._parse_expression())
                self._skip_newlines()
                if not self._match(TokenType.COMMA):
                    break
        self._expect(TokenType.RPAREN, f"Expected ')' after arguments to '{callee_name}'.")
        return args

    def _parse_list_literal(self) -> ListLiteral:
        open_tok = self._advance()
        elements: List[ASTNode] = []
        self._skip_newlines()
        if not self._check(TokenType.RBRACKET):
            while True:
                self._skip_newlines()
                if self._check(TokenType.RBRACKET):
                    break
                elements.append(self._parse_expression())
                self._skip_newlines()
                if not self._match(TokenType.COMMA):
                    break
        self._skip_newlines()
        self._expect(TokenType.RBRACKET, f"Unclosed '[' from line {open_tok.line}. Expected ']'.")
        return ListLiteral(elements=elements, line=open_tok.line, column=open_tok.column)

    def _parse_map_literal(self) -> MapLiteral:
        open_tok = self._advance()
        entries: List[Tuple[ASTNode, ASTNode]] = []
        self._skip_newlines()
        if not self._check(TokenType.RBRACE):
            while True:
                self._skip_newlines()
                if self._check(TokenType.RBRACE):
                    break
                key = self._parse_expression()
                self._expect(TokenType.COLON, "Expected ':' between map key and value.")
                val = self._parse_expression()
                entries.append((key, val))
                self._skip_newlines()
                if not self._match(TokenType.COMMA):
                    break
        self._skip_newlines()
        self._expect(TokenType.RBRACE, f"Unclosed map '{{' from line {open_tok.line}. Expected '}}'.")
        return MapLiteral(entries=entries, line=open_tok.line, column=open_tok.column)

    # --- Token Helpers ---

    def _enter_depth(self) -> None:
        self._depth += 1
        if self._depth > MAX_NESTING_DEPTH:
            tok = self._peek()
            raise ParseError(
                f"Maximum nesting depth ({MAX_NESTING_DEPTH}) exceeded.",
                line=tok.line,
                column=tok.column,
            )

    def _skip_newlines(self) -> None:
        while self._check(TokenType.NEWLINE):
            self._advance()

    def _consume_statement_end(self, context: str) -> None:
        if self._check(TokenType.NEWLINE):
            self._advance()
            return
        if self._check(TokenType.RBRACE) or self._check(TokenType.EOF):
            return
        tok = self._peek()
        raise ParseError(
            f"Expected newline or end of block {context}, got {self._describe(tok)}.",
            line=tok.line,
            column=tok.column,
            hint="Place each statement on its own line.",
        )

    def _expect(self, token_type: TokenType, message: str, hint: Optional[str] = None) -> Token:
        tok = self._peek()
        if tok.type != token_type:
            raise ParseError(
                f"{message} Got {self._describe(tok)}.",
                line=tok.line,
                column=tok.column,
                hint=hint,
            )
        return self._advance()

    def _match(self, *types: TokenType) -> bool:
        if self._peek().type in types:
            self._advance()
            return True
        return False

    def _check(self, token_type: TokenType) -> bool:
        return self._peek().type == token_type

    def _peek(self) -> Token:
        return self.tokens[self.pos]

    def _peek_next(self) -> Token:
        if self.pos + 1 >= len(self.tokens):
            return self.tokens[-1]
        return self.tokens[self.pos + 1]

    def _previous(self) -> Token:
        return self.tokens[self.pos - 1]

    def _advance(self) -> Token:
        tok = self.tokens[self.pos]
        if tok.type != TokenType.EOF:
            self.pos += 1
        return tok

    @staticmethod
    def _describe(tok: Token) -> str:
        if tok.type == TokenType.EOF:
            return "end of file"
        if tok.type == TokenType.NEWLINE:
            return "end of line"
        return f"'{tok.lexeme}' ({tok.type.value})"
